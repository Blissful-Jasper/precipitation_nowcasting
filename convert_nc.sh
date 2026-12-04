#!/bin/bash
# 步骤 1：将过去 start_hour 小时内每 10 分钟的葵花 HSD 原始数据转换为 NetCDF。
# 缺失时次用前 60 分钟内最近的可用时次补齐。

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/cf1.sh"

time_file="$time_log/current_time.txt"
python_output="$time_log/python_output.log"
log_file="$time_log/error_log.txt"
touch "$log_file"

MIN_SIZE_KB=5000   # 合格的转换结果至少应有的大小

output_path_of() {  # $1=YYYYmmdd $2=HHMM
  echo "${temp_nc_path}/$1/NC_HS_H09_$1_$2_FLDK_R100.nc"
}

# 文件存在且大小合格返回 0；存在但过小则删除并记录错误，返回 1
check_output() {
  local f="$1"
  [ -f "$f" ] || return 1
  local size
  size=$(du -k "$f" | cut -f1)
  if [ "$size" -lt "$MIN_SIZE_KB" ]; then
    echo "$f is smaller than ${MIN_SIZE_KB}KB, removing."
    echo "$date_str $time_str $(date +"%Y%m%d %H%M")" >> "$log_file"
    rm -f "$f"
    return 1
  fi
  return 0
}

# 用前 10~60 分钟内最近的可用文件补当前时次
copy_from_previous() {
  local output_file="$1" i prev prev_date prev_time prev_file
  for ((i = 10; i <= 60; i += 10)); do
    prev=$(date -d "$date_str $time_str - $i min" +"%Y%m%d %H%M")
    prev_date=${prev:0:8}
    prev_time=${prev:9:4}
    prev_file=$(output_path_of "$prev_date" "$prev_time")
    if [ -f "$prev_file" ]; then
      echo "Copying $prev_file -> $output_file"
      mkdir -p "$(dirname "$output_file")"
      cp "$prev_file" "$output_file"
      touch "$output_file.filled"   # 标记为补齐数据，真实数据到达后会重新转换
      "$pypath" "$time_up_script" "$output_file" "${date_str} ${time_str}"
      "$pypath" "$check_scipt" --check_path "$output_file"
      return 0
    fi
    echo "$prev_file not found."
  done
  echo "No usable data within 60 minutes before $date_str $time_str"
  return 1
}

process_folder() {
  local folder_path=$1
  local output_file
  output_file=$(output_path_of "$date_str" "$time_str")

  if check_output "$output_file"; then
    if [ -f "$output_file.filled" ] && [ -d "$folder_path" ]; then
      echo "$output_file was filled from previous data, real data now available, reconverting."
      rm -f "$output_file" "$output_file.filled"
    else
      echo "$output_file is good"
      return 0
    fi
  fi

  if [[ -d $folder_path ]]; then
    echo "Converting $folder_path ..."
    if "$pypath" "$convert_script" \
        --root_path "$folder_path" \
        --temp_path "$temp_path" \
        --temp_nc_path "$temp_nc_path" \
        --bin_path "$bin_path" \
        > "$python_output" 2>&1 \
       && check_output "$output_file"; then
      echo "Convert finished: $output_file"
      return 0
    fi
    echo "Convert failed, see $python_output"
    rm -f "$output_file"
    echo "$date_str $time_str $(date +"%Y%m%d %H%M")" >> "$log_file"

    # 同一时次多次转换失败，放弃并用前一时次补
    local count_same_time
    count_same_time=$(grep -c "^$date_str $time_str " "$log_file")
    if [ "$count_same_time" -gt 3 ]; then
      echo "$date_str $time_str failed $count_same_time times, falling back to previous data."
      copy_from_previous "$output_file"
      return $?
    fi
    return 1
  else
    echo "Folder $folder_path does not exist."
    copy_from_previous "$output_file"
    return $?
  fi
}

resolve_run_time "$time_file" || exit 0
current_time_rounded="$RUN_TIME"
echo "Current Time: $current_time_rounded"

start_time=$(date -d "$current_time_rounded - $start_hour hour" +"%Y%m%d %H%M")
end_time=$(date -d "$current_time_rounded - $end_min min" +"%Y%m%d %H%M")
echo "Convert window: $start_time -> $end_time"

all_ok=0
t="$start_time"
while [[ ! "$t" > "$end_time" ]]; do
  date_str=${t:0:8}
  time_str=${t:9:4}
  if process_folder "${ori_input_dir}/${date_str}/${time_str}"; then
    echo "processing $t success"
  else
    echo "processing $t failed"
    all_ok=1
  fi
  t=$(date -d "$t + 10 min" +"%Y%m%d %H%M")
done

# 与原逻辑一致：无论个别时次是否成功都推进 10 分钟（失败的时次会在下一个窗口中重试）
next_time=$(date -d "$current_time_rounded + 10 min" +"%Y%m%d %H%M")
echo "$next_time" > "$time_file"
echo "Next Start Time: $next_time"
exit $all_ok
