# precipitation_nowcasting

强对流降水的短临预报：用葵花 9 号（Himawari-9）过去 3 小时的 7 个红外通道亮温，
通过 U-Net 预测未来 3 小时（每 30 分钟一个时次）的降水；附带网页展示和观测检验。

**在线演示：<https://blissful-jasper.github.io/precipitation_nowcasting/>**（2023-06-21 个例，静态页面，结果为预先计算；在线运行预测、任意区域和单点查询需部署完整版）

[![网页概览](docs/images/web_overview.png)](https://blissful-jasper.github.io/precipitation_nowcasting/)

- **三种预测模式**：单个 128×128 区域（与原业务一致，位置可选）；全区域 0–45°N、100–145°E 平滑拼接（重叠滑窗 + 余弦权重，无拼接边界）；
  原 16 块直接拼接（仅作对比）。
- **网页**：选择起报时间、模式、区域，按需运行预测；预测与观测并排对比，可播放动画；区域平均和单点时间曲线；
  CSI/POD/FAR/FSS、RMSE、相关系数等分时效检验，并与持续性基准比较。前端库和底图都在本地，离线可用。
- **可移植**：Docker 一条命令部署（CPU / GPU），或用 `setup.sh` 直接安装；历史个例可从 NOAA 公开数据下载回算。

**部署和使用说明见 [docs/DEPLOY.md](docs/DEPLOY.md)。**

## 快速开始（Docker）

```bash
cp .env.example .env   # 设置 DATA_HOST_DIR、EARTHDATA_TOKEN 等
```

```bash
docker compose up -d --build
```

浏览器打开 `http://localhost:8000`。没有实时数据时，可以先回算一个历史个例：

```bash
python3 tools/fetch_himawari.py 202306210300 202306210930 --step 30 --out ./data/himawari9
```

```bash
docker compose run --rm pipeline tools/backfill.sh 202306210530 202306210930 30
```

## 流程

由 `run_all.sh`（或容器中的 `tools/loop.sh`）每 10 分钟运行一次：

| 步骤 | 脚本 | 输入 → 输出 |
|---|---|---|
| 1 | `convert_nc.sh` → `code/01_convert.py` | `DATA_DIR/<YYYYMMDD>/<HHMM>/*.DAT.bz2` → `temp_nc/<YYYYMMDD>/NC_HS_H09_<YYYYMMDD>_<HHMM>_FLDK_R100.nc`（0–45°N, 100–145°E, 0.1°）。缺失时次用前 60 分钟内最近的时次补齐（带 `.filled` 标记，真实数据到达后重新转换） |
| 2 | `create_nc.sh` → `code/02_create_model_input.py` | 6 个时次（间隔 30 分钟）→ `model_input_nc/<YYYYMMDD>/Model_input_<t0>-<t5>_FLDK_R100.nc` |
| 3 | `predict_nc.sh` → `code/03_model_pred.py` | → `model_3hour_prediction/<YYYYMMDD>/NC_Pred_<t0>-<t5>_R100_f30_<模式>.nc`，模式由 `PRED_MODES` 设置（默认 `single mosaic`） |

进度保存在 `time_log*/current_time*.txt`，删除即可从头开始。所有时间均为 UTC。

时间约定（与训练一致）：起报时刻 t 为最后一个输入时次，输入 t−150, t−120, …, t 共 6 个时次，输出 t+30, t+60, …, t+180 共 6 个时次。

## 目录

```
cf1.sh                  公共配置（路径、时间窗口、预测模式），可被环境变量或 config.local.sh 覆盖
config.local.sh.example 本机配置示例
run_all.sh              流水线入口（cron 每 10 分钟调用），带 flock 防重入
run_web.sh              启动网页服务
setup.sh                直接安装：编译 hisd2netcdf + 创建 Python 环境
Dockerfile, docker-compose*.yml, .env.example   容器部署
requirements.txt        依赖（requirements-lock.txt 为实际测试通过的完整版本）
nowcast/                核心库：模型加载、切块与融合、预测、观测、检验、绘图
web/                    网页服务（FastAPI）与前端（Leaflet + ECharts，本地文件）
code/                   流水线各步骤脚本
tools/                  历史数据下载、回算、容器内定时器、静态演示导出（export_static.py、build_site.sh）
site/data/              静态演示数据（GitHub Pages，由 .github/workflows/pages.yml 发布）
bin/hisd2/              JMA 提供的 HSD → NetCDF 转换程序源码
docs/DEPLOY.md          部署与使用说明
modelconfig/            模型文件：model_unet.hdf5、scalerx.pkl、scalery.pkl、regions.npy（约 39 MB）
```

运行时生成（已在 `.gitignore` 中）：`temp/`、`temp_nc/`、`model_input_nc/`、`model_3hour_prediction/`、`obs/`、`figure/`、`time_log*/`、`logs/`。

## 注意

- 模型由 Keras 2.4 保存（`.hdf5`）。TensorFlow ≥ 2.16 默认的 Keras 3 无法读取，需要安装同版本的 `tf_keras`（requirements 中已包含）。
- 观测检验默认使用 NASA GPM IMERG（与训练标签一致，Early 版约 4 小时延迟），需要在 `.env` 中设置 Earthdata 令牌 `EARTHDATA_TOKEN`；
  没有账号时可改用 NOAA CMORPH（`OBS_SOURCE=cmorph`，无需账号，约滞后数月）。见 [docs/DEPLOY.md](docs/DEPLOY.md#62-观测降水检验用)。
- 网页底图来自 Natural Earth，不是中国标准地图。
