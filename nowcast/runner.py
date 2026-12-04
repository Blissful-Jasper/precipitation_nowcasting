"""
按起报时刻范围获取数据并预测：
    下载葵花原始数据（NOAA AWS）→ 步骤 1 转换 → 步骤 2 合成模型输入 → 步骤 3 预测。
网页的“数据获取与预测”、tools/run_range.py（命令行 / 实时循环 / GitHub Actions）共用。已有的结果会跳过。

起报时刻 t 取整点或半点（与 GPM IMERG 半小时时段对齐），输入 t-150min … t，预报 t+30 … t+180min。
"""
import fcntl
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import forecast as F
from . import himawari
from .config import DEFAULT_LAT0, DEFAULT_LON0, N_PAST, REPO_DIR, STEP_MIN

CODE_DIR = REPO_DIR / "code"
EARLIEST_ISSUE = himawari.FIRST_TIME + timedelta(minutes=STEP_MIN * (N_PAST - 1))


class RunError(Exception):
    pass


def issue_range(start, end):
    """[start, end] 内的起报时刻（每 30 分钟，整点或半点），包含两端。"""
    if start > end:
        start, end = end, start
    for t in (start, end):
        if t.minute % STEP_MIN or t.second:
            raise RunError(f"起报时刻需为整点或半点：{t:%Y-%m-%d %H:%M}")
    out, t = [], start
    while t <= end:
        out.append(t)
        t += timedelta(minutes=STEP_MIN)
    return out


def latest_issue(now=None):
    """AWS 上数据齐全的最新起报时刻（整点或半点）。"""
    return himawari.latest_time(now=now, step_min=STEP_MIN)


def temp_nc_file(settings, t):
    return Path(settings.temp_nc_dir) / f"{t:%Y%m%d}" / f"NC_HS_H09_{t:%Y%m%d}_{t:%H%M}_FLDK_R100.nc"


def converted(settings, t):
    p = temp_nc_file(settings, t)
    return p.exists() and not Path(str(p) + ".filled").exists()


def _call(args, timeout=1800):
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr)[-2000:]


def run(issues, settings, get_predictor, modes=("single", "mosaic"), lat0=DEFAULT_LAT0, lon0=DEFAULT_LON0,
        regions=None, prune_downloaded=False, progress=None, cancelled=None, python=sys.executable):
    """
    issues：起报时刻列表；get_predictor()：返回 nowcast.model.Predictor（只在需要预测时调用）。
    progress(done, total, message)；cancelled()：返回 True 时尽快停止。
    prune_downloaded：转换成功后删除本次下载的原始数据（节省空间；不会删除原来就有的数据）。
    返回 {"done": [起报时刻…], "failed": {起报时刻: 原因}}。
    """
    progress = progress or (lambda d, n, m: print(f"PROGRESS {d}/{n} {m}", flush=True))
    cancelled = cancelled or (lambda: False)
    issues = sorted(set(issues))
    inputs = sorted({x for t in issues for x in F.input_times(t)})
    to_convert = [t for t in inputs if not converted(settings, t)]
    to_download = [t for t in to_convert if not himawari.has_raw(settings.data_dir, t)]
    to_predict = [t for t in issues
                  if not all(os.path.exists(F.forecast_path(settings.pred_dir, t, F.mode_tag(m, *_window(m, lat0, lon0))))
                             for m in modes)]
    total = len(to_download) + len(to_convert) + 2 * len(to_predict)
    done, failed = 0, {}

    lock_path = Path(settings.work_dir) / "run_range.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        progress(done, total, "等待其他任务结束…")
        fcntl.flock(lock, fcntl.LOCK_EX)

        # 1. 下载
        downloaded = []
        for t in to_download:
            if cancelled():
                raise RunError("已取消")
            progress(done, total, f"下载葵花数据 {t:%m-%d %H:%M}")
            res = himawari.download([t], settings.data_dir)
            if res.get("missing") or res.get("failed"):
                progress(done, total, f"{t:%m-%d %H:%M} 数据不全：{res}")
            else:
                downloaded.append(t)
            done += 1

        # 2. 转换
        for t in to_convert:
            if cancelled():
                raise RunError("已取消")
            progress(done, total, f"转换 {t:%m-%d %H:%M}（约 15 秒）")
            if himawari.has_raw(settings.data_dir, t):
                code, out = _call([python, str(CODE_DIR / "01_convert.py"),
                                   "--root_path", himawari.raw_dir(settings.data_dir, t),
                                   "--temp_path", str(settings.temp_dir), "--temp_nc_path", str(settings.temp_nc_dir),
                                   "--bin_path", str(settings.bin_dir)])
                if code == 0:
                    Path(str(temp_nc_file(settings, t)) + ".filled").unlink(missing_ok=True)
                    if prune_downloaded and t in downloaded:
                        shutil.rmtree(himawari.raw_dir(settings.data_dir, t), ignore_errors=True)
                else:
                    progress(done, total, f"{t:%m-%d %H:%M} 转换失败：{out.strip().splitlines()[-1:]}")
            done += 1

        # 3. 模型输入与预测
        predictor = None
        for t in to_predict:
            if cancelled():
                raise RunError("已取消")
            label = f"{t:%m-%d %H:%M}"
            inp = F.model_input_path(settings.model_input_dir, t)
            progress(done, total, f"合成模型输入 {label}")
            if not os.path.exists(inp):
                ins = F.input_times(t)
                code, out = _call([python, str(CODE_DIR / "02_create_model_input.py"),
                                   f"{ins[0]:%Y%m%d %H%M}", f"{t + timedelta(minutes=STEP_MIN):%Y%m%d %H%M}",
                                   "--input_dir", str(settings.temp_nc_dir),
                                   "--output_dir", str(settings.model_input_dir), "--fill_missing"])
            done += 1
            if not os.path.exists(inp):
                failed[F.issue_str(t)] = "输入数据不足（缺少的时次超过 60 分钟，无法补齐）"
                done += 1
                continue
            progress(done, total, f"预测 {label}（{' / '.join(modes)}）")
            try:
                predictor = predictor or get_predictor()
                for m in modes:
                    F.run_forecast(predictor, inp, settings.pred_dir, mode=m, lat0=lat0, lon0=lon0, regions=regions)
            except Exception as e:  # noqa: BLE001
                failed[F.issue_str(t)] = f"预测失败：{e}"
            done += 1
        progress(done, total, "完成")
    ok = [F.issue_str(t) for t in issues if F.issue_str(t) not in failed
          and os.path.exists(F.model_input_path(settings.model_input_dir, t))]
    return {"done": ok, "failed": failed}


def _window(mode, lat0, lon0):
    if mode != "single":
        return None, None
    from .tiling import window_from_latlon
    return window_from_latlon(lat0, lon0)
