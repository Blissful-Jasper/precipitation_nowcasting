#!/bin/bash
# 步骤 3：用步骤 2 生成的模型输入做未来 3 小时降水预测，并出图。

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/cf1.sh"

time_file2="$time_log2/current_time_02.txt"
time_file3="$time_log3/current_time_03.txt"
python_output_03="$time_log3/python_output_03.log"

resolve_run_time "$time_file3" || exit 0
current_time_rounded="$RUN_TIME"
echo "Current Time: $current_time_rounded"

start_time=$(date -d "$current_time_rounded - $start_hour hour" +"%Y%m%d %H%M")
input_start=$(date -d "$start_time" +"%Y%m%d_%H%M")
input_end=$(date -d "$start_time + 150 min" +"%Y%m%d_%H%M")
pre_start=$(date -d "$start_time + 180 min" +"%Y%m%d_%H%M")
pre_end=$(date -d "$start_time + 330 min" +"%Y%m%d_%H%M")

# 输入按输入起始日期分目录，预测结果按预报起始日期分目录（跨日时两者不同）
expected_file="${model_input_path}/${input_start:0:8}/Model_input_${input_start}-${input_end}_FLDK_R100.nc"
output_file="${model_predict_path}/${pre_start:0:8}/NC_Pred_${pre_start}-${pre_end}_R100_f30.nc"

advance() {
  local next_time
  next_time=$(date -d "$current_time_rounded + 10 min" +"%Y%m%d %H%M")
  echo "$next_time" > "$time_file3"
  echo "Next Start Time: $next_time"
}

if [ ! -f "$expected_file" ]; then
  echo "Model input not ready: $expected_file"
  # 若步骤 2 已越过该时次（说明它放弃了这个时次），这里也跳过，避免永久卡住
  if [ -f "$time_file2" ] && [[ "$(cat "$time_file2")" > "$current_time_rounded" ]]; then
    echo "Step 2 has moved past $current_time_rounded, skipping."
    advance
  fi
  exit 1
fi

echo "Model input: $expected_file"
if "$pypath" "$model_pred_script" \
    --sat_path "$expected_file" \
    --scaler_x_path "$scaler_x_path" \
    --model_path "$model_path" \
    --scaler_y_path "$scaler_y_path" \
    --output_path "$model_predict_path" > "$python_output_03" 2>&1 \
   && [ -f "$output_file" ]; then
  echo "Predict finish: $output_file"
  "$pypath" "$plot_script" --input_file "$output_file" --fig_dir "$fig_path" \
    || echo "Plot failed (prediction is kept)."
  advance
  exit 0
fi

echo "Prediction failed, retaining the current time. See $python_output_03:"
tail -n 20 "$python_output_03"
exit 1
