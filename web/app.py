"""
降水短临预报网页服务（FastAPI）。

启动：./run_web.sh（读取 cf1.sh / config.local.sh 中的路径配置）
或：  uvicorn web.app:app --host 0.0.0.0 --port 8000 （需在仓库根目录、只用 1 个 worker）
"""
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nowcast import obs as obsmod  # noqa: E402
from nowcast import runner  # noqa: E402
from nowcast import render, tiling, verify  # noqa: E402
from nowcast import forecast as F  # noqa: E402
from nowcast.config import (BANDS, DEFAULT_LAT0, DEFAULT_LON0, GRID_RES, LAT_MAX, LAT_MIN,  # noqa: E402
                            LON_MAX, LON_MIN, N_LEAD, STEP_MIN, TILE, get_settings, grid_lat, grid_lon)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

settings = get_settings()
obs_source = obsmod.get_source(settings)
app = FastAPI(title="Himawari-9 降水短临预报", docs_url="/api/docs", openapi_url="/api/openapi.json")

_predictor = None
_predictor_lock = threading.Lock()


def get_predictor():
    global _predictor
    with _predictor_lock:
        if _predictor is None:
            from nowcast.model import Predictor
            _predictor = Predictor(settings.model_path, settings.scaler_x_path, settings.scaler_y_path)
        return _predictor


def load_regions():
    try:
        return np.load(settings.regions_path)
    except OSError:
        return None


# ---------------------------------------------------------------------------
# 通用
# ---------------------------------------------------------------------------
def fmt(t):
    return t.strftime("%Y-%m-%d %H:%M")


def parse_issue_or_400(issue):
    try:
        return F.parse_issue(issue)
    except ValueError:
        raise HTTPException(400, f"bad issue time: {issue}")


def forecast_target(issue, mode, lat0, lon0):
    """返回 (起报时刻, 预测文件路径, 窗口索引 (i0, j0))。"""
    if mode not in F.MODES:
        raise HTTPException(400, f"mode must be one of {F.MODES}")
    t = parse_issue_or_400(issue)
    i0, j0 = tiling.window_from_latlon(lat0, lon0)
    path = F.forecast_path(settings.pred_dir, t, F.mode_tag(mode, i0, j0))
    return t, path, (i0, j0)


@lru_cache(maxsize=16)
def _read_forecast_cached(path, mtime):
    return F.read_forecast(path)


def read_forecast(path):
    if not os.path.exists(path):
        raise HTTPException(404, "forecast not found, run it first")
    return _read_forecast_cached(path, os.path.getmtime(path))


@lru_cache(maxsize=8)
def _obs_cached(times_key):
    times = [F.parse_issue(k) for k in times_key]
    return obs_source.get(times)


def get_obs(times):
    """带缓存；没有完整拿到的结果下次请求会重新尝试。"""
    key = tuple(F.issue_str(t) for t in times)
    data, avail = _obs_cached(key)
    if not avail.all():
        _obs_cached.cache_clear()
    return data, avail


@lru_cache(maxsize=8)
def _read_input_cached(path, mtime):
    return F.read_model_input(path)


def read_input(t):
    path = F.model_input_path(settings.model_input_dir, t)
    if not os.path.exists(path):
        raise HTTPException(404, "model input not found")
    return _read_input_cached(path, os.path.getmtime(path))


def png(data):
    return Response(data, media_type="image/png", headers={"Cache-Control": "max-age=300"})


def window_box(i0, j0):
    a, b, c, d = tiling.window_bounds(i0, j0)
    return {"lat_min": a, "lat_max": b, "lon_min": c, "lon_max": d}


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@app.get("/api/meta")
def meta():
    regions = load_regions()
    presets = [{"name": "默认区域（江淮–华东）", **window_box(*tiling.window_from_latlon(DEFAULT_LAT0, DEFAULT_LON0))}]
    if regions is not None:
        for k, (i0, j0) in enumerate(tiling.legacy_tiles(regions)):
            presets.append({"name": f"原分区 R{k + 1:02d}", **window_box(i0, j0)})
    model_ok = all(os.path.exists(p) for p in (settings.model_path, settings.scaler_x_path, settings.scaler_y_path))
    return {
        "domain": {"lat_min": LAT_MIN, "lat_max": LAT_MAX, "lon_min": LON_MIN, "lon_max": LON_MAX,
                   "res": GRID_RES, "tile": TILE},
        "image_bounds_domain": render.image_bounds(grid_lat(), grid_lon()),
        "n_lead": N_LEAD, "step_min": STEP_MIN, "bands": BANDS,
        "thresholds": verify.DEFAULT_THRESHOLDS,
        "levels": render.PRECIP_LEVELS, "colors": render.PRECIP_COLORS,
        "presets": presets,
        "legacy_tiles": [window_box(i, j) for i, j in tiling.legacy_tiles(regions)] if regions is not None else [],
        "mosaic_tiles": [window_box(i, j) for i, j in tiling.mosaic_tiles()],
        "default": {"lat0": DEFAULT_LAT0, "lon0": DEFAULT_LON0},
        "obs_source": settings.obs_source, "obs_name": obs_source.label,
        "model_files_ok": model_ok,
        "model": _predictor.describe() if _predictor else ("未加载（首次预测时加载）" if model_ok else "缺少模型文件"),
    }


@app.get("/api/issues")
def issues():
    out = []
    for t in F.list_issues(settings.model_input_dir):
        lt = F.lead_times(t)
        d = os.path.join(str(settings.pred_dir), lt[0].strftime("%Y%m%d"))
        prefix = f"NC_Pred_{lt[0]:%Y%m%d_%H%M}-{lt[-1]:%Y%m%d_%H%M}_R100_f30_"
        products = sorted(f[len(prefix):-3] for f in os.listdir(d) if f.startswith(prefix) and f.endswith(".nc")) \
            if os.path.isdir(d) else []
        it = F.input_times(t)
        out.append({"issue": F.issue_str(t), "label": fmt(t), "input": f"{fmt(it[0])} – {it[-1]:%H:%M}",
                    "products": products})
    return out


@app.get("/api/forecast")
def run_or_get_forecast(issue: str, mode: str = "single", lat0: float = DEFAULT_LAT0, lon0: float = DEFAULT_LON0,
                        run: bool = True):
    t, path, (i0, j0) = forecast_target(issue, mode, lat0, lon0)
    elapsed, new = 0.0, False
    if not os.path.exists(path):
        if not run:
            raise HTTPException(404, "forecast not found")
        inp = F.model_input_path(settings.model_input_dir, t)
        if not os.path.exists(inp):
            raise HTTPException(404, f"model input not found: {os.path.basename(inp)}")
        try:
            predictor = get_predictor()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"cannot load model: {e}")
        t0 = time.time()
        path, new = F.run_forecast(predictor, inp, settings.pred_dir, mode=mode, lat0=lat0, lon0=lon0,
                                   regions=load_regions())
        elapsed = time.time() - t0
    fc = read_forecast(path)
    tiles = [tuple(map(int, s.split(","))) for s in fc["attrs"].get("tiles_ij", "").split(";") if s]
    return {
        "issue": F.issue_str(t), "issue_label": fmt(t), "mode": mode,
        "file": os.path.basename(path), "new": new, "elapsed_s": round(elapsed, 2),
        "image_bounds": render.image_bounds(fc["lat"], fc["lon"]),
        "window": window_box(i0, j0),
        "tiles": [window_box(i, j) for i, j in tiles],
        "times": [fmt(x) for x in fc["times"]],
        "input_times": [fmt(x) for x in F.input_times(t)],
        "attrs": {k: (v.item() if hasattr(v, "item") else v) for k, v in fc["attrs"].items() if k != "tiles_ij"},
    }


@app.get("/api/layer/pred.png")
def layer_pred(issue: str, mode: str = "single", lat0: float = DEFAULT_LAT0, lon0: float = DEFAULT_LON0,
               lead: int = Query(0, ge=0, lt=N_LEAD)):
    _, path, _ = forecast_target(issue, mode, lat0, lon0)
    fc = read_forecast(path)
    return png(render.precip_png(fc["precip"][lead], fc["lat"], fc["lon"]))


@app.get("/api/layer/obs.png")
def layer_obs(issue: str, mode: str = "single", lat0: float = DEFAULT_LAT0, lon0: float = DEFAULT_LON0,
              lead: int = Query(0, ge=0, lt=N_LEAD), missing: bool = False):
    """预报时效 lead 对应时刻的观测，范围与预测相同。missing=true 时返回缺测区域图层。"""
    t, path, _ = forecast_target(issue, mode, lat0, lon0)
    fc = read_forecast(path)
    data, _ = get_obs(F.lead_times(t))
    sl = _extent_slices(fc)
    field = data[lead][sl]
    if missing:
        return png(render.missing_png(field, fc["lat"], fc["lon"]))
    return png(render.precip_png(field, fc["lat"], fc["lon"]))


@app.get("/api/layer/tbb.png")
def layer_tbb(issue: str, k: int = Query(5, ge=0, lt=6), band: int = 13):
    """输入卫星亮温（全区域），k 为输入时次序号 0–5（5 为最近一次）。"""
    t = parse_issue_or_400(issue)
    if band not in BANDS:
        raise HTTPException(400, f"band must be one of {BANDS}")
    x, _ = read_input(t)
    return png(render.tbb_png(x[k, :, :, BANDS.index(band)], grid_lat(), grid_lon()))


def _extent_slices(fc):
    lat, lon = grid_lat(), grid_lon()
    i0 = int(np.argmin(np.abs(lat - fc["lat"][0])))
    j0 = int(np.argmin(np.abs(lon - fc["lon"][0])))
    return (slice(i0, i0 + len(fc["lat"])), slice(j0, j0 + len(fc["lon"])))


def _bbox_slices(fc, bbox):
    """bbox (lat_min, lat_max, lon_min, lon_max) 与预测范围求交 -> 预测数组切片与全网格切片。"""
    lat, lon = fc["lat"], fc["lon"]
    ii = np.where((lat >= bbox[0] - 1e-6) & (lat <= bbox[1] + 1e-6))[0]
    jj = np.where((lon >= bbox[2] - 1e-6) & (lon <= bbox[3] + 1e-6))[0]
    if len(ii) == 0 or len(jj) == 0:
        raise HTTPException(400, "statistics box does not overlap the forecast")
    fsl = (slice(ii[0], ii[-1] + 1), slice(jj[0], jj[-1] + 1))
    gi0 = int(np.argmin(np.abs(grid_lat() - lat[ii[0]])))
    gj0 = int(np.argmin(np.abs(grid_lon() - lon[jj[0]])))
    gsl = (slice(gi0, gi0 + len(ii)), slice(gj0, gj0 + len(jj)))
    box = [float(lat[ii[0]]), float(lat[ii[-1]]), float(lon[jj[0]]), float(lon[jj[-1]])]
    return fsl, gsl, box


@app.get("/api/verify")
def verify_forecast(issue: str, mode: str = "single", lat0: float = DEFAULT_LAT0, lon0: float = DEFAULT_LON0,
                    bbox: str = Query(None, description="lat_min,lat_max,lon_min,lon_max；默认为选择的 128×128 区域")):
    t, path, (i0, j0) = forecast_target(issue, mode, lat0, lon0)
    fc = read_forecast(path)
    if bbox:
        try:
            b = [float(v) for v in bbox.split(",")]
            assert len(b) == 4
        except (ValueError, AssertionError):
            raise HTTPException(400, "bbox must be lat_min,lat_max,lon_min,lon_max")
    else:
        w = window_box(i0, j0)
        b = [w["lat_min"], w["lat_max"], w["lon_min"], w["lon_max"]]
    fsl, gsl, box = _bbox_slices(fc, b)

    in_times, lt = F.input_times(t), F.lead_times(t)
    all_times = in_times + lt
    data, avail = get_obs(all_times)
    obs_box = data[(slice(None),) + gsl]                      # (12, ny, nx)
    pred = fc["precip"][(slice(None),) + fsl]                 # (6, ny, nx)
    obs_future = obs_box[len(in_times):]
    # 持续性预报基准：起报前最后一次观测保持不变
    persistence = np.repeat(obs_box[len(in_times) - 1:len(in_times)], N_LEAD, axis=0)

    has_future = bool(avail[len(in_times):].any())
    return {
        "bbox": box, "n_points": int(pred[0].size),
        "thresholds": verify.DEFAULT_THRESHOLDS,
        "obs_source": settings.obs_source, "obs_name": obs_source.label,
        "obs_available": [bool(a) for a in avail],
        "obs_error": None if avail.all() else obs_source.last_error,
        "series": {
            "times": [fmt(x) for x in all_times],
            "n_input": len(in_times),
            "obs_mean": verify.area_mean(obs_box),
            "pred_mean": [None] * len(in_times) + verify.area_mean(pred),
            "persistence_mean": [None] * len(in_times) + (verify.area_mean(persistence)
                                                          if avail[len(in_times) - 1] else [None] * N_LEAD),
            "pred_max": [None] * len(in_times) + [verify._round(np.nanmax(p)) for p in pred],
            "obs_max": [verify._round(np.nanmax(o)) if np.isfinite(o).any() else None for o in obs_box],
        },
        "scores": verify.verify(pred, obs_future) if has_future else None,
        "persistence_scores": verify.verify(persistence, obs_future)
        if has_future and avail[len(in_times) - 1] else None,
    }


@app.get("/api/point")
def point_series(issue: str, lat: float, lon: float, mode: str = "single", lat0: float = DEFAULT_LAT0,
                 lon0: float = DEFAULT_LON0, radius: int = Query(1, ge=0, le=5)):
    """单点（取 (2r+1)×(2r+1) 邻域平均）的预测与观测时间序列。"""
    t, path, _ = forecast_target(issue, mode, lat0, lon0)
    fc = read_forecast(path)
    if not (fc["lat"][0] <= lat <= fc["lat"][-1] and fc["lon"][0] <= lon <= fc["lon"][-1]):
        raise HTTPException(400, "point is outside the forecast area")
    i = int(np.argmin(np.abs(fc["lat"] - lat)))
    j = int(np.argmin(np.abs(fc["lon"] - lon)))
    fs = (slice(max(i - radius, 0), i + radius + 1), slice(max(j - radius, 0), j + radius + 1))
    gi = int(np.argmin(np.abs(grid_lat() - fc["lat"][i])))
    gj = int(np.argmin(np.abs(grid_lon() - fc["lon"][j])))
    gs = (slice(max(gi - radius, 0), gi + radius + 1), slice(max(gj - radius, 0), gj + radius + 1))
    all_times = F.input_times(t) + F.lead_times(t)
    data, _ = get_obs(all_times)
    n_in = len(all_times) - N_LEAD
    return {
        "lat": float(fc["lat"][i]), "lon": float(fc["lon"][j]), "radius": radius,
        "times": [fmt(x) for x in all_times], "n_input": n_in,
        "pred": [None] * n_in + verify.area_mean(fc["precip"][(slice(None),) + fs]),
        "obs": verify.area_mean(data[(slice(None),) + gs]),
    }


@app.get("/api/download")
def download(issue: str, mode: str = "single", lat0: float = DEFAULT_LAT0, lon0: float = DEFAULT_LON0):
    _, path, _ = forecast_target(issue, mode, lat0, lon0)
    if not os.path.exists(path):
        raise HTTPException(404, "forecast not found")
    return FileResponse(path, filename=os.path.basename(path), media_type="application/x-netcdf")


# ---------------------------------------------------------------------------
# 数据可获取范围与“获取数据并预测”任务
# ---------------------------------------------------------------------------
JOBS_ENABLED = os.environ.get("ENABLE_JOBS", "1").strip() not in ("0", "false", "no")
MAX_JOB_ISSUES = int(os.environ.get("MAX_JOB_ISSUES", "48"))
_avail = {"t": 0.0, "v": None}
_avail_lock = threading.Lock()
_job = None
_job_lock = threading.Lock()


@app.get("/api/availability")
def availability(refresh: bool = False):
    """葵花数据（NOAA AWS）与观测（如 GPM IMERG）当前可获取的时间范围，缓存 5 分钟。"""
    with _avail_lock:
        if refresh or _avail["v"] is None or time.time() - _avail["t"] > 300:
            h_err = None
            try:
                h_latest = runner.latest_issue()
            except Exception as e:  # noqa: BLE001
                h_latest, h_err = None, f"{type(e).__name__}: {e}"
            o_latest = obs_source.latest()
            _avail["v"] = {
                "checked_utc": fmt(datetime.utcnow()),
                "himawari": {"source": "NOAA AWS（noaa-himawari9）", "first_issue": fmt(runner.EARLIEST_ISSUE),
                             "latest_issue": fmt(h_latest) if h_latest else None, "error": h_err},
                "obs": {"source": settings.obs_source, "name": obs_source.label,
                        "latest": fmt(o_latest) if o_latest else None,
                        # 起报时刻 ≤ 此值时，6 个预报时次都已有观测
                        "complete_issue": fmt(o_latest - timedelta(minutes=STEP_MIN * N_LEAD)) if o_latest else None,
                        "error": obs_source.last_error if o_latest is None else None},
                "jobs_enabled": JOBS_ENABLED, "max_issues": MAX_JOB_ISSUES,
            }
            _avail["t"] = time.time()
        return _avail["v"]


def _job_view(job):
    return {k: v for k, v in job.items() if k not in ("cancel",)} if job else None


def _run_job(job, issues, modes, lat0, lon0):
    def progress(done, total, msg):
        job.update(done=done, total=total, message=msg)
        job["log"] = (job["log"] + [f"{datetime.utcnow():%H:%M:%S} {msg}"])[-40:]
    try:
        res = runner.run(issues, settings, get_predictor, modes=modes, lat0=lat0, lon0=lon0,
                         regions=load_regions() if "legacy" in modes else None,
                         prune_downloaded=os.environ.get("PRUNE_DOWNLOADED", "0") == "1",
                         progress=progress, cancelled=lambda: job["cancel"])
        job.update(status="done", result=res,
                   message=f"完成 {len(res['done'])} 个起报时刻" + (f"，失败 {len(res['failed'])} 个" if res["failed"] else ""))
    except Exception as e:  # noqa: BLE001
        job.update(status="failed", message=f"{e}")
    job["finished_utc"] = fmt(datetime.utcnow())


@app.post("/api/jobs")
def start_job(start: str, end: str = None, lat0: float = DEFAULT_LAT0, lon0: float = DEFAULT_LON0):
    """获取 [start, end] 内各起报时刻所需的葵花数据并预测（一次只运行一个任务）。"""
    global _job
    if not JOBS_ENABLED:
        raise HTTPException(403, "此服务未开启数据获取（ENABLE_JOBS=0）")
    try:
        issues = runner.issue_range(parse_issue_or_400(start), parse_issue_or_400(end or start))
    except runner.RunError as e:
        raise HTTPException(400, str(e))
    if issues[0] < runner.EARLIEST_ISSUE:
        raise HTTPException(400, f"最早的起报时刻为 {fmt(runner.EARLIEST_ISSUE)}")
    if len(issues) > MAX_JOB_ISSUES:
        raise HTTPException(400, f"一次最多 {MAX_JOB_ISSUES} 个起报时刻（所选 {len(issues)} 个）")
    latest = availability()["himawari"]["latest_issue"]
    if latest and fmt(issues[-1]) > latest:
        latest = availability(refresh=True)["himawari"]["latest_issue"]
        if latest and fmt(issues[-1]) > latest:
            raise HTTPException(400, f"葵花数据目前最新到 {latest}，所选结束时刻还没有数据")
    modes = [m for m in os.environ.get("PRED_MODES", "single mosaic").split() if m in F.MODES]
    with _job_lock:
        if _job and _job["status"] == "running":
            raise HTTPException(409, "已有任务在运行，请等待完成或取消")
        _job = {"id": uuid.uuid4().hex[:8], "status": "running", "issues": [F.issue_str(t) for t in issues],
                "start": fmt(issues[0]), "end": fmt(issues[-1]), "modes": modes, "done": 0, "total": 0,
                "message": "开始", "log": [], "result": None, "created_utc": fmt(datetime.utcnow()), "cancel": False}
        threading.Thread(target=_run_job, args=(_job, issues, modes, lat0, lon0), daemon=True).start()
        return _job_view(_job)


@app.get("/api/jobs/current")
def current_job():
    return _job_view(_job)


@app.post("/api/jobs/cancel")
def cancel_job():
    if _job and _job["status"] == "running":
        _job["cancel"] = True
    return _job_view(_job)


@app.get("/api/health")
def health():
    return JSONResponse({"ok": True, "issues": len(F.list_issues(settings.model_input_dir)),
                         "model_loaded": _predictor is not None})


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
