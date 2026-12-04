#!/usr/bin/env python3
"""
按起报时刻范围自动获取葵花数据（NOAA AWS）并预测，已有的结果会跳过。

    python3 tools/run_range.py 202612040600 202612041200     # 起报时刻范围（UTC，整点或半点，包含两端）
    python3 tools/run_range.py --latest                      # AWS 上数据齐全的最新起报时刻
    python3 tools/run_range.py --latest --hours 3            # 最近 3 小时内的所有起报时刻（补齐漏掉的）

    --modes "single mosaic"     预测模式（默认取环境变量 PRED_MODES，否则 single mosaic）
    --prune-downloaded          转换后删除本次下载的原始数据（约 57 MB/时次；不会删除原来就有的数据）

路径取自环境变量 DATA_DIR / WORK_DIR / MODEL_DIR（与 cf1.sh 相同；可先 source cf1.sh）。
起报时刻 t：输入 t-150min … t，预报 t+30 … t+180min。葵花 9 号数据从 2022-12-13 起可用。
"""
import argparse
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

from nowcast import runner  # noqa: E402
from nowcast.config import DEFAULT_LAT0, DEFAULT_LON0, STEP_MIN, get_settings  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("start", nargs="?", help="YYYYmmddHHMM（UTC）")
    ap.add_argument("end", nargs="?", help="YYYYmmddHHMM（UTC），默认等于 start")
    ap.add_argument("--latest", action="store_true")
    ap.add_argument("--hours", type=float, default=0, help="与 --latest 一起用：往前补齐的小时数")
    ap.add_argument("--modes", default=os.environ.get("PRED_MODES", "single mosaic"))
    ap.add_argument("--lat0", type=float, default=float(os.environ.get("SINGLE_LAT0", DEFAULT_LAT0)))
    ap.add_argument("--lon0", type=float, default=float(os.environ.get("SINGLE_LON0", DEFAULT_LON0)))
    ap.add_argument("--prune-downloaded", action="store_true")
    ap.add_argument("--max-issues", type=int, default=int(os.environ.get("MAX_JOB_ISSUES", "48")))
    a = ap.parse_args()

    if a.latest:
        end = runner.latest_issue()
        if end is None:
            print("AWS 上暂无完整的葵花数据")
            return 1
        start = end - timedelta(minutes=STEP_MIN * int(a.hours * 60 // STEP_MIN))
    elif a.start:
        start = datetime.strptime(a.start, "%Y%m%d%H%M")
        end = datetime.strptime(a.end, "%Y%m%d%H%M") if a.end else start
    else:
        ap.error("需要起报时刻范围，或 --latest")
    try:
        issues = runner.issue_range(start, end)
    except runner.RunError as e:
        ap.error(str(e))
    if issues[0] < runner.EARLIEST_ISSUE:
        ap.error(f"最早的起报时刻为 {runner.EARLIEST_ISSUE:%Y-%m-%d %H:%M}（葵花 9 号数据从 2022-12-13 起）")
    if len(issues) > a.max_issues:
        ap.error(f"一次最多 {a.max_issues} 个起报时刻（{len(issues)} 个），请缩小范围或设置 --max-issues")

    s = get_settings()
    modes = a.modes.split()
    regions = None
    if "legacy" in modes:
        import numpy as np
        regions = np.load(s.regions_path)

    def get_predictor():
        from nowcast.model import Predictor, setup_tensorflow
        setup_tensorflow()
        return Predictor(s.model_path, s.scaler_x_path, s.scaler_y_path)

    print(f"起报时刻 {issues[0]:%Y-%m-%d %H:%M} – {issues[-1]:%Y-%m-%d %H:%M} UTC，共 {len(issues)} 个；"
          f"模式 {' '.join(modes)}；数据 {s.data_dir}；输出 {s.work_dir}", flush=True)
    res = runner.run(issues, s, get_predictor, modes=modes, lat0=a.lat0, lon0=a.lon0, regions=regions,
                     prune_downloaded=a.prune_downloaded)
    print(f"DONE {len(res['done'])} ok: {','.join(res['done'])}")
    for k, v in res["failed"].items():
        print(f"FAILED {k}: {v}")
    return 0 if not res["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())
