# precipitation_nowcasting

强对流降水的短临预报：用葵花 9 号（Himawari-9）过去 3 小时的 7 个红外通道亮温，
通过 U-Net 预测未来 3 小时（每 30 分钟一个时次）的降水。

预测区域：24–36.7°N，116–128.7°E（0.1°，128×128 格点）。

## 流程

由 `run_all.sh` 每 10 分钟调用一次，依次执行：

| 步骤 | 脚本 | 输入 → 输出 |
|---|---|---|
| 1 | `convert_nc.sh` → `code/01_convert.py` | `DATA_DIR/<YYYYMMDD>/<HHMM>/*.DAT.bz2` → `temp_nc/<YYYYMMDD>/NC_HS_H09_<YYYYMMDD>_<HHMM>_FLDK_R100.nc`（0–45°N, 100–145°E, 0.1°，波段 B08/09/10/11/13/14/16）。缺失时次用前 60 分钟内最近的时次补齐（带 `.filled` 标记，真实数据到达后自动重新转换） |
| 2 | `create_nc.sh` → `code/02_create_model_input.py` | 6 个时次（间隔 30 分钟）→ `model_input_nc/<YYYYMMDD>/Model_input_<t0>-<t5>_FLDK_R100.nc` |
| 3 | `predict_nc.sh` → `code/03_model_pred.py`、`code/06_plot_predict.py` | → `model_3hour_prediction/<YYYYMMDD>/NC_Pred_<t0>-<t5>_R100_f30.nc` 及 `figure/<YYYYMMDD>/*.png` |

各步骤的进度保存在 `time_log*/current_time*.txt`，下一次从记录的时刻继续；删除这些文件即可从头开始。
所有时间均为 UTC。

## 目录

```
cf1.sh                  公共配置（路径、时间窗口），可被环境变量或 config.local.sh 覆盖
config.local.sh.example 本机配置示例
run_all.sh              cron 入口，带 flock 防重入
setup.sh                一键编译 + 创建 Python 环境
requirements.txt        Python 依赖（默认 GPU 版 TensorFlow）
bin/hisd2/              JMA 提供的 HSD → NetCDF 转换程序源码（hisd2netcdf）
code/                   Python 处理脚本
read_h9_single_file.py  调试工具：转换单个 HSD 文件
modelconfig/            模型文件（不在仓库中，需单独放置）
```

运行时生成（已在 `.gitignore` 中）：`temp/`、`temp_nc/`、`model_input_nc/`、`model_3hour_prediction/`、`figure/`、`time_log*/`、`logs/`。

## 部署

### 1. 系统依赖

```bash
# Ubuntu / Debian
sudo apt-get install -y gcc make bzip2 libnetcdf-dev python3-venv
# CentOS / RHEL
sudo yum install -y gcc make bzip2 netcdf-devel python3
```

GPU：需要 NVIDIA 驱动（`nvidia-smi` 可用）。CUDA / cuDNN 由 `pip install tensorflow[and-cuda]` 自动安装，无需单独安装。

### 2. 编译与 Python 环境

```bash
./setup.sh              # GPU 版
CPU_ONLY=1 ./setup.sh   # 无 GPU 时
```

会编译 `bin/hisd2/hisd2netcdf`、在 `.venv/` 创建虚拟环境，并生成 `config.local.sh`。
已有 conda 环境的话，也可以只执行 `make -C bin/hisd2`，然后在 `config.local.sh` 中设置 `PYTHON`。

### 3. 模型文件

放到 `modelconfig/`（或用 `MODEL_DIR` 指定其他目录）：

```
modelconfig/model_unet.hdf5
modelconfig/scalerx.pkl
modelconfig/scalery.pkl
```

### 4. 配置

编辑 `config.local.sh`，至少设置原始数据目录 `DATA_DIR`。全部可配置项见 `config.local.sh.example`。

### 5. 试运行与定时任务

```bash
./run_all.sh
```

```bash
crontab -e
# 加入：
*/10 * * * * /path/to/precipitation_nowcasting/run_all.sh >> /path/to/precipitation_nowcasting/logs/cron.log 2>&1
```

历史回放：在 `config.local.sh` 中设置 `export CURRENT_TIME="20230621 0600"`，删除 `time_log*/` 后多次运行 `run_all.sh`。

### 测试数据

NOAA 在 AWS 上公开了葵花 9 号 HSD 数据，例如：

```
https://noaa-himawari9.s3.amazonaws.com/AHI-L1b-FLDK/2023/06/21/0300/HS_H09_20230621_0300_B13_FLDK_R20_S0310.DAT.bz2
```

0–45°N 区域只需要分段 S02–S05。下载后按 `DATA_DIR/<YYYYMMDD>/<HHMM>/` 存放即可。

## 注意

- 出图使用 cartopy 的海岸线数据，首次运行会从 naturalearth 下载并缓存到 `~/.local/share/cartopy`；离线服务器需提前拷贝该缓存目录。
- 模型为 `.hdf5` 格式。TensorFlow ≥ 2.16 默认使用 Keras 3，若加载失败，`03_model_pred.py` 会尝试 `tf_keras`（`pip install tf_keras`），或改用训练模型时的 TensorFlow 版本。
- `scalerx.pkl` / `scalery.pkl` 为 scikit-learn 对象，建议使用与生成时相同的 scikit-learn 版本。
