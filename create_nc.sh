#!/bin/bash
# 步骤 2：将过去 start_hour 小时内每 30 分钟一个、共 6 个时次的 NetCDF 合并为模型输入。
# 连续失败 max_errors 次后，缺失时次用前一个可用时次补齐。

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/cf1.sh"

time_file2="$time_log2/current_time_02.txt"
python_output_02="$time_log2/python_output_02.log"
error_log_file="$time_log2/error_log_file_02.txt"
max_errors=6
touch "$error_log_file"

process_data() {  # $1=start $2=end, 其余参数原样传给 python
  local start="$1" end="$2"
  shift 2
  "$pypath" "$model_input_script" "$start" "$end" \
    --input_dir "$temp_nc_path" \
    --output_dir "$model_input_path" "$@" > "$python_output_02" 2>&1
  local rc=$?
  cat "$python_output_02"
  return $rc
}

resolve_run_time "$time_file2" || exit 0
current_time_rounded="$RUN_TIME"
echo "Current Time: $current_time_rounded"

start_time=$(date -d "$current_time_rounded - $start_hour hour" +"%Y%m%d %H%M")
end_time=$(date -d "$current_time_rounded - $end_min min" +"%Y%m%d %H%M")
echo "Model input window: $start_time -> $end_time (exclusive)"

advance() {
  local next_time
  next_time=$(date -d "$current_time_rounded + 10 min" +"%Y%m%d %H%M")
  echo "$next_time" > "$time_file2"
  echo "Next Start Time: $next_time"
}

if process_data "$start_time" "$end_time"; then
  advance
  exit 0
fi

echo "Error occurred, not advancing time_file"
echo "Error occurred between $start_time and $end_time" >> "$error_log_file"
error_count=$(grep -c "Error occurred between $start_time and $end_time" "$error_log_file")
if [ "$error_count" -ge "$max_errors" ]; then
  echo "Error count reached $max_errors, filling missing time steps with previous data..."
  if process_data "$start_time" "$end_time" --fill_missing; then
    advance
    exit 0
  fi
  echo "Fill failed as well, skipping $current_time_rounded"
  advance
fi
exit 1
