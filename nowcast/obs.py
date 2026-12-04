"""
观测降水（用于检验）。

所有来源统一缓存为标准格式：
    <OBS_DIR>/<YYYYMMDD>/OBS_<SOURCE>_<YYYYMMDD>_<HHMM>.nc
    变量 precip(lat, lon)，单位 mm/h，0–45°N、100–145°E、0.1° 网格；
    时间标记为 30 分钟累积时段的起始时刻（与 IMERG / CMORPH 的约定一致）。

来源（环境变量 OBS_SOURCE）：
  imerg   NASA GPM IMERG V07 半小时 0.1° 降水（GES DISC），需要 NASA Earthdata 令牌：
          环境变量 EARTHDATA_TOKEN（https://urs.earthdata.nasa.gov → Generate Token，
          并在 Applications 中授权 “NASA GESDISC DATA ARCHIVE”）。
          IMERG_RUN 选择产品：early（约 4 小时延迟，默认）| late（约 14 小时）| final（约 3.5 个月，经雨量计订正）。
  cmorph  NOAA CMORPH CDR 30 分钟、8 km 降水，AWS 公开数据，无需账号；约滞后数月，只适合历史检验。
  local   只读取 OBS_DIR 中已有的标准格式文件（可用 write_std 把 CMPAS 等其他产品转换进来）。
  none    不使用观测。

命令行预下载：python -m nowcast.obs 202306210300 202306210900
"""
import os
import re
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

MISSING_RETRY_S = 1800  # 下载失败（尚未发布等）后多久内不再重试
AUTH_RETRY_S = 600      # 认证失败（没有令牌或令牌过期）后多久内不再请求
SUBSET = dict(lat=slice(-1, 46), lon=slice(99, 146))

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
    label = "未配置"

    def __init__(self, obs_dir):
        self.obs_dir = obs_dir
        self.last_error = None

    def group_key(self, t):
        """同一个 key 的时次由一次 fetch 获取（如 CMORPH 一个小时文件含两个半小时）。"""
        return t

    def latest(self, now=None):
        """数据源上最新可用的时刻；未知时返回 None。"""
        return None

    def fetch(self, key):
        """确保 key 对应的标准文件存在（需要时下载）。"""

    def locate(self, t):
        p = std_path(self.obs_dir, self.name, t)
        return p if os.path.exists(p) else None

    def get(self, times, max_workers=4):
        """返回 (data[T, lat, lon]（缺失为 NaN）, available[T] bool)。"""
        keys = sorted({self.group_key(t) for t in times if self.locate(t) is None})
        self.last_error = None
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
                self.last_error = f"{type(e).__name__}: {e}"
                print(f"[obs] {self.name} {key}: {self.last_error}", file=sys.stderr)


class LocalSource(ObsSource):
    """只读取 OBS_DIR 中已有的标准文件（任意 OBS_<SOURCE>_ 前缀）。"""
    name = "local"
    label = "本地观测文件"

    def locate(self, t):
        d = os.path.join(str(self.obs_dir), t.strftime("%Y%m%d"))
        suffix = f"_{t:%Y%m%d_%H%M}.nc"
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.startswith("OBS_") and f.endswith(suffix):
                    return os.path.join(d, f)
        return None


class RemoteSource(ObsSource):
    """下载 → 转换为标准文件。失败时写 .missing 标记，MISSING_RETRY_S 内不再重试。"""

    _auth_failed = (0.0, None)   # (时刻, 错误信息)：认证失败后 AUTH_RETRY_S 内不再请求（没有令牌时避免每次检验都请求登录页）

    def auth_blocked(self):
        t, msg = self._auth_failed
        return msg if msg and time.time() - t < AUTH_RETRY_S else None

    def note_auth_failure(self, msg):
        self._auth_failed = (time.time(), msg)

    def headers(self):
        return {}

    def url(self, key):
        raise NotImplementedError

    def convert(self, raw_path, key):
        """把下载的原始文件转换为一个或多个标准文件。"""
        raise NotImplementedError

    def done(self, key):
        return self.locate(key) is not None

    def fetch(self, key):
        if self.done(key):
            return
        marker = std_path(self.obs_dir, self.name, key) + ".missing"
        if os.path.exists(marker) and time.time() - os.path.getmtime(marker) < MISSING_RETRY_S:
            return
        if self.auth_blocked():
            self.last_error = self.auth_blocked()
            return
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        url = self.url(key)
        fd, raw = tempfile.mkstemp(suffix=".download", dir=os.path.dirname(marker))
        os.close(fd)
        try:
            req = urllib.request.Request(url, headers=self.headers())
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    if r.headers.get_content_type() == "text/html":
                        # Earthdata 未认证时会被重定向到登录页面（HTTP 200）
                        raise urllib.error.HTTPError(r.geturl(), 401, "redirected to login page", r.headers, None)
                    with open(raw, "wb") as f:
                        while chunk := r.read(1 << 20):
                            f.write(chunk)
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    self.last_error = f"HTTP {e.code}：认证失败，请检查令牌（{self.auth_hint()}）"
                    self.note_auth_failure(self.last_error)
                else:
                    self.last_error = f"HTTP {e.code}（可能尚未发布）"
                    open(marker, "w").close()
                print(f"[obs] {self.name} {url}: {self.last_error}", file=sys.stderr)
                return
            except (urllib.error.URLError, TimeoutError) as e:
                self.last_error = f"{type(e).__name__}: {e}"
                open(marker, "w").close()
                print(f"[obs] {self.name} {url}: {self.last_error}", file=sys.stderr)
                return
            self.convert(raw, key)
            if os.path.exists(marker):
                os.remove(marker)
        finally:
            if os.path.exists(raw):
                os.remove(raw)

    def auth_hint(self):
        return "无需认证"


class CMORPHSource(RemoteSource):
    name = "cmorph"
    label = "NOAA CMORPH CDR（30 分钟，8 km→0.1°）"
    URL = ("https://noaa-cdr-precip-cmorph-pds.s3.amazonaws.com/data/30min/8km/"
           "{t:%Y}/{t:%m}/{t:%d}/CMORPH_V1.0_ADJ_8km-30min_{t:%Y%m%d%H}.nc")

    def group_key(self, t):
        return t.replace(minute=0)

    def done(self, hour):
        return all(self.locate(hour + timedelta(minutes=m)) for m in (0, 30))

    def url(self, hour):
        return self.URL.format(t=hour)

    def convert(self, raw, hour):
        # 每个小时文件含 HH:00 和 HH:30 两个时次
        with xr.open_dataset(raw) as ds:
            sub = ds["cmorph"].sel(**SUBSET).load()
        for k in range(sub.sizes["time"]):
            tk = sub.time.values[k].astype("datetime64[s]").astype(datetime)
            field = sub.isel(time=k).interp(lat=grid_lat(), lon=grid_lon(), method="linear")
            write_std(std_path(self.obs_dir, self.name, tk), field.values, "CMORPH", tk)


class IMERGSource(RemoteSource):
    """GPM IMERG V07 半小时产品（GES DISC）。"""
    RUNS = {  # run: (数据集, 文件名前缀, 说明)
        "early": ("GPM_3IMERGHHE.07", "3B-HHR-E", "Early，约 4 小时延迟"),
        "late": ("GPM_3IMERGHHL.07", "3B-HHR-L", "Late，约 14 小时延迟"),
        "final": ("GPM_3IMERGHH.07", "3B-HHR", "Final，约 3.5 个月，经雨量计订正"),
    }
    BASE = "https://gpm1.gesdisc.eosdis.nasa.gov/data/GPM_L3"

    def __init__(self, obs_dir, run="early", version=None):
        """version：固定文件版本（如 V07B）；默认从目录列表中查找（各时段版本可能不同，2026 年起为 V07C）。"""
        super().__init__(obs_dir)
        if run not in self.RUNS:
            raise ValueError(f"IMERG_RUN must be one of {list(self.RUNS)}")
        self.run, self.version = run, (version or None)
        self.name = f"imerg_{run}"
        self.label = f"NASA GPM IMERG {self.RUNS[run][2]}（30 分钟，0.1°）"
        self._listing = {}                      # 日期目录 -> (读取时间, 文件名列表)
        self._listing_lock = threading.Lock()

    def headers(self):
        token = os.environ.get("EARTHDATA_TOKEN", "").strip()
        return {"Authorization": f"Bearer {token}"} if token else {}

    def auth_hint(self):
        return "环境变量 EARTHDATA_TOKEN"

    def _dir_url(self, d):
        return f"{self.BASE}/{self.RUNS[self.run][0]}/{d:%Y}/{d.timetuple().tm_yday:03d}/"

    def _files(self, d, max_age=600):
        """某一天目录中的 HDF5 文件名（缓存 10 分钟）；目录不存在时返回 []，其他错误抛出。"""
        key = f"{d:%Y%m%d}"
        with self._listing_lock:
            hit = self._listing.get(key)
            if hit and time.time() - hit[0] < max_age:
                return hit[1]
            if self.auth_blocked():
                raise RuntimeError(self.auth_blocked())
            req = urllib.request.Request(self._dir_url(d), headers=self.headers())
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    if r.headers.get_content_type() == "text/html" and "urs.earthdata" in r.geturl():
                        raise urllib.error.HTTPError(r.geturl(), 401, "redirected to login page", r.headers, None)
                    html = r.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    self.note_auth_failure(f"HTTP {e.code}：认证失败，请检查令牌（{self.auth_hint()}）")
                if e.code != 404:
                    raise
                html = ""
            files = sorted(set(re.findall(r"3B-HHR[-A-Z]*\.MS\.MRG\.3IMERG\.[0-9]{8}-S[0-9]{6}-E[0-9]{6}\.[0-9]{4}\.V[0-9A-Z]+\.HDF5", html)))
            self._listing[key] = (time.time(), files)
            return files

    def latest(self, now=None):
        """GES DISC 上最新的半小时文件时刻（读取最近几天的目录列表），取不到时返回 None。"""
        now = now or datetime.utcnow()
        for back in range(0, 3 if self.run != "final" else 1):
            try:
                files = self._files(now - timedelta(days=back), max_age=120)
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"
                continue
            found = re.findall(r"3IMERG\.(\d{8})-S(\d{4})00", " ".join(files))
            if found:
                self.last_error = None
                return max(datetime.strptime(a + b, "%Y%m%d%H%M") for a, b in found)
        return None

    def url(self, t):
        dataset, prefix, _ = self.RUNS[self.run]
        end = t + timedelta(minutes=29, seconds=59)
        minutes = t.hour * 60 + t.minute
        stem = f"{prefix}.MS.MRG.3IMERG.{t:%Y%m%d}-S{t:%H%M%S}-E{end:%H%M%S}.{minutes:04d}."
        version = self.version
        if not version:
            # 在目录列表中找这个时段的文件（有多个版本时取最新的）
            try:
                cands = [f for f in self._files(t) if f.startswith(stem)]
            except Exception:  # noqa: BLE001
                cands = []
            version = sorted(cands)[-1][len(stem):-len(".HDF5")] if cands else "V07B"
        return f"{self.BASE}/{dataset}/{t:%Y}/{t.timetuple().tm_yday:03d}/{stem}{version}.HDF5"

    def convert(self, raw, t):
        with xr.open_dataset(raw, group="Grid", engine="netcdf4", decode_times=False) as ds:
            da = ds["precipitation"].isel(time=0).transpose("lat", "lon").sel(**SUBSET).load()
        da = da.where(da >= 0)  # 填充值 -9999.9 已被解码为 NaN；保险起见去掉负值
        # IMERG 格点中心在 x.x5°，插值到本系统 x.x0° 的格点
        field = da.interp(lat=grid_lat(), lon=grid_lon(), method="linear")
        write_std(std_path(self.obs_dir, self.name, t), field.values, f"IMERG {self.run} {self.version}", t)


def get_source(settings):
    src = settings.obs_source
    if src == "imerg":
        return IMERGSource(settings.obs_dir, run=os.environ.get("IMERG_RUN", "early").strip().lower(),
                           version=os.environ.get("IMERG_VERSION", "").strip() or None)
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
    src = get_source(s)
    _, ok = src.get(times)
    print(f"{src.label}: {int(ok.sum())}/{len(times)} available in {s.obs_dir}"
          + (f"; last error: {src.last_error}" if src.last_error else ""))
