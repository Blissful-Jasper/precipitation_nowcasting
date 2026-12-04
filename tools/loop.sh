#!/bin/bash
# 容器内的定时器：每 10 分钟（整 10 分 + 2 分钟）运行一次，替代 cron。
#   HIMAWARI_FETCH=aws：自动从 NOAA AWS 下载最新的葵花数据并预测（tools/run_range.py，起报时刻为整点 / 半点）
#   HIMAWARI_FETCH 为空：使用 DATA_DIR 中已有的数据（由其他程序同步），运行原流水线 run_all.sh
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OFFSET_S=${LOOP_OFFSET_S:-120}
while true; do
  if [ "${HIMAWARI_FETCH:-}" = "aws" ]; then
    prune=(); [ "${PRUNE_DOWNLOADED:-1}" = "1" ] && prune=(--prune-downloaded)
    "${PYTHON:-python3}" "$DIR/tools/run_range.py" --latest --hours "${CATCHUP_HOURS:-1}" "${prune[@]}" \
      | grep -v '^PROGRESS'
  else
    "$DIR/run_all.sh"
  fi
  now=$(date +%s)
  next=$(( (now / 600 + 1) * 600 + OFFSET_S ))
  [ $(( next - now )) -gt 600 ] && next=$(( next - 600 ))
  sleep $(( next - now ))
done
