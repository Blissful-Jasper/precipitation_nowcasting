#!/usr/bin/env python3
"""
从 NOAA 在 AWS 上的公开数据（noaa-himawari9）下载葵花 9 号 HSD 原始数据。

    python3 tools/fetch_himawari.py 202306210300 202306210830 --step 30 --out data/himawari9
    python3 tools/fetch_himawari.py --latest          # 只打印 AWS 上最新的完整时次

只下载模型需要的 7 个红外波段（B08/09/10/11/13/14/16，R20）以及覆盖 0–45°N 的分段 S02–S05，
每个时次约 57 MB。存放结构与业务数据相同：<out>/<YYYYMMDD>/<HHMM>/*.DAT.bz2
"""
import argparse
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from nowcast import himawari  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("start", nargs="?", help="YYYYmmddHHMM (UTC)")
    ap.add_argument("end", nargs="?", help="YYYYmmddHHMM (UTC)，包含")
    ap.add_argument("--step", type=int, default=10, help="时间间隔（分钟），10 或 30")
    ap.add_argument("--out", default=os.environ.get("DATA_DIR", "data/himawari9"))
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--latest", action="store_true", help="打印 AWS 上最新的完整时次后退出")
    a = ap.parse_args()
    if a.latest:
        t = himawari.latest_time(step_min=a.step)
        print(t.strftime("%Y%m%d%H%M") if t else "none")
        return 0 if t else 1
    if not (a.start and a.end):
        ap.error("需要 start 和 end，或 --latest")
    t, end = datetime.strptime(a.start, "%Y%m%d%H%M"), datetime.strptime(a.end, "%Y%m%d%H%M")
    times = []
    while t <= end:
        times.append(t)
        t += timedelta(minutes=a.step)
    summary = himawari.download(times, a.out, workers=a.workers)
    print(f"{len(times) * himawari.N_FILES} files: {summary} -> {a.out}")
    return 0 if "failed" not in summary else 1


if __name__ == "__main__":
    sys.exit(main())
