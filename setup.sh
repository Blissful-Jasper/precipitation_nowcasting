#!/bin/bash
# 一次性部署：编译 hisd2netcdf，创建 Python 虚拟环境并安装依赖。
#   ./setup.sh               # GPU 版 TensorFlow
#   CPU_ONLY=1 ./setup.sh    # CPU 版 TensorFlow
# 前置条件：gcc、make、bzip2、netcdf-c 开发库（如 apt-get install libnetcdf-dev）、python3 (3.9–3.12/3.13)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

for cmd in gcc make bzip2 nc-config python3; do
  command -v "$cmd" >/dev/null || { echo "缺少 $cmd，请先安装（nc-config 来自 netcdf-c 开发包）"; exit 1; }
done

echo "==> 编译 hisd2netcdf"
make -C bin/hisd2

VENV="${VENV:-.venv}"
case "$VENV" in /*) ;; *) VENV="$(pwd)/$VENV" ;; esac
echo "==> 创建虚拟环境 $VENV"
python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
if [ "${CPU_ONLY:-0}" = "1" ]; then
  sed 's/^tensorflow\[and-cuda\]/tensorflow-cpu/' requirements.txt > "$VENV/requirements-cpu.txt"
  "$VENV/bin/pip" install -r "$VENV/requirements-cpu.txt"
else
  "$VENV/bin/pip" install -r requirements.txt
fi

echo "==> 检查环境"
"$VENV/bin/python" -c "import tensorflow as tf; print('TF', tf.__version__, 'GPU:', tf.config.list_physical_devices('GPU'))"

if [ ! -f config.local.sh ]; then
  cp config.local.sh.example config.local.sh
  echo "export PYTHON=\"$VENV/bin/python\"" >> config.local.sh
  echo "==> 已生成 config.local.sh，请编辑其中的 DATA_DIR / MODEL_DIR"
fi
echo "完成。"
