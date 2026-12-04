"""
观测降水（用于检验）。

所有来源统一缓存为标准格式：
    <OBS_DIR>/<YYYYMMDD>/OBS_<SOURCE>_<YYYYMMDD>_<HHMM>.nc
    变量 precip(lat, lon)，单位 mm/h，0–45°N、100–145°E、0.1° 网格；
    时间标记为 30 分钟累积时段的起始时刻（与 IMERG / CMORPH 的约定一致）。

来源（环境变量 OBS_SOURCE）：
  cmorph  NOAA CMORPH CDR 30 分钟、8 km 降水，AWS 公开数据，无需账号；按需下载并插值到 0.1°。
          注意：CDR 为再处理产品，约滞后数月，只适合历史检验。
  local   只读取 OBS_DIR 中已有的标准格式文件。实时检验可将 GPM IMERG Early、CMPAS 等
          产品转换成上述格式放入 OBS_DIR（见 nowcast/obs.py 中 write_std）。
  none    不使用观测。

命令行预下载：python -m nowcast.obs 202306210300 202306210900
"""
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import numpy as np
import xarray as xr

from .config import grid_lat, grid_lon

CMORPH_URL = ("https://noaa-cdr-precip-cmorph-pds.s3.amazonaws.com/data/30min/8km/"
              "{t:%Y}/{t:%m}/{t:%d}/CMORPH_V1.0_ADJ_8km-30min_{t:%Y%m%d%H}.nc")
MISSING_RETRY_S = 3600  # 下载失败后多久内不再重试

_locks = {}
_locks_guard = threading.Lock()


def _lock_for(key):
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def std_path(obs_dir, source, t):
    return os.path.join(str(obs_dir), t.strftime("%Y%m%d"), f"OBS_{source.upper()}_{t:%Y%m%d_%H%M}.nc")


def write_std(path, precip, source, t, lat=None, lon=None):
    """写一个标准格式观测文件。precip: (lat, lon) mm/h；若网格不同，给出 lat/lon 会自动插值。"""
    da = xr.DataArray(np.asarray(precip, dtype=np.float32), dims=("lat", "lon"),
                      coords={"lat": grid_lat() if lat is None else lat,
                              "lon": grid_lon() if lon is None else lon})
    if lat is not None or lon is not None:
        da = da.sortby("lat").interp(lat=grid_lat(), lon=grid_lon(), method="linear")
    ds = xr.Dataset({"precip": da.assign_attrs(units="mm/h", long_name=f"{source} precipitation rate")},
                    attrs={"source": source, "period_start_utc": t.strftime("%Y-%m-%d %H:%M"),
                           "period_minutes": 30})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    ds.to_netcdf(tmp, encoding={"precip": {"zlib": True, "complevel": 4}})
    os.replace(tmp, path)


def read_std(path):
    with xr.open_dataset(path) as ds:
        da = ds["precip"].sortby("lat").load()
    if da.shape != (len(grid_lat()), len(grid_lon())):
        da = da.interp(lat=grid_lat(), lon=grid_lon(), method="linear")
    return da.values.astype(np.float32)


class ObsSource:
    name = "none"

    def __init__(self, obs_dir):
        self.obs_dir = obs_dir

    def group_key(self, t):
        """同一个 key 的时次由一次 fetch 获取（如 CMORPH 一个小时文件含两个半小时）。"""
        return t

    def fetch(self, key):
        """确保 key 对应的标准文件存在（需要时下载）。"""

    def locate(self, t):
        p = std_path(self.obs_dir, self.name, t)
        return p if os.path.exists(p) else None

    def get(self, times, max_workers=4):
        """返回 (data[T, lat, lon]（缺失为 NaN）, available[T] bool)。"""
        keys = sorted({self.group_key(t) for t in times if self.locate(t) is None})
        if keys:
            with ThreadPoolExecutor(max_workers=max_workers) as ex:
                list(ex.map(self._safe_fetch, keys))
        shape = (len(grid_lat()), len(grid_lon()))
        data = np.full((len(times),) + shape, np.nan, dtype=np.float32)
        avail = np.zeros(len(times), dtype=bool)
        for k, t in enumerate(times):
            p = self.locate(t)
            if p:
                try:
                    data[k] = read_std(p)
                    avail[k] = True
                except Exception as e:  # noqa: BLE001
                    print(f"[obs] cannot read {p}: {e}", file=sys.stderr)
        return data, avail

    def _safe_fetch(self, key):
        with _lock_for((self.name, key)):
            try:
                self.fetch(key)
            except Exception as e:  # noqa: BLE001
                print(f"[obs] {self.name} {key}: {type(e).__name__}: {e}", file=sys.stderr)


class LocalSource(ObsSource):
    """只读取 OBS_DIR 中已有的标准文件（任意 OBS_<SOURCE>_ 前缀）。"""
    name = "local"

    def locate(self, t):
        d = os.path.join(str(self.obs_dir), t.strftime("%Y%m%d"))
        suffix = f"_{t:%Y%m%d_%H%M}.nc"
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.startswith("OBS_") and f.endswith(suffix):
                    return os.path.join(d, f)
        return None


class CMORPHSource(ObsSource):
    name = "cmorph"

    def group_key(self, t):
        return t.replace(minute=0)

    def fetch(self, hour):
        p = std_path(self.obs_dir, self.name, hour)
        if os.path.exists(p) and os.path.exists(std_path(self.obs_dir, self.name, hour + timedelta(minutes=30))):
            return
        marker = std_path(self.obs_dir, self.name, hour) + ".missing"
        if os.path.exists(marker) and time.time() - os.path.getmtime(marker) < MISSING_RETRY_S:
            return None
        url = CMORPH_URL.format(t=hour)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd, raw = tempfile.mkstemp(suffix=".nc", dir=os.path.dirname(p))
        os.close(fd)
        try:
            try:
                with urllib.request.urlopen(url, timeout=60) as r, open(raw, "wb") as f:
                    f.write(r.read())
            except (urllib.error.URLError, TimeoutError) as e:
                open(marker, "w").close()
                print(f"[obs] CMORPH not available {url}: {e}", file=sys.stderr)
                return
            # 每个小时文件含 HH:00 和 HH:30 两个时次，一并转换
            with xr.open_dataset(raw) as ds:
                sub = ds["cmorph"].sel(lat=slice(-1, 46), lon=slice(99, 146)).load()
            for k in range(sub.sizes["time"]):
                tk = sub.time.values[k].astype("datetime64[s]").astype(datetime)
                field = sub.isel(time=k).interp(lat=grid_lat(), lon=grid_lon(), method="linear")
                write_std(std_path(self.obs_dir, self.name, tk), field.values, "CMORPH", tk)
            if os.path.exists(marker):
                os.remove(marker)
        finally:
            if os.path.exists(raw):
                os.remove(raw)


def get_source(settings):
    src = settings.obs_source
    if src == "cmorph":
        return CMORPHSource(settings.obs_dir)
    if src == "local":
        return LocalSource(settings.obs_dir)
    return ObsSource(settings.obs_dir)


if __name__ == "__main__":
    from .config import get_settings
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    t0 = datetime.strptime(sys.argv[1], "%Y%m%d%H%M")
    t1 = datetime.strptime(sys.argv[2], "%Y%m%d%H%M")
    times = []
    while t0 <= t1:
        times.append(t0)
        t0 += timedelta(minutes=30)
    s = get_settings()
    _, ok = get_source(s).get(times)
    print(f"{int(ok.sum())}/{len(times)} available in {s.obs_dir}")
