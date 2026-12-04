"""读取模型输入、运行预测、读写预测 NetCDF。"""
import glob
import os
import re
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import xarray as xr

from . import tiling
from .config import (DEFAULT_LAT0, DEFAULT_LON0, N_LEAD, N_PAST, NLAT, NLON, STEP_MIN, TILE,
                     grid_lat, grid_lon)
from .model import clean_input

MODES = ("single", "mosaic", "legacy")
SMOOTH_N = 8  # 与原业务一致：metpy.smooth_gaussian(n=8)，仅在水平方向

INPUT_RE = re.compile(r"Model_input_(\d{8}_\d{4})-(\d{8}_\d{4})_FLDK_R100\.nc$")


# ---------------------------------------------------------------------------
# 时间与文件名
# ---------------------------------------------------------------------------
def parse_issue(issue):
    """'202306210600' 或 '20230621 0600' 或 '20230621_0600' -> datetime。"""
    s = re.sub(r"[^0-9]", "", str(issue))
    return datetime.strptime(s[:12], "%Y%m%d%H%M")


def issue_str(t):
    return t.strftime("%Y%m%d%H%M")


# 时间约定（与训练一致）：起报时刻 t 为最后一个输入时次；
# 输入 t-150, t-120, …, t（6 个，间隔 30 分钟），输出 t+30, t+60, …, t+180（6 个）。
def input_times(issue):
    """起报时刻 t 对应的 6 个输入时次：t-150min … t。"""
    return [issue - timedelta(minutes=STEP_MIN * (N_PAST - 1 - k)) for k in range(N_PAST)]


def lead_times(issue):
    """起报时刻 t 对应的 6 个预报时次：t+30min … t+180min。"""
    return [issue + timedelta(minutes=STEP_MIN * (k + 1)) for k in range(N_LEAD)]


def model_input_path(model_input_dir, issue):
    t = input_times(issue)
    return os.path.join(str(model_input_dir), t[0].strftime("%Y%m%d"),
                        f"Model_input_{t[0]:%Y%m%d_%H%M}-{t[-1]:%Y%m%d_%H%M}_FLDK_R100.nc")


def list_issues(model_input_dir):
    """扫描已有模型输入，返回可预报的起报时刻列表（新→旧）。"""
    issues = []
    for p in glob.glob(os.path.join(str(model_input_dir), "*", "Model_input_*_FLDK_R100.nc")):
        m = INPUT_RE.search(os.path.basename(p))
        if m:
            last = datetime.strptime(m.group(2), "%Y%m%d_%H%M")
            issues.append(last)
    return sorted(set(issues), reverse=True)


def mode_tag(mode, i0=None, j0=None):
    if mode == "single":
        lat_min, _, lon_min, _ = tiling.window_bounds(i0, j0)
        return f"single_{lat_min:.1f}N_{lon_min:.1f}E"
    if mode == "legacy":
        return "legacy16"
    return "mosaic"


def forecast_path(pred_dir, issue, tag):
    lt = lead_times(issue)
    return os.path.join(str(pred_dir), lt[0].strftime("%Y%m%d"),
                        f"NC_Pred_{lt[0]:%Y%m%d_%H%M}-{lt[-1]:%Y%m%d_%H%M}_R100_f30_{tag}.nc")


# ---------------------------------------------------------------------------
# 数据读取
# ---------------------------------------------------------------------------
def read_model_input(path):
    """返回 (tbb[time, lat, lon, band] float32, times)，纬度升序，并检查网格。"""
    with xr.open_dataset(path) as ds:
        da = ds["tbb"].sortby("lat").transpose("time", "lat", "lon", "band").load()
    if da.sizes["time"] != N_PAST:
        raise ValueError(f"Expected {N_PAST} input times, got {da.sizes['time']}")
    if da.sizes["lat"] != NLAT or da.sizes["lon"] != NLON or \
            not np.allclose(da.lat.values, grid_lat(), atol=1e-3) or \
            not np.allclose(da.lon.values, grid_lon(), atol=1e-3):
        raise ValueError("Model input grid is not the expected 0–45N, 100–145E, 0.1° grid")
    return da.values.astype(np.float32), pd.to_datetime(da.time.values).to_pydatetime()


def smooth(field_tll):
    """field: (time, lat, lon)，只在水平方向做 metpy 高斯平滑（NaN 区域保持 NaN）。"""
    import metpy.calc as mpcalc
    nan_mask = np.isnan(field_tll)
    f = np.where(nan_mask, 0, field_tll)
    out = np.asarray(mpcalc.smooth_gaussian(f, SMOOTH_N), dtype=np.float32)
    out[out < 0] = 0
    out[nan_mask] = np.nan
    return out


# ---------------------------------------------------------------------------
# 预测
# ---------------------------------------------------------------------------
def run_forecast(predictor, input_path, pred_dir, mode="single", lat0=DEFAULT_LAT0, lon0=DEFAULT_LON0,
                 stride=64, regions=None, overwrite=False):
    """
    运行一次预测并写出 NetCDF，返回 (输出路径, 是否新生成)。
    single：输出 128×128；mosaic / legacy：输出全区域 451×451。
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    x_raw, in_times = read_model_input(input_path)
    issue = in_times[-1]

    if mode == "single":
        i0, j0 = tiling.window_from_latlon(lat0, lon0)
        tiles = [(i0, j0)]
    elif mode == "mosaic":
        i0 = j0 = None
        tiles = tiling.mosaic_tiles(stride)
    else:
        if regions is None:
            raise ValueError("legacy mode needs regions (regions.npy)")
        i0 = j0 = None
        tiles = tiling.legacy_tiles(regions)

    out_path = forecast_path(pred_dir, issue, mode_tag(mode, i0, j0))
    if os.path.exists(out_path) and not overwrite:
        return out_path, False

    x, invalid_fraction = clean_input(x_raw)
    preds = predictor.predict_tiles(x, tiles)                       # (n, 128, 128, 6)

    lat, lon = grid_lat(), grid_lon()
    if mode == "single":
        field = preds[0]
        lat, lon = lat[i0:i0 + TILE], lon[j0:j0 + TILE]
    else:
        field = tiling.assemble(preds, tiles, "blend" if mode == "mosaic" else "overwrite")
    field = smooth(np.transpose(field, (2, 0, 1)))                    # (time, lat, lon)

    ds = xr.Dataset(
        {"precip": (["time", "latitude", "longitude"], field,
                    {"long_name": "predicted precipitation rate", "units": "mm/h"})},
        coords={"time": lead_times(issue), "latitude": lat, "longitude": lon},
        attrs={
            "mode": mode,
            "issue_time_utc": issue.strftime("%Y-%m-%d %H:%M"),
            "input_times_utc": ", ".join(t.strftime("%Y-%m-%d %H:%M") for t in in_times),
            "n_tiles": len(tiles),
            "tiles_ij": ";".join(f"{a},{b}" for a, b in tiles),
            "input_invalid_fraction": invalid_fraction,
            "blend": {"single": "none", "mosaic": f"hann, stride {stride}", "legacy": "overwrite"}[mode],
            "model": predictor.describe(),
        })
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".part"
    ds.to_netcdf(tmp, encoding={"precip": {"zlib": True, "complevel": 4}})
    os.replace(tmp, out_path)
    return out_path, True


def read_forecast(path):
    """返回 dict：precip (time, lat, lon)、lat、lon、times、attrs。"""
    with xr.open_dataset(path) as ds:
        da = ds["precip"]
        if "time" in da.dims and da.dims[0] != "time":
            da = da.transpose("time", "latitude", "longitude")
        da = da.sortby("latitude").load()
        attrs = dict(ds.attrs)
    return {
        "precip": da.values.astype(np.float32),
        "lat": da.latitude.values,
        "lon": da.longitude.values,
        "times": pd.to_datetime(da.time.values).to_pydatetime(),
        "attrs": attrs,
    }
