# 降水短临预报：流水线 + 网页服务（Ubuntu 24.04，Python 3.12）
#   CPU：docker build -t precip-nowcast:cpu .
#   GPU：docker build --build-arg TF_VARIANT=gpu -t precip-nowcast:gpu .
# 国内网络可指定镜像源，例如：
#   --build-arg APT_MIRROR=https://mirrors.tuna.tsinghua.edu.cn \
#   --build-arg PIP_MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple
ARG BASE_IMAGE=ubuntu:24.04

# ---- 编译 hisd2netcdf ----
FROM ${BASE_IMAGE} AS build
ARG APT_MIRROR=
RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i -E "s#https?://(archive|security)\.ubuntu\.com#$APT_MIRROR#g" /etc/apt/sources.list.d/ubuntu.sources; fi \
    && apt-get update && apt-get install -y --no-install-recommends gcc make libc6-dev libnetcdf-dev \
    && rm -rf /var/lib/apt/lists/*
COPY bin/hisd2 /src/hisd2
RUN make -C /src/hisd2 clean && make -C /src/hisd2

# ---- 运行环境 ----
FROM ${BASE_IMAGE}
ARG TF_VARIANT=cpu
ARG APT_MIRROR=
ARG PIP_MIRROR=
# netcdf-bin 会带上与发行版匹配的 libnetcdf 运行库；bzip2 用于解压 HSD
RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i -E "s#https?://(archive|security)\.ubuntu\.com#$APT_MIRROR#g" /etc/apt/sources.list.d/ubuntu.sources; fi \
    && apt-get update && apt-get install -y --no-install-recommends \
       python3 python3-venv ca-certificates netcdf-bin bzip2 util-linux tzdata \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app
COPY requirements.txt .
RUN if [ "$TF_VARIANT" = "cpu" ]; then sed -i 's/^tensorflow\[and-cuda\]/tensorflow/' requirements.txt; fi \
    && pip install --no-cache-dir ${PIP_MIRROR:+-i $PIP_MIRROR} -r requirements.txt
# 出图用的海岸线数据（cartopy 首次使用时下载），构建时预先缓存，运行时无需联网
RUN python -c "import cartopy.io.shapereader as s; [s.natural_earth(resolution=r, category=c, name=n) for r in ('110m', '50m', '10m') for c, n in (('physical', 'land'), ('physical', 'coastline'), ('cultural', 'admin_0_boundary_lines_land'))]"
COPY . .
COPY --from=build /src/hisd2/hisd2netcdf /app/bin/hisd2/hisd2netcdf
ENV WORK_DIR=/work MODEL_DIR=/models DATA_DIR=/data OBS_DIR=/work/obs PYTHON=python \
    TF_CPP_MIN_LOG_LEVEL=2 PYTHONUNBUFFERED=1
VOLUME ["/work"]
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=10s CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/api/health',timeout=5)" || exit 1
CMD ["./run_web.sh"]
