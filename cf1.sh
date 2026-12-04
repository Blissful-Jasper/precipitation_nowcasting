#!/bin/bash
# =============================================================================
# 公共配置：被 convert_nc.sh / create_nc.sh / predict_nc.sh source。
#
# 所有路径默认相对于本仓库目录；如需修改，有两种方式（优先级从高到低）：
#   1. 运行前导出同名环境变量，例如：
#        export DATA_DIR=/data/himawari9
#        export PYTHON=/opt/conda/envs/nowcast/bin/python
#   2. 在仓库根目录创建 config.local.sh（已被 .gitignore 忽略）写入覆盖值，
#      参考 config.local.sh.example
# =============================================================================

# 葵花数据文件名中的时间均为 UTC，脚本内所有时间计算统一使用 UTC
export TZ=UTC

# 仓库根目录（即本文件所在目录），不依赖当前工作目录
base_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 本机覆盖配置（可选）
if [ -f "$base_dir/config.local.sh" ]; then
  # shellcheck source=/dev/null
  source "$base_dir/config.local.sh"
fi

# ----------------------------------------------------------------------------
# 运行时间
# ----------------------------------------------------------------------------
# CURRENT_TIME 为空：实时模式，以当前 UTC 时间为起点；
# CURRENT_TIME="20230621 0600"：历史回放模式，从指定时刻开始。
# 首次运行后，各步骤进度记录在 time_log*/ 中，删除对应文件即可重新开始。
if [ -n "${CURRENT_TIME:-}" ]; then
  current_time="$CURRENT_TIME"
else
  current_time="$(date +"%Y%m%d %H%M")"
fi
start_hour=${START_HOUR:-3}   # 模型输入窗口长度（小时）
end_min=${END_MIN:-10}        # 输入窗口末端相对当前时刻的提前量（分钟）

# ----------------------------------------------------------------------------
# 预测设置
# ----------------------------------------------------------------------------
# 预测模式，空格分隔：single（单个 128×128 区域）、mosaic（全区域平滑拼接）、legacy（原 16 块直接拼接）
PRED_MODES="${PRED_MODES:-single mosaic}"
# single 模式区域左下角（默认与原业务一致）
SINGLE_LAT0="${SINGLE_LAT0:-24.0}"
SINGLE_LON0="${SINGLE_LON0:-116.0}"
# 是否用 matplotlib 出静态图（网页展示不依赖这些图）
PLOT_FIGURES="${PLOT_FIGURES:-1}"

# ----------------------------------------------------------------------------
# 目录
# ----------------------------------------------------------------------------
data_dir="${DATA_DIR:-$base_dir/data/himawari9}"   # 原始 HSD 数据，结构 <YYYYMMDD>/<HHMM>/*.DAT.bz2
model_dir="${MODEL_DIR:-$base_dir/modelconfig}"     # 模型及归一化文件
work_dir="${WORK_DIR:-$base_dir}"                   # 中间文件、输出、日志所在根目录

ori_input_dir="$data_dir"

temp_path="$work_dir/temp"
temp_nc_path="$work_dir/temp_nc"
bin_path="${BIN_DIR:-$base_dir/bin}"
model_input_path="$work_dir/model_input_nc"
model_predict_path="$work_dir/model_3hour_prediction"
fig_path="${FIG_DIR:-$work_dir/figure}"
obs_dir="${OBS_DIR:-$work_dir/obs}"

# 日志
time_log="$work_dir/time_log"
time_log2="$work_dir/time_log2"
time_log3="$work_dir/time_log3"

# ----------------------------------------------------------------------------
# Python 及脚本
# ----------------------------------------------------------------------------
pypath="${PYTHON:-python3}"

convert_script="$base_dir/code/01_convert.py"
model_input_script="$base_dir/code/02_create_model_input.py"
model_pred_script="$base_dir/code/03_model_pred.py"
time_up_script="$base_dir/code/04_time_up.py"
check_scipt="$base_dir/code/05_check_data.py"
plot_script="$base_dir/code/06_plot_predict.py"

# 模型文件
scaler_x_path="$model_dir/scalerx.pkl"
model_path="$model_dir/model_unet.hdf5"
scaler_y_path="$model_dir/scalery.pkl"
region_path="$model_dir/regions.npy"

# ----------------------------------------------------------------------------
create_directory() {
  if [ ! -d "$1" ]; then
    mkdir -p "$1"
    echo "Created directory: $1"
  fi
}

# 供 Python（nowcast 包、网页服务）读取的同名环境变量
export WORK_DIR="$work_dir" MODEL_DIR="$model_dir" DATA_DIR="$data_dir" OBS_DIR="$obs_dir"
export OBS_SOURCE="${OBS_SOURCE:-cmorph}"

for _d in "$temp_path" "$temp_nc_path" "$model_input_path" "$model_predict_path" \
          "$fig_path" "$time_log" "$time_log2" "$time_log3"; do
  create_directory "$_d"
done
unset _d

# 将时间向下取整到 10 分钟，输出 "YYYYmmdd HHMM"
round_to_10min() {
  local t="$1"
  local minute
  minute=$(date -d "$t" +%M)
  minute=$(( 10#$minute / 10 * 10 ))
  date -d "$t" +"%Y%m%d %H$(printf "%02d" "$minute")"
}

# 确定本次要处理的时刻，结果写入全局变量 RUN_TIME。
#   $1: 进度文件。存在时读取其中的时刻，否则用 current_time（取整到 10 分钟）。
# 若该时刻晚于当前时间（数据还不可能到达），返回 1，调用方应直接退出。
resolve_run_time() {
  local time_file="$1" now
  if [ -f "$time_file" ] && [ -s "$time_file" ]; then
    RUN_TIME="$(cat "$time_file")"
  else
    RUN_TIME="$(round_to_10min "$current_time")"
  fi
  now="$(round_to_10min "$(date +"%Y%m%d %H%M")")"
  if [[ "$RUN_TIME" > "$now" ]]; then
    echo "Run time $RUN_TIME is in the future (now $now), nothing to do."
    return 1
  fi
  return 0
}
