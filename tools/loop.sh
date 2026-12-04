#!/bin/bash
# 容器内的定时器：每 10 分钟（整 10 分 + 2 分钟）运行一次 run_all.sh，替代 cron。
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OFFSET_S=${LOOP_OFFSET_S:-120}
while true; do
  "$DIR/run_all.sh"
  now=$(date +%s)
  next=$(( (now / 600 + 1) * 600 + OFFSET_S ))
  [ $(( next - now )) -gt 600 ] && next=$(( next - 600 ))
  sleep $(( next - now ))
done
