"""
配置：与 cf1.sh 使用相同的环境变量名，未设置时取相对仓库目录的默认值。

    WORK_DIR    中间文件、预测结果的根目录（默认：仓库目录）
    MODEL_DIR   模型目录（默认：<仓库>/modelconfig）
    OBS_DIR     观测降水缓存目录（默认：$WORK_DIR/obs）
    DATA_DIR    葵花 HSD 原始数据目录（默认：<仓库>/data/himawari9）
    OBS_SOURCE  观测来源：imerg | cmorph | local | none（默认 imerg，与模型训练标签一致）
"""
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

REPO_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# 网格与模型常量
# ---------------------------------------------------------------------------
GRID_RES = 0.1
LAT_MIN, LAT_MAX = 0.0, 45.0
LON_MIN, LON_MAX = 100.0, 145.0
NLAT = NLON = 451
TILE = 128                 # 模型输入/输出的空间大小
N_PAST = 6                 # 输入时次数
N_LEAD = 6                 # 输出时次数
STEP_MIN = 30              # 时次间隔（分钟）
BANDS = [8, 9, 10, 11, 13, 14, 16]

# 原业务默认单区域（江淮–华东）左下角
DEFAULT_LAT0, DEFAULT_LON0 = 24.0, 116.0


def grid_lat():
    return np.round(LAT_MIN + GRID_RES * np.arange(NLAT), 2)


def grid_lon():
    return np.round(LON_MIN + GRID_RES * np.arange(NLON), 2)


def _path(env, default):
    v = os.environ.get(env)
    return Path(v).expanduser() if v else Path(default)


@dataclass
class Settings:
    work_dir: Path
    model_dir: Path
    obs_dir: Path
    obs_source: str
    data_dir: Path = REPO_DIR / "data" / "himawari9"
    bin_dir: Path = REPO_DIR / "bin"

    @property
    def temp_dir(self):
        return self.work_dir / "temp"

    @property
    def temp_nc_dir(self):
        return self.work_dir / "temp_nc"

    @property
    def model_input_dir(self):
        return self.work_dir / "model_input_nc"

    @property
    def pred_dir(self):
        return self.work_dir / "model_3hour_prediction"

    @property
    def model_path(self):
        return self.model_dir / "model_unet.hdf5"

    @property
    def scaler_x_path(self):
        return self.model_dir / "scalerx.pkl"

    @property
    def scaler_y_path(self):
        return self.model_dir / "scalery.pkl"

    @property
    def regions_path(self):
        return self.model_dir / "regions.npy"


def get_settings():
    work = _path("WORK_DIR", REPO_DIR)
    return Settings(
        work_dir=work,
        model_dir=_path("MODEL_DIR", REPO_DIR / "modelconfig"),
        obs_dir=_path("OBS_DIR", work / "obs"),
        obs_source=os.environ.get("OBS_SOURCE", "imerg").strip().lower(),
        data_dir=_path("DATA_DIR", REPO_DIR / "data" / "himawari9"),
        bin_dir=_path("BIN_DIR", REPO_DIR / "bin"),
    )
