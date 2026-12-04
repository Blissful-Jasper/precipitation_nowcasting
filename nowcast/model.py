"""模型加载与逐块（128×128）推理。"""
import os
import threading
import warnings

import joblib
import numpy as np
from scipy.ndimage import distance_transform_edt

from .config import N_LEAD, N_PAST, TILE

# 亮温合理范围 (K)，超出视为无效并用空间最近邻填补
TBB_VALID_MIN = 150.0
TBB_VALID_MAX = 350.0


def setup_tensorflow():
    """导入 TensorFlow 并配置 GPU（按需分配显存）。没有 GPU 时自动使用 CPU。"""
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    import tensorflow as tf
    gpus = tf.config.list_physical_devices("GPU")
    for gpu in gpus:
        try:
            tf.config.experimental.set_memory_growth(gpu, True)
        except RuntimeError:
            pass
    return tf, gpus


def load_keras_model(model_path):
    """
    模型由 Keras 2.4 保存为 HDF5。TF>=2.16 默认的 Keras 3 无法读取（Conv2DTranspose 配置不兼容），
    因此优先用 tf_keras（Keras 2 的独立包），没有安装时再试 tf.keras（TF<=2.15 时即 Keras 2）。
    """
    tf, gpus = setup_tensorflow()
    errors = []
    try:
        import tf_keras
        return tf_keras.models.load_model(model_path, compile=False), tf, gpus, f"tf_keras {tf_keras.__version__}"
    except ImportError:
        pass
    except Exception as e:  # noqa: BLE001
        errors.append(f"tf_keras: {type(e).__name__}: {e}")
    try:
        return tf.keras.models.load_model(model_path, compile=False), tf, gpus, f"tf.keras {tf.keras.__version__}"
    except Exception as e:  # noqa: BLE001
        errors.append(f"tf.keras: {type(e).__name__}: {e}")
    raise RuntimeError(
        f"Cannot load {model_path}. Install tf_keras matching your TensorFlow version "
        f"(pip install 'tf_keras~=<TF 版本>'). Details: " + " | ".join(errors))


def fill_nans_2d(field):
    """用最近邻有效值填补二维场中的 NaN。"""
    nan_mask = np.isnan(field)
    if not nan_mask.any():
        return field
    if nan_mask.all():
        raise ValueError("Field is entirely invalid, cannot fill.")
    indices = distance_transform_edt(nan_mask, return_distances=False, return_indices=True)
    return field[tuple(indices)]


def clean_input(x, max_invalid_fraction=0.5):
    """
    x: (time, lat, lon, band) 亮温。NaN（hisd2netcdf 的 -1 填充值）和不合理值替换为空间最近邻有效值。
    返回 (cleaned, invalid_fraction)。
    """
    x = np.array(x, dtype=np.float32, copy=True)
    x[(x < TBB_VALID_MIN) | (x > TBB_VALID_MAX)] = np.nan
    invalid_fraction = float(np.isnan(x).mean())
    if invalid_fraction > max_invalid_fraction:
        raise ValueError(f"Too much invalid input data ({invalid_fraction:.1%})")
    if invalid_fraction > 0:
        for t in range(x.shape[0]):
            for b in range(x.shape[3]):
                x[t, :, :, b] = fill_nans_2d(x[t, :, :, b])
    return x, invalid_fraction


def to_features(x_tile):
    """
    (time, lat, lon, band) -> (lat, lon, time*band)，通道顺序 time 在外层、band 在内层
    （通道 k = t*7 + b），与原 reshape_input_x 及训练时一致。
    """
    t, h, w, b = x_tile.shape
    return np.transpose(x_tile, (1, 2, 0, 3)).reshape(h, w, t * b)


class Predictor:
    """加载一次模型，可多次推理；线程安全（推理串行）。"""

    def __init__(self, model_path, scaler_x_path, scaler_y_path):
        for p in (model_path, scaler_x_path, scaler_y_path):
            if not os.path.exists(p):
                raise FileNotFoundError(p)
        self.model, tf, gpus, self.backend = load_keras_model(str(model_path))
        self.device = ", ".join(g.name for g in gpus) if gpus else "CPU"
        self.tf_version = tf.__version__
        with warnings.catch_warnings():
            # scaler 由 scikit-learn 1.3 保存；StandardScaler 结构简单，新版本读取结果一致
            warnings.simplefilter("ignore")
            self.scaler_x = joblib.load(scaler_x_path)
            self.scaler_y = joblib.load(scaler_y_path)
        expect_x = TILE * TILE * N_PAST * 7
        expect_y = TILE * TILE * N_LEAD
        if self.scaler_x.n_features_in_ != expect_x or self.scaler_y.n_features_in_ != expect_y:
            raise ValueError("Scaler feature count does not match a 128x128 model")
        self._lock = threading.Lock()

    def describe(self):
        return f"TensorFlow {self.tf_version} ({self.backend}), device: {self.device}"

    def predict_tiles(self, x, tiles, batch_size=16):
        """
        x: 已清洗的 (6, NLAT, NLON, 7) 亮温；tiles: [(i0, j0), ...] 每块左下角格点索引。
        返回 (n_tiles, 128, 128, 6) 降水（mm/h，非负）。
        """
        feats = np.stack([to_features(x[:, i0:i0 + TILE, j0:j0 + TILE, :]) for i0, j0 in tiles])
        n = len(feats)
        flat = self.scaler_x.transform(feats.reshape(n, -1)).reshape(feats.shape).astype(np.float32)
        with self._lock:
            y = self.model.predict(flat, batch_size=batch_size, verbose=0)
        y = self.scaler_y.inverse_transform(y.reshape(n, -1)).reshape(y.shape)
        y = np.expm1(y)
        y[y < 0] = 0
        return y.astype(np.float32)
