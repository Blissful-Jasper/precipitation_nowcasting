"""
葵花 9 号 HSD 原始数据：NOAA 在 AWS 上的公开数据（noaa-himawari9，无需账号，近实时，约 15–20 分钟延迟）。

只下载模型需要的 7 个红外波段（B08/09/10/11/13/14/16，R20）和覆盖 0–45°N 的分段 S02–S05，
每个时次 28 个文件、约 57 MB。存放结构与业务数据相同：<DATA_DIR>/<YYYYMMDD>/<HHMM>/*.DAT.bz2
"""
import os
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

BUCKET = "https://noaa-himawari9.s3.amazonaws.com"
URL = (BUCKET + "/AHI-L1b-FLDK/{t:%Y/%m/%d/%H%M}/"
       "HS_H09_{t:%Y%m%d_%H%M}_B{b:02d}_FLDK_R20_S{s:02d}10.DAT.bz2")
BANDS = [8, 9, 10, 11, 13, 14, 16]
SEGMENTS = [2, 3, 4, 5]
N_FILES = len(BANDS) * len(SEGMENTS)
# 葵花 9 号 2022-12-13 起正式业务运行（AWS 上更早的为在轨测试数据）
FIRST_TIME = datetime(2022, 12, 13, 0, 0)


def file_names(t):
    return [os.path.basename(URL.format(t=t, b=b, s=s)) for b in BANDS for s in SEGMENTS]


def raw_dir(data_dir, t):
    return os.path.join(str(data_dir), f"{t:%Y%m%d}", f"{t:%H%M}")


def has_raw(data_dir, t):
    d = raw_dir(data_dir, t)
    return all(os.path.exists(os.path.join(d, f)) for f in file_names(t))


def _list(prefix, delimiter=True, timeout=30):
    """S3 ListObjectsV2（公开桶，无需签名）。返回 (子目录前缀, 对象名)。"""
    url = f"{BUCKET}/?list-type=2&prefix={prefix}" + ("&delimiter=/" if delimiter else "") + "&max-keys=1000"
    with urllib.request.urlopen(url, timeout=timeout) as r:
        xml = r.read().decode("utf-8")
    return re.findall(r"<Prefix>([^<]+)</Prefix>", xml)[1:], re.findall(r"<Key>([^<]+)</Key>", xml)


def times_on(day):
    """AWS 上某一天已有的时次（目录存在，不保证文件齐全）。"""
    prefixes, _ = _list(f"AHI-L1b-FLDK/{day:%Y/%m/%d}/")
    out = []
    for p in prefixes:
        m = re.search(r"/(\d{4})/$", p)
        if m:
            out.append(datetime.strptime(f"{day:%Y%m%d}{m.group(1)}", "%Y%m%d%H%M"))
    return sorted(out)


def is_complete(t):
    """该时次需要的 28 个文件是否都已上传。"""
    _, keys = _list(f"AHI-L1b-FLDK/{t:%Y/%m/%d/%H%M}/HS_H09_{t:%Y%m%d_%H%M}_B", delimiter=False)
    have = {k.rsplit("/", 1)[-1] for k in keys}
    return all(f in have for f in file_names(t))


def latest_time(now=None, step_min=10, check=3):
    """AWS 上最新的、所需文件齐全的时次（按 step_min 对齐，例如 30 表示只看 :00 和 :30）。"""
    now = now or datetime.utcnow()
    times = []
    for back in (0, 1):
        times = [t for t in times_on(now - timedelta(days=back)) if t.minute % step_min == 0]
        if times:
            break
    for t in reversed(times[-check:]):
        if is_complete(t):
            return t
    return None


def _fetch_one(job):
    url, path = job
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return "skip"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    for _ in range(3):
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


def download(times, data_dir, workers=16):
    """下载若干时次，返回 {"ok": n, "skip": n, "missing": n, "failed": n}。"""
    jobs = []
    for t in times:
        for b in BANDS:
            for s in SEGMENTS:
                url = URL.format(t=t, b=b, s=s)
                jobs.append((url, os.path.join(raw_dir(data_dir, t), os.path.basename(url))))
    if not jobs:
        return {}
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(_fetch_one, jobs))
    return {k: res.count(k) for k in sorted(set(res))}
