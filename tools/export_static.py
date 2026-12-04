#!/usr/bin/env python3
"""
把网页服务的预测和检验结果导出为静态文件，用于 GitHub Pages 等静态托管（不需要 Python 后端）。

先启动网页服务（./run_web.sh 或 docker compose up），确认已有模型输入和观测，然后：

    python3 tools/export_static.py --server http://127.0.0.1:8000 --out site/data

    --issues 202306210530,202306210930   只导出这些起报时刻（默认：服务中所有起报时刻）
    --date 20230621                      只导出这一天的起报时刻
    --since-hours 24                     只导出最新起报时刻往前 24 小时内的
    --start / --end YYYYmmddHHMM         只导出这个范围内的起报时刻
    --modes single,mosaic,legacy         导出的预测模式（默认三种都导出）

定时更新（tools/site_update.sh 使用）：
    --skip-exported      输出目录中已有的起报时刻不再重复导出
    --refresh-obs        已导出但当时观测不全的起报时刻，重新导出检验和观测图层（观测通常晚几个小时发布）
    --keep-hours 24      删除输出目录中比最新起报时刻早 24 小时以上的结果（--pin 的除外）
    --pin                本次导出的起报时刻不被 --keep-hours 删除（用于手动回算的时段）
    --realtime           在网页上注明“每小时自动更新”
输出目录中的 issues.json 会与已有内容合并。

single 模式对每个预设区域（默认区域 + 原 16 个分区）各运行一次；mosaic / legacy 对每个预设区域各导出一份检验。
缺少的预测会由服务按需运行。之后用 tools/build_site.sh 组装网站。只依赖 Python 标准库。
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone


def f1(v):
    return f"{float(v):.1f}"


def fc_key(issue, mode, lat0, lon0):
    """与 web/static/app.js 的 fcKey 一致。"""
    return f"{issue}_single_{f1(lat0)}_{f1(lon0)}" if mode == "single" else f"{issue}_{mode}"


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        # 服务通常在本机：不走代理
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path, **params):
        url = f"{self.base}/api/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
        try:
            with self.opener.open(url, timeout=900) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"{url}: HTTP {e.code} {detail}") from None

    def json(self, path, **params):
        return json.loads(self.get(path, **params))


class Writer:
    def __init__(self, out):
        self.out, self.n, self.bytes = out, 0, 0
        self.lock = threading.Lock()

    def __call__(self, rel, data):
        if isinstance(data, (dict, list)):
            data = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        p = os.path.join(self.out, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        with self.lock:
            self.n += 1
            self.bytes += len(data)


def repo_url():
    try:
        u = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True,
                           cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip()
    except OSError:
        return None
    if u.startswith("git@github.com:"):
        u = "https://github.com/" + u[len("git@github.com:"):]
    if "github.com/" not in u:
        return None
    u = "https://github.com/" + u.split("github.com/", 1)[1]
    return u[:-4] if u.endswith(".git") else u


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="site/data")
    ap.add_argument("--issues", default="", help="逗号分隔的起报时刻 YYYYmmddHHMM")
    ap.add_argument("--date", default="", help="只导出这一天（YYYYmmdd）")
    ap.add_argument("--since-hours", type=float, default=0)
    ap.add_argument("--start", default="", help="只导出 >= 此起报时刻（YYYYmmddHHMM）")
    ap.add_argument("--end", default="", help="只导出 <= 此起报时刻（YYYYmmddHHMM）")
    ap.add_argument("--modes", default="single,mosaic,legacy")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--skip-exported", action="store_true")
    ap.add_argument("--refresh-obs", action="store_true")
    ap.add_argument("--keep-hours", type=float, default=0)
    ap.add_argument("--pin", action="store_true")
    ap.add_argument("--realtime", action="store_true")
    args = ap.parse_args()

    c, w = Client(args.server), Writer(args.out)
    t_start = time.time()
    meta = c.json("meta")
    issues = c.json("issues")
    if args.issues:
        wanted = set(args.issues.split(","))
        issues = [i for i in issues if i["issue"] in wanted]
    if args.date:
        issues = [i for i in issues if i["issue"].startswith(args.date)]
    if args.start:
        issues = [i for i in issues if i["issue"] >= args.start]
    if args.end:
        issues = [i for i in issues if i["issue"] <= args.end]
    modes = [m for m in args.modes.split(",") if m]
    if "legacy" in modes and not meta.get("legacy_tiles"):
        print("缺少 regions.npy，跳过 legacy 模式")
        modes.remove("legacy")
    presets = meta["presets"]
    d0 = meta["default"]
    n_lead = meta["n_lead"]
    obs_mode = "mosaic" if "mosaic" in modes else modes[0]
    pool = ThreadPoolExecutor(args.workers)

    index_path = os.path.join(args.out, "issues.json")
    pinned_path = os.path.join(args.out, "pinned.json")
    exported = {i["issue"]: i for i in _load(index_path, [])}
    pinned = set(_load(pinned_path, []))
    newest = max([parse(i["issue"]) for i in issues] + [parse(k) for k in exported], default=None)

    def recent(k):
        return not args.since_hours or (newest - parse(k)).total_seconds() <= args.since_hours * 3600

    issues = [i for i in issues if recent(i["issue"])]

    def png(rel, path, **params):
        return pool.submit(lambda: w(rel, c.get(path, **params)))

    def obs_complete(issue):
        v = _load(os.path.join(args.out, "verify", f"{issue}_{obs_mode}_{f1(d0['lat0'])}_{f1(d0['lon0'])}.json"), None)
        return bool(v) and all(v["obs_available"][v["series"]["n_input"]:])

    def export_obs(issue, jobs):
        """观测图层（全区域，与模式无关）；返回预报时段内可用的观测个数。"""
        q = dict(issue=issue, mode=obs_mode, lat0=d0["lat0"], lon0=d0["lon0"])
        v = c.json("verify", **q)
        n_in = v["series"]["n_input"]
        for k in range(n_lead):
            if v["obs_available"][n_in + k]:
                jobs.append(png(f"obs/{issue}_{k}.png", "layer/obs.png", lead=k, **q))
                jobs.append(png(f"obs/{issue}_{k}_m.png", "layer/obs.png", lead=k, missing="true", **q))
        return sum(v["obs_available"][n_in:])

    def export_verify(issue, jobs):
        for mode in modes:
            for p in presets:
                q = dict(issue=issue, mode=mode, lat0=p["lat_min"], lon0=p["lon_min"])
                jobs.append(pool.submit(lambda q=q: w(
                    f"verify/{q['issue']}_{q['mode']}_{f1(q['lat0'])}_{f1(q['lon0'])}.json", c.json("verify", **q))))

    n_new = n_refresh = 0
    # 已导出、但当时观测不全的起报时刻：只更新检验和观测图层（服务中只需保留预测文件）
    if args.refresh_obs:
        for issue in sorted(exported):
            if not recent(issue) or obs_complete(issue):
                continue
            t0, jobs = time.time(), []
            try:
                n_obs = export_obs(issue, jobs)
                export_verify(issue, jobs)
                for j in jobs:
                    j.result()
            except RuntimeError as e:
                print(f"{exported[issue]['label']}：无法更新检验（{str(e)[:120]}）")
                continue
            n_refresh += 1
            print(f"{exported[issue]['label']}：更新检验，观测 {n_obs}/{n_lead}，用时 {time.time() - t0:.1f}s")
    for it in issues:
        issue = it["issue"]
        t0 = time.time()
        jobs = []
        try:
            if issue in exported and (args.skip_exported or args.refresh_obs):
                continue
            for mode in modes:
                regions = presets if mode == "single" else [{"lat_min": d0["lat0"], "lon_min": d0["lon0"]}]
                for r in regions:
                    q = dict(issue=issue, mode=mode, lat0=r["lat_min"], lon0=r["lon_min"])
                    fc = c.json("forecast", **q)               # 需要时由服务运行预测
                    fc.update(new=False, elapsed_s=0)
                    key = fc_key(issue, mode, r["lat_min"], r["lon_min"])
                    w(f"forecast/{key}.json", fc)
                    jobs += [png(f"pred/{key}_{k}.png", "layer/pred.png", lead=k, **q) for k in range(n_lead)]
            export_verify(issue, jobs)
            n_obs = export_obs(issue, jobs)
            jobs.append(png(f"tbb/{issue}.png", "layer/tbb.png", issue=issue, k=5, band=13))
            for j in jobs:
                j.result()
        except RuntimeError as e:
            print(f"{it['label']}：跳过（{str(e)[:200]}）")
            continue
        exported[issue] = {**{k: it[k] for k in ("issue", "label", "input")}, "modes": modes}
        if args.pin:
            pinned.add(issue)
        n_new += 1
        print(f"{it['label']}：{len(modes)} 种模式，观测 {n_obs}/{n_lead}，用时 {time.time() - t0:.1f}s")
    pool.shutdown()

    # 滚动保留
    removed = []
    if args.keep_hours and exported:
        newest = max(parse(k) for k in exported if k not in pinned) if set(exported) - pinned else newest
        for k in list(exported):
            if k not in pinned and (newest - parse(k)).total_seconds() > args.keep_hours * 3600:
                removed.append(k)
                del exported[k]
        for sub in ("forecast", "verify", "pred", "obs", "tbb"):
            d = os.path.join(args.out, sub)
            if os.path.isdir(d):
                for f in os.listdir(d):
                    if f[:12] in removed:
                        os.remove(os.path.join(d, f))

    meta = c.json("meta")                                  # 模型已加载，描述更完整
    keys = sorted(exported)
    if not keys:
        sys.exit("没有可导出的起报时刻")
    fmt_day = lambda k: f"{k[:4]}-{k[4:6]}-{k[6:8]}"  # noqa: E731
    span = fmt_day(keys[0]) + (f" 至 {fmt_day(keys[-1])}" if keys[0][:8] != keys[-1][:8] else "")
    meta["static"] = {
        "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
        "note": f"{'自动更新的预报 ' if args.realtime else ''}{span} 共 {len(keys)} 个起报时刻，结果为预先计算",
        "modes": modes,
        "realtime": args.realtime,
        "repo_url": repo_url(),
    }
    try:
        meta["static"]["availability"] = c.json("availability")
    except RuntimeError:
        pass
    meta["model_files_ok"] = True
    w("meta.json", meta)
    w("issues.json", [exported[k] for k in sorted(exported, reverse=True)])
    if pinned:
        w("pinned.json", sorted(pinned & set(exported)))
    print(f"完成：新导出 {n_new} 个、更新检验 {n_refresh} 个、删除 {len(removed)} 个起报时刻；"
          f"写入 {w.n} 个文件 {w.bytes / 1e6:.1f} MB → {args.out}，用时 {time.time() - t_start:.0f}s")


def parse(k):
    return datetime.strptime(k, "%Y%m%d%H%M")


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


if __name__ == "__main__":
    main()
