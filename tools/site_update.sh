#!/bin/bash
# 静态网站（GitHub Pages）的定时更新：GitHub Actions 每小时运行一次，也可在任意服务器上用 cron 运行。
#   1. 获取最新（或指定时段）的葵花数据并预测（tools/run_range.py）
#   2. 启动网页服务，导出新的起报时刻；之前观测不全的补上检验；删除超过保留时长的结果（tools/export_static.py）
#   3. 清理工作目录中不再需要的中间文件
#
#   tools/site_update.sh                              # 实时：最新起报时刻，并补齐最近 CATCHUP_HOURS 小时内漏掉的
#   tools/site_update.sh 202612040000 202612041200    # 回算指定时段（UTC，整点或半点；导出后一直保留）
#
# 环境变量：WORK_DIR（默认 <仓库>/work）、DATA_DIR、OBS_DIR；RT_DATA 静态数据目录（默认 $WORK_DIR/rt_data）；
#   KEEP_HOURS 实时结果保留小时数（默认 24）；CATCHUP_HOURS（默认 2）；EXPORT_MODES（默认 single,mosaic）；
#   EARTHDATA_TOKEN（GPM IMERG 检验，没有时只显示预测）。之后用 SITE_DATA="site/data $RT_DATA" tools/build_site.sh 组装网站。
set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
py="${PYTHON:-python3}"
export WORK_DIR="${WORK_DIR:-$root/work}"
export DATA_DIR="${DATA_DIR:-$WORK_DIR/himawari}"
export OBS_DIR="${OBS_DIR:-$WORK_DIR/obs}"
export OBS_SOURCE="${OBS_SOURCE:-imerg}"
RT_DATA="${RT_DATA:-$WORK_DIR/rt_data}"
KEEP_HOURS="${KEEP_HOURS:-24}"
PORT="${EXPORT_PORT:-8790}"
modes="${EXPORT_MODES:-single,mosaic}"
export PRED_MODES="${modes//,/ }"
mkdir -p "$WORK_DIR" "$RT_DATA"

for a in "$@"; do
  [[ "$a" =~ ^[0-9]{12}$ ]] || { echo "时间格式应为 YYYYmmddHHMM：$a" >&2; exit 2; }
done

echo "== 1. 获取数据并预测 $(date -u '+%F %T') UTC"
if [ "$OBS_SOURCE" = imerg ] && [ -z "${EARTHDATA_TOKEN:-}" ]; then
  echo "提示：未设置 EARTHDATA_TOKEN，GPM IMERG 可能无法下载，网站只显示预测（GitHub：Settings → Secrets and variables → Actions）"
fi
if [ $# -ge 1 ]; then
  start="$1"; end="${2:-$1}"
  "$py" tools/run_range.py "$start" "$end" --prune-downloaded
  echo "run_range exit=$?"
  export_args=(--start "$start" --end "$end" --pin)
else
  "$py" tools/run_range.py --latest --hours "${CATCHUP_HOURS:-2}" --prune-downloaded
  echo "run_range exit=$?"
  export_args=(--since-hours "$KEEP_HOURS" --skip-exported --refresh-obs)
fi

echo "== 2. 导出静态数据 → $RT_DATA"
ENABLE_JOBS=0 "$py" -m uvicorn web.app:app --host 127.0.0.1 --port "$PORT" --workers 1 \
  > "$WORK_DIR/site_update_web.log" 2>&1 &
web=$!
trap 'kill $web 2>/dev/null' EXIT
for _ in $(seq 120); do
  curl -sf "http://127.0.0.1:$PORT/api/health" > /dev/null && break
  sleep 1
done
"$py" tools/export_static.py --server "http://127.0.0.1:$PORT" --out "$RT_DATA" --modes "$modes" \
  --keep-hours "$KEEP_HOURS" --realtime "${export_args[@]}"
rc=$?
kill $web 2>/dev/null
n=$(grep -c '^\[obs\]' "$WORK_DIR/site_update_web.log" 2>/dev/null)
if [ "${n:-0}" -gt 0 ]; then
  echo "观测下载提示 $n 条（前 3 条，完整见 $WORK_DIR/site_update_web.log）："
  grep -m3 '^\[obs\]' "$WORK_DIR/site_update_web.log"
fi

echo "== 3. 清理中间文件"
# 模型输入只在首次导出时用到（卫星亮温图层）；转换结果留 4 小时供下一次合成输入；预测和观测留 12 小时供补检验
find "$WORK_DIR/model_input_nc" -type f -name 'Model_input_*.nc' -mmin +60 -delete 2>/dev/null
find "$WORK_DIR/temp_nc" -type f -name 'NC_HS_*' -mmin +240 -delete 2>/dev/null
find "$WORK_DIR/model_3hour_prediction" -type f -name 'NC_Pred_*' -mmin +720 -delete 2>/dev/null
find "$OBS_DIR" -type f -name 'OBS_*' -mmin +720 -delete 2>/dev/null
find "$WORK_DIR/temp" -type f -delete 2>/dev/null
for d in model_input_nc temp_nc model_3hour_prediction temp; do
  find "$WORK_DIR/$d" -mindepth 1 -type d -empty -delete 2>/dev/null
done
du -sh "$WORK_DIR" 2>/dev/null
exit $rc
