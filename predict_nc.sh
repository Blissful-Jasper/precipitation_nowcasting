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

# 输入按输入起始日期分目录
expected_file="${model_input_path}/${input_start:0:8}/Model_input_${input_start}-${input_end}_FLDK_R100.nc"

mode_args=()
for m in $PRED_MODES; do mode_args+=(--mode "$m"); done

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

echo "Model input: $expected_file (modes: $PRED_MODES)"
if "$pypath" "$model_pred_script" \
    --sat_path "$expected_file" \
    --scaler_x_path "$scaler_x_path" \
    --model_path "$model_path" \
    --scaler_y_path "$scaler_y_path" \
    --region_path "$region_path" \
    --lat0 "$SINGLE_LAT0" --lon0 "$SINGLE_LON0" \
    "${mode_args[@]}" \
    --output_path "$model_predict_path" > "$python_output_03" 2>&1; then
  grep '^OUTPUT ' "$python_output_03" | cut -d' ' -f2- | while read -r output_file; do
    echo "Predict finish: $output_file"
    if [ "$PLOT_FIGURES" = "1" ]; then
      "$pypath" "$plot_script" --input_file "$output_file" --fig_dir "$fig_path" \
        || echo "Plot failed (prediction is kept)."
    fi
  done
  advance
  exit 0
fi

echo "Prediction failed, retaining the current time. See $python_output_03:"
tail -n 20 "$python_output_03"
exit 1
