#!/bin/bash
# 历史个例回算：对 [START, END] 内的起报时刻 t（UTC，YYYYmmddHHMM）运行步骤 1–3。
# 起报时刻 t 为最后一个输入时次：输入 t-150min … t，预报 t+30 … t+180min。
#   tools/backfill.sh 202306210530 202306210930 [STEP_MIN]
# 原始数据需已在 DATA_DIR 中（可用 tools/fetch_himawari.py 下载）。STEP_MIN 默认 30。
# 不读写 time_log*，不影响实时流水线的进度。
set -u
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/cf1.sh" > /dev/null
START="$1"; END="$2"; STEP="${3:-30}"
fmt() { echo "${1:0:8} ${1:8:4}"; }

# 步骤 1：转换窗口内所有有原始数据的时次
t=$(date -d "$(fmt "$START") - 150 min" +"%Y%m%d %H%M")
last="$(fmt "$END")"
while [[ ! "$t" > "$last" ]]; do
  d=${t:0:8}; hm=${t:9:4}
  out="$temp_nc_path/$d/NC_HS_H09_${d}_${hm}_FLDK_R100.nc"
  # 没有结果，或结果是用前一时次补齐的（.filled），且有原始数据时转换
  if [ -d "$data_dir/$d/$hm" ] && { [ ! -f "$out" ] || [ -f "$out.filled" ]; }; then
    echo "[1] convert $d $hm"
    if "$pypath" "$convert_script" --root_path "$data_dir/$d/$hm" --temp_path "$temp_path" \
        --temp_nc_path "$temp_nc_path" --bin_path "$bin_path" > /dev/null; then
      rm -f "$out.filled"
    else
      echo "    failed"
    fi
  fi
  t=$(date -d "$t + 10 min" +"%Y%m%d %H%M")
done

# 步骤 2、3：逐个起报时刻
mode_args=(); for m in $PRED_MODES; do mode_args+=(--mode "$m"); done
t="$(fmt "$START")"
while [[ ! "$t" > "$(fmt "$END")" ]]; do
  s=$(date -d "$t - 150 min" +"%Y%m%d %H%M")
  e=$(date -d "$t + 30 min" +"%Y%m%d %H%M")   # 步骤 2 的结束时间不含在内
  echo "[2] model input for issue $t"
  "$pypath" "$model_input_script" "$s" "$e" --input_dir "$temp_nc_path" --output_dir "$model_input_path" \
    --fill_missing | grep -E "Saved|exists|Error" || true
  inp="$model_input_path/${s:0:8}/Model_input_$(date -d "$s" +%Y%m%d_%H%M)-$(date -d "$s + 150 min" +%Y%m%d_%H%M)_FLDK_R100.nc"
  if [ -f "$inp" ]; then
    echo "[3] predict ($PRED_MODES)"
    "$pypath" "$model_pred_script" --sat_path "$inp" --scaler_x_path "$scaler_x_path" --model_path "$model_path" \
      --scaler_y_path "$scaler_y_path" --region_path "$region_path" --lat0 "$SINGLE_LAT0" --lon0 "$SINGLE_LON0" \
      "${mode_args[@]}" --output_path "$model_predict_path" 2>&1 | grep -E "^\[|failed" || true
  fi
  t=$(date -d "$t + $STEP min" +"%Y%m%d %H%M")
done
