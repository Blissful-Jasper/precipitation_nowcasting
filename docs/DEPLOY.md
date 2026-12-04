# 部署与使用说明

本文说明如何在一台新的电脑或服务器上部署降水短临预报系统（数据处理流水线 + 网页），以及网页的使用方法。

## 1. 系统组成

```
葵花 9 号 HSD 原始数据 (DATA_DIR/<YYYYMMDD>/<HHMM>/*.DAT.bz2)
        │  步骤 1  convert_nc.sh → code/01_convert.py（解压 + hisd2netcdf 转 0.1° 网格，7 个红外波段）
        ▼
temp_nc/<YYYYMMDD>/NC_HS_H09_<时次>_FLDK_R100.nc               每 10 分钟一个
        │  步骤 2  create_nc.sh → code/02_create_model_input.py（取过去 3 小时、每 30 分钟一个时次，共 6 个）
        ▼
model_input_nc/<YYYYMMDD>/Model_input_<t0>-<t5>_FLDK_R100.nc   0–45°N, 100–145°E, 451×451
        │  步骤 3  predict_nc.sh → code/03_model_pred.py（U-Net，nowcast/ 核心库）
        ▼
model_3hour_prediction/<YYYYMMDD>/NC_Pred_<t0>-<t5>_R100_f30_<模式>.nc   未来 6 个时次（3 小时）
        │
        ├─ 网页服务 web/app.py：选择起报时间 / 模式 / 区域，按需运行预测，叠加观测检验
        └─ 观测（检验用）：GPM IMERG（与训练标签一致）或 NOAA CMORPH 按需下载，或本地观测文件 → obs/
```

预测模式：

| 模式 | 范围 | 说明 |
|---|---|---|
| `single` | 任选一个 128×128（12.8°×12.8°）区域 | 与原业务一致，默认 24–36.7°N、116–128.7°E |
| `mosaic` | 全区域 0–45°N、100–145°E | 64 格步长重叠滑窗（49 块），余弦平方权重融合，无拼接边界 |
| `legacy` | 全区域 | 原 `regions.npy` 的 16 块直接拼接，有拼接边界，仅作对比 |

在 2023-06-21 个例上实测：原 16 块在拼缝处的格点间跳变是其他位置的约 2.9 倍；融合后约 1.2 倍，与正常降水梯度相当。

## 2. 硬件与系统要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Linux x86_64（已测试 Ubuntu 24.04）。Windows / macOS 通过 Docker Desktop 运行（见 §5） |
| CPU / 内存 | 4 核 / 8 GB 以上即可。单区域推理约 0.1 s，全区域 49 块约 2 s（CPU） |
| GPU | 可选。推理计算量很小，GPU 只能节省几秒；耗时主要在步骤 1 的数据转换（约 15 s/时次） |
| 磁盘 | 原始数据约 57 MB/时次（只保留 S02–S05 分段）；中间文件约 6 MB/时次；Docker 镜像约 4.2 GB（CPU） |
| 网络 | 部署时需要下载依赖；运行时只有“按需下载观测（IMERG / CMORPH）”和“在线底图”需要联网，其余可完全离线 |

## 3. 方式 A：Docker 部署（推荐，换机器最省事）

### 3.1 准备

1. 安装 Docker（含 compose 插件）：<https://docs.docker.com/engine/install/>
2. GPU（可选）：安装 NVIDIA 驱动和 [nvidia-container-toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)，
   确认 `docker run --rm --gpus all ubuntu nvidia-smi` 能看到显卡。
3. 获取代码（模型文件 `model_unet.hdf5`、`scalerx.pkl`、`scalery.pkl`、`regions.npy` 已在仓库的 `modelconfig/` 中，约 39 MB）：

```bash
git clone <仓库地址> precipitation_nowcasting
```

```bash
cd precipitation_nowcasting
```

4. 配置目录：

```bash
cp .env.example .env
```

编辑 `.env`：需要观测检验时设置 `EARTHDATA_TOKEN`（见 §6.2）。默认 `HIMAWARI_FETCH=aws`，
实时数据自动从 NOAA 公开数据下载，不需要本地数据源；已有业务数据同步时，把 `HIMAWARI_FETCH` 留空并设置 `DATA_HOST_DIR`。

### 3.2 构建与启动

CPU：

```bash
docker compose up -d --build
```

GPU：

```bash
TF_VARIANT=gpu docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

国内网络构建较慢时，可使用镜像源：

```bash
docker compose build --build-arg APT_MIRROR=https://mirrors.tuna.tsinghua.edu.cn --build-arg PIP_MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple
```

```bash
docker compose up -d
```

启动后：

- `web` 容器：网页服务，浏览器打开 `http://<服务器IP>:8000`
- `pipeline` 容器：每 10 分钟检查一次。`HIMAWARI_FETCH=aws` 时下载 NOAA 上最新的完整时次并预测（起报时刻为整点 / 半点，
  葵花数据约 15–20 分钟延迟，即约 20–50 分钟内出最新预报）；留空时对 `DATA_HOST_DIR` 中的数据运行原流水线

常用命令：

```bash
docker compose logs -f pipeline
```

```bash
docker compose ps
```

```bash
docker compose down
```

### 3.3 任意时段（历史个例或最近几小时）

最简单的是在网页上操作：“数据获取与预测”中选择起止起报时刻，点“获取数据并预测”（见 §7）。命令行等价操作：

```bash
docker compose run --rm pipeline python tools/run_range.py 202306210530 202306210930
```

会自动下载所需的葵花数据（每个起报时刻需要前 2.5 小时的 6 个时次）、转换、合成输入并预测，已有的结果会跳过。
葵花 9 号数据从 2022-12-13 起可用；一次最多 48 个起报时刻（`--max-issues` 可改）。刷新网页即可选择这些时次。

## 4. 方式 B：直接安装（Linux）

```bash
sudo apt-get install -y gcc make bzip2 libnetcdf-dev python3-venv
```

```bash
./setup.sh
```

无 GPU 时用 `CPU_ONLY=1 ./setup.sh`。脚本会编译 `bin/hisd2/hisd2netcdf`、在 `.venv/` 安装依赖、生成 `config.local.sh`。
编辑 `config.local.sh` 设置 `DATA_DIR` 等路径后：

```bash
./run_all.sh
```

```bash
./run_web.sh
```

定时任务（`crontab -e`），二选一。自动从 NOAA 下载最新数据并预测：

```
*/10 * * * * cd /path/to/precipitation_nowcasting && . ./cf1.sh > /dev/null && $pypath tools/run_range.py --latest --hours 1 --prune-downloaded >> logs/realtime.log 2>&1
```

或对 `DATA_DIR` 中由其他程序同步的数据运行原流水线：

```
*/10 * * * * /path/to/precipitation_nowcasting/run_all.sh >> /path/to/precipitation_nowcasting/logs/cron.log 2>&1
```

网页服务开机自启（systemd，路径按实际修改），保存为 `/etc/systemd/system/nowcast-web.service`：

```ini
[Unit]
Description=Precipitation nowcast web
After=network.target

[Service]
WorkingDirectory=/path/to/precipitation_nowcasting
ExecStart=/path/to/precipitation_nowcasting/run_web.sh
Restart=always
User=nowcast

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now nowcast-web
```

已有 conda 环境也可以：`pip install -r requirements.txt`（或 `requirements-lock.txt` 完全复现测试环境），
`make -C bin/hisd2`，然后在 `config.local.sh` 中设置 `PYTHON=<conda 环境>/bin/python`。

## 5. Windows / macOS

- **Windows**：安装 Docker Desktop（WSL2 后端），按方式 A 操作。GPU 需要较新的 NVIDIA 驱动，Docker Desktop 的 WSL2 后端支持 `--gpus`。
  也可以在 WSL2 的 Ubuntu 中按方式 B 安装。
- **macOS**：安装 Docker Desktop，按方式 A 用 CPU 版。Apple Silicon 上会构建 arm64 镜像；这一组合本次没有测试过。

## 6. 数据

### 6.1 卫星数据（模型输入）

需要葵花 9 号 HSD 全圆盘数据中 B08、B09、B10、B11、B13、B14、B16 七个波段（R20，2 km），
按 `DATA_DIR/<YYYYMMDD>/<HHMM>/` 存放（`HHMM` 为观测开始时刻，UTC，每 10 分钟一个），文件名保持原样（`*_B08_FLDK_R20_S0210.DAT.bz2` 等）。

可选来源：

- 气象部门通过 HimawariCast / CMACast 等渠道接收的业务数据；
- JAXA P-Tree（注册后可获取 HSD）；
- NOAA 在 AWS 上的公开数据 `noaa-himawari9`：无需账号，2022-12-13 至今，最新时次约 15–20 分钟后可用。
  网页的“数据获取与预测”、`tools/run_range.py`、`HIMAWARI_FETCH=aws` 和 GitHub Actions 实时网站都用这个来源。

如果数据源的目录结构不同，写一个同步脚本把文件链接 / 复制到上述结构即可，流水线只认目录和文件名中的波段、分段信息。

### 6.2 观测降水（检验用）

环境变量 `OBS_SOURCE`：

- `imerg`（默认）：NASA GPM IMERG V07，30 分钟、0.1°，**与模型训练时的降水标签一致**。网页按需从 GES DISC 下载，
  裁剪并插值到本系统网格，缓存在 `obs/`。`IMERG_RUN` 选择版本：

  | `IMERG_RUN` | 延迟 | 用途 |
  |---|---|---|
  | `early`（默认） | 约 4 小时 | 准实时检验 |
  | `late` | 约 14 小时 | 次日检验 |
  | `final` | 约 3.5 个月 | 精度最高，历史个例检验 |

  文件版本（如 V07B、V07C）随时段不同，程序从目录列表中自动识别；需要固定版本时设置 `IMERG_VERSION`。

  需要 NASA Earthdata 令牌（不需要密码）：
  1. 登录 <https://urs.earthdata.nasa.gov>（没有账号先免费注册）；
  2. **Applications → Authorized Apps → Approve More Applications**，授权 **NASA GESDISC DATA ARCHIVE**（只需一次，否则下载返回 401）；
  3. **Generate Token** 生成令牌（有效期约 60 天，到期后重新生成）；
  4. Docker 部署写入 `.env` 的 `EARTHDATA_TOKEN=`；直接安装写入 `config.local.sh`：`export EARTHDATA_TOKEN=...`。
     两个文件都在 `.gitignore` 中，不要提交到仓库。

  令牌缺失或过期时，网页“观测”提示中会显示“认证失败”。命令行检查：

  ```bash
  .venv/bin/python -m nowcast.obs 202306210500 202306211030
  ```

- `cmorph`：NOAA CMORPH CDR，30 分钟、8 km，AWS 公开数据，**无需账号**，按需下载并插值到 0.1°。
  CMORPH CDR 是再处理产品，约滞后数月，只适合历史个例检验；与训练标签不同源，评分会略有差别。
- `local`：只读取 `OBS_DIR` 中已有的标准格式文件，可用于 CMPAS 融合降水等其他观测：
  - 文件：`OBS_DIR/<YYYYMMDD>/OBS_<来源>_<YYYYMMDD>_<HHMM>.nc`，`HHMM` 为 30 分钟累积时段的开始时刻；
  - 变量：`precip(lat, lon)`，单位 mm/h；不在 0.1° 网格上时会自动插值；
  - 可直接调用 `nowcast.obs.write_std(path, precip, source, time, lat, lon)` 生成。
- `none`：不做检验。

下载失败的时次会记一个 `.missing` 标记，30 分钟内不再重试（尚未发布的数据不会被反复请求）；认证失败不记标记。

> 时间约定（与训练一致）：起报时刻 t 为最后一个输入时次，输入 t−150 … t，输出 t+30 … t+180 min。
> 例如 t = 05:30 时，第一个预报时次为 06:00，与 IMERG 时间为 06:00 的文件（文件名 `S060000-E062959`，
> 即文件内 `time` 变量的值）比较。

## 7. 网页使用

![网页概览](images/web_overview.png)

1. **起报时间 t**：最后一个输入时次（UTC，括号内为北京时）。输入为 t−150 min … t，预报为 t+30 … t+180 min。
   勾选“跟随最新起报”后，有新的预测时自动切换过去（配合实时运行使用）。
   **数据获取与预测**：显示葵花数据和观测当前可获取的范围（例如葵花最新 13:00、IMERG Early 最新 07:30，
   即起报 ≤ 04:30 可完整检验）。选择起止起报时刻（UTC，整点或半点），或点“最新”“最近 3 小时”“最近可检验”，
   再点“获取数据并预测”：服务器自动下载所需数据并预测，显示进度，完成后切换到新结果。一次只运行一个任务；
   服务对外公开时可设置 `ENABLE_JOBS=0` 关闭此功能。
2. **预测模式**：单区域 / 全区域平滑融合 / 原 16 块拼接。切换后自动运行（已有结果直接读取）。
3. **区域**：下拉选择默认区域或原 16 个分区，也可在地图上点击（以点击处为中心选 128×128），或直接输入南界、西界。
   单区域模式下即预测区域；全区域模式下用作检验和时间序列的统计区域。
4. **点击地图时 → 查看单点时间序列**：点击任意点，右下图显示该点（3×3 格平均）观测与预测的时间曲线。
5. **预报时效**滑块与**播放**：查看 +30 到 +180 分钟。左图为预测，右图为同一时刻的观测；两图联动缩放。
   可叠加最近一次输入的 B13 红外亮温，显示切块边界，或打开在线底图。
6. **检验**：
   - 区域平均降水时间序列：起报前 3 小时观测 + 未来 3 小时观测、模型预测、持续性基准；
   - 分级评分：CSI(TS)、POD、FAR、FSS（0.5° 邻域）随时效变化，阈值可选 0.1/1/2/5/10 mm/h；
   - 误差：RMSE、平均偏差、相关系数；
   - 分时效评分表，模型 CSI 优于持续性基准时以绿色标出。
7. **下载预测 NetCDF**；**API 文档**（`/api/docs`）列出所有接口，可供其他系统调用。

拼接边界对比（同一时次，左：原 16 块直接拼接，右：平滑融合）：

![拼接边界对比](images/seam_compare.png)

### 7.1 GitHub Pages 网站（近实时 + 个例）

地址：<https://blissful-jasper.github.io/precipitation_nowcasting/>

GitHub Pages 只能托管静态文件，不能运行模型。网站用同一套前端读取预先算好的结果，计算由 GitHub Actions
（`.github/workflows/site.yml`，公开仓库免费）完成：

- **每小时自动更新**：从 NOAA 下载最新的葵花数据并预测，导出最近 24 小时的起报时刻；GPM IMERG Early 发布后
  （约 4–5 小时）自动补上检验。最新预报大约在观测后 30–90 分钟出现在网站上（葵花数据延迟 + 每小时一次 + 运行约 10 分钟；
  GitHub 的定时任务有时会再延迟几十分钟）。勾选“跟随最新起报”可自动切换到最新结果。
- **回算任意时段**：仓库 **Actions → Update site → Run workflow**，填写起止起报时刻（UTC，`YYYYmmddHHMM`，整点或半点，
  最多 48 个），约 10–30 分钟后出现在网站上，并一直保留。
- **个例**：`site/data/` 中的 2023-06-21（随仓库提交，始终保留）。

网站上可以切换起报时间、三种模式、17 个预设区域，查看预测与观测对比、动画和全部检验图表；
不能现场运行预测、选任意区域、查询单点时间序列或下载 NetCDF（这些用自己部署的完整版）。

**首次启用**：
1. 仓库 **Settings → Pages → Build and deployment → Source** 选 **GitHub Actions**；
2. **Settings → Secrets and variables → Actions → New repository secret**，名称 `EARTHDATA_TOKEN`，值为 Earthdata 令牌
   （§6.2；令牌约 60 天过期，过期后更新这里）。没有时网站只显示预测，不显示检验。

实时结果保存在 Actions 缓存中（`rt-state-*`，每次运行替换）。缓存丢失时（例如 7 天没有运行）从下一次运行重新累积。
仓库 60 天没有提交时，GitHub 会暂停定时任务，在 Actions 页面重新启用即可。

> - 私有仓库使用 Pages 需要 GitHub Pro / Team 等付费计划；免费账号需要把仓库设为公开才能启用。
> - **Pages 网站是公开的**（即使仓库是私有的），任何人拿到地址都能访问。网站中只有预测和观测图像、检验结果，不包含模型文件和代码。

**更换个例数据**（`site/data/`）：

1. 启动完整版网页服务，并准备好要展示的起报时刻（模型输入和观测）；
2. 导出（只依赖 Python 标准库；缺少的预测会由服务自动运行）：

```bash
python3 tools/export_static.py --server http://127.0.0.1:8000 --out site/data --date 20230621
```

3. 本地预览（可选）：

```bash
tools/build_site.sh _site && python3 -m http.server -d _site 8080
```

4. 提交 `site/data/` 并推送到 `main`。

一个个例（9 个起报时刻 × 3 种模式 × 17 个区域）约 14 MB、1800 个文件。

## 8. 本次实际测试过的内容

- Docker（Ubuntu 24.04 基础镜像、CPU 版 TensorFlow 2.22 + tf_keras 2.22）从零构建；在空工作目录中用 compose 运行：
  - 历史回算（步骤 1–3）；
  - `run_all.sh` 定时周期；
  - 网页服务。
- 容器内与宿主机（Python 3.13）对同一起报时次的预测结果逐格点完全一致。
- 网页在 Chromium 中各功能可用，无前端报错。
- IMERG Early 观测（2023-06-21）下载、裁剪、插值和网页检验。
- 静态演示网站：导出、组装，并用普通静态文件服务器在 Chromium 中测试各项操作，无报错、无缺失文件。
- 实时数据（2026-12-04）：从 NOAA AWS 下载最新时次并预测（单个起报时刻约 2 分钟，含下载 6 个时次）；
  网页“数据获取与预测”任务；IMERG V07C 文件的自动识别与检验；`tools/site_update.sh` 的实时更新与导出。
- 模型（Keras 2.4 保存）在 TF 2.22 下通过 tf_keras 正确加载；scaler（scikit-learn 1.3 保存）在 1.9 下正确读取。

未测试：GPU 镜像的实际运行（构建方式与 CPU 版相同，只多安装 CUDA 库）、Windows / macOS、实时数据接入。

## 9. 常见问题

- **模型加载失败（Conv2DTranspose / Keras 3）**：安装与 TensorFlow 同版本的 `tf_keras`，例如 TF 2.22 对应 `tf_keras~=2.22.0`。
- **scikit-learn 版本警告**：scaler 为 1.3 版本保存，代码已屏蔽该警告；StandardScaler 只含均值和方差，跨版本读取结果一致。
- **离线服务器**：网页所需的前端库和底图已放在 `web/static/`，无需联网；Docker 镜像构建时已缓存出图用的海岸线。
  离线时观测只能用 `local` 来源。
- **IMERG 下载返回 401 / 认证失败**：检查 `EARTHDATA_TOKEN` 是否过期，以及是否在 Earthdata 中授权了 NASA GESDISC DATA ARCHIVE（§6.2）。
- **地图边界**：底图来自 Natural Earth，不是中国标准地图。正式业务展示请用带审图号的标准地图数据替换
  `web/static/basemap.geojson`（GeoJSON，`properties.kind` 取 `coast` / `border` / `province`）。
- **反向代理 / HTTPS**：网页只用相对路径，可直接放在 nginx 的子路径下，例如 `location /nowcast/ { proxy_pass http://127.0.0.1:8000/; }`。
- **端口被占用**：修改 `.env` 中的 `WEB_PORT`，或直接安装时设置 `WEB_PORT` 环境变量。
