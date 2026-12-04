#!/bin/bash
# 依次执行三个步骤；供 cron 每 10 分钟调用一次。用 flock 防止上一次未结束时重复运行。
#   */10 * * * * /path/to/precipitation_nowcasting/run_all.sh >> /path/to/precipitation_nowcasting/logs/cron.log 2>&1
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$DIR/logs"
exec 9>"$DIR/logs/run_all.lock"
if ! flock -n 9; then
  echo "$(date -u '+%F %T') previous run still in progress, skipping"
  exit 0
fi

echo "===== $(date -u '+%F %T') UTC ====="
bash "$DIR/convert_nc.sh"; echo "step1 exit=$?"
bash "$DIR/create_nc.sh";  echo "step2 exit=$?"
bash "$DIR/predict_nc.sh"; echo "step3 exit=$?"
