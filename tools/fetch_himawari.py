#!/usr/bin/env python3
"""
从 NOAA 在 AWS 上的公开数据（noaa-himawari9）下载葵花 9 号 HSD 原始数据，用于历史个例回算或演示。

    python tools/fetch_himawari.py 202306210300 202306210830 --step 30 --out data/himawari9

只下载模型需要的 7 个红外波段（B08/09/10/11/13/14/16，R20），以及覆盖 0–45°N 的分段 S02–S05，
每个时次约 57 MB。存放结构与业务数据相同：<out>/<YYYYMMDD>/<HHMM>/*.DAT.bz2
"""
import argparse
import os
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

URL = ("https://noaa-himawari9.s3.amazonaws.com/AHI-L1b-FLDK/{t:%Y/%m/%d/%H%M}/"
       "HS_H09_{t:%Y%m%d_%H%M}_B{b:02d}_FLDK_R20_S{s:02d}10.DAT.bz2")
BANDS = [8, 9, 10, 11, 13, 14, 16]
SEGMENTS = [2, 3, 4, 5]


def fetch(job):
    url, path = job
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return "skip"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            os.replace(tmp, path)
            return "ok"
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return "missing"
        except Exception:  # noqa: BLE001
            pass
    return "failed"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("start", help="YYYYmmddHHMM (UTC)")
    ap.add_argument("end", help="YYYYmmddHHMM (UTC)，包含")
    ap.add_argument("--step", type=int, default=10, help="时间间隔（分钟），10 或 30")
    ap.add_argument("--out", default=os.environ.get("DATA_DIR", "data/himawari9"))
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()
    t, end = datetime.strptime(a.start, "%Y%m%d%H%M"), datetime.strptime(a.end, "%Y%m%d%H%M")
    jobs = []
    while t <= end:
        for b in BANDS:
            for s in SEGMENTS:
                url = URL.format(t=t, b=b, s=s)
                jobs.append((url, os.path.join(a.out, f"{t:%Y%m%d}", f"{t:%H%M}", os.path.basename(url))))
        t += timedelta(minutes=a.step)
    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(fetch, jobs))
    summary = {k: res.count(k) for k in sorted(set(res))}
    print(f"{len(jobs)} files: {summary} -> {a.out}")
    return 0 if "failed" not in summary else 1


if __name__ == "__main__":
    sys.exit(main())
