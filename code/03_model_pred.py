#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Tue Aug 15 22:43:51 2023

@author: xpji

步骤 3：读取 6 个时次（3 小时）的葵花亮温，用 U-Net 预测随后 6 个时次（3 小时，
间隔 30 分钟）的降水，输出：
    <output_path>/<YYYYMMDD>/NC_Pred_<t0>-<t5>_R100_f30.nc
成功时打印输出路径和 'saved'，退出码 0；否则退出码非 0。
"""
import argparse
import os
import sys

import joblib
import metpy.calc as mpcalc
import numpy as np
import pandas as pd
import xarray as xr
from scipy.ndimage import distance_transform_edt

# 预测区域：24–36.7°N, 116–128.7°E，128×128 格点
LAT_RANGE = (24, 36.79)
LON_RANGE = (116, 128.79)
N_PAST = 6
TIME_STEP = pd.Timedelta(minutes=30)
SMOOTH_N = 8
# 亮温合理范围 (K)，超出视为无效并用最近邻填补
TBB_VALID_MIN = 150.0
TBB_VALID_MAX = 350.0


def setup_tensorflow():
    """导入 TensorFlow 并配置 GPU（按需分配显存）。没有 GPU 时自动使用 CPU。"""
    import tensorflow as tf
    gpus = tf.config.list_physical_devices('GPU')
    for gpu in gpus:
        try:
            tf.config.experimental.set_memory_growth(gpu, True)
        except RuntimeError:
            pass
    print(f"TensorFlow {tf.__version__}, GPUs: {[g.name for g in gpus] or 'none (using CPU)'}")
    return tf


def load_keras_model(tf, model_path):
    """
    加载 .hdf5 模型。Keras 3（TF>=2.16）对旧版 HDF5 模型兼容性较差，
    失败时尝试 tf_keras（pip install tf_keras）。
    """
    try:
        return tf.keras.models.load_model(model_path, compile=False)
    except Exception as e:
        try:
            import tf_keras
        except ImportError:
            raise RuntimeError(
                f"Failed to load {model_path} with tf.keras ({e}); "
                "install tf_keras matching your TensorFlow version, or use the TF version the model was trained with"
            ) from e
        print(f"tf.keras failed to load model ({type(e).__name__}), falling back to tf_keras")
        return tf_keras.models.load_model(model_path, compile=False)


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
    x: (time, lat, lon, band)。将 NaN（hisd2netcdf 的 -1 填充值被 xarray 解码为 NaN）
    和不合理亮温替换为空间最近邻有效值。无效比例过高则报错。
    """
    x = np.array(x, dtype=np.float32, copy=True)
    x[(x < TBB_VALID_MIN) | (x > TBB_VALID_MAX)] = np.nan
    invalid_fraction = np.isnan(x).mean()
    if invalid_fraction > 0:
        print(f"Invalid input fraction: {invalid_fraction:.4f}, filling with nearest valid values")
    if invalid_fraction > max_invalid_fraction:
        raise ValueError(f"Too much invalid input data ({invalid_fraction:.1%})")
    for t in range(x.shape[0]):
        for b in range(x.shape[3]):
            x[t, :, :, b] = fill_nans_2d(x[t, :, :, b])
    return x


def reshape_input_x(input_x):
    """
    (time, lat, lon, band) -> (samples, lat, lon, time*band)
    通道顺序：time 在外层、band 在内层，与训练时保持一致。
    """
    if len(input_x) < N_PAST:
        raise ValueError("输入数据长度不够")
    windows = np.array([input_x[k:k + N_PAST] for k in range(len(input_x) - N_PAST + 1)])
    # (samples, time, lat, lon, band) -> (samples, lat, lon, time, band) -> 合并最后两维
    trainx = np.transpose(windows, (0, 2, 3, 1, 4))
    s, h, w, t, b = trainx.shape
    return trainx.reshape(s, h, w, t * b)


class ModelPred:
    def __init__(self, sat_path, scaler_x_path, model_path, scaler_y_path, output_path):
        self.output_path = output_path
        with xr.open_dataset(sat_path) as ds:
            self.sat_data = ds.sortby('lat').load()

        self.tf = setup_tensorflow()
        self.model = load_keras_model(self.tf, model_path)
        self.scaler_x = joblib.load(scaler_x_path)
        self.scaler_y = joblib.load(scaler_y_path)

    def scaler_inverse(self, y_pred):
        y = self.scaler_y.inverse_transform(y_pred.reshape(y_pred.shape[0], -1)).reshape(y_pred.shape)
        y = np.expm1(y)
        y[y < 0] = 0
        return y

    @staticmethod
    def forecast_times(input_times):
        """输入 6 个时次 -> 预报 6 个时次，整体后移 3 小时。"""
        t = pd.to_datetime(input_times)
        return pd.date_range(start=t[0] + N_PAST * TIME_STEP, end=t[-1] + N_PAST * TIME_STEP,
                             freq=TIME_STEP).to_pydatetime()

    def predict(self):
        ds = self.sat_data.tbb.sel(lat=slice(*LAT_RANGE), lon=slice(*LON_RANGE))
        ds = ds.transpose('time', 'lat', 'lon', 'band')
        if ds.sizes['time'] != N_PAST:
            raise ValueError(f"Expected {N_PAST} input time steps, got {ds.sizes['time']}")
        new_time = self.forecast_times(ds.time.values)

        x = clean_input(ds.values)
        x_res = reshape_input_x(x)
        print('model input shape:', x_res.shape)
        x_scale = self.scaler_x.transform(x_res.reshape(x_res.shape[0], -1)).reshape(x_res.shape)

        y_pred = self.scaler_inverse(self.model.predict(x_scale, verbose=0))
        y = y_pred[0]  # (lat, lon, f_time)
        if y.shape[-1] != len(new_time):
            raise ValueError(f"Model output has {y.shape[-1]} time steps, expected {len(new_time)}")

        # 只在水平方向平滑：metpy 的 smooth_gaussian 作用于最后两个维度，
        # 因此先转成 (time, lat, lon)，平滑后再转回 (lat, lon, time)
        y_tll = np.transpose(y, (2, 0, 1))
        y_smooth = np.asarray(mpcalc.smooth_gaussian(y_tll, SMOOTH_N))
        y_smooth = np.transpose(y_smooth, (1, 2, 0))
        y_smooth[y_smooth < 0] = 0

        ds_all = xr.Dataset({'precip': (['latitude', 'longitude', 'time'], y_smooth.astype(np.float32))},
                            coords={'time': new_time,
                                    'longitude': ds.lon.data,
                                    'latitude': ds.lat.data})
        ds_all['precip'].attrs.update(long_name='predicted precipitation', units='mm/h')

        output_date_dir = os.path.join(self.output_path, new_time[0].strftime('%Y%m%d'))
        os.makedirs(output_date_dir, exist_ok=True)
        predict_output_path = os.path.join(
            output_date_dir,
            'NC_Pred_' + new_time[0].strftime('%Y%m%d_%H%M') + '-'
            + new_time[-1].strftime('%Y%m%d_%H%M') + "_R100_f30.nc")
        if os.path.exists(predict_output_path):
            print(predict_output_path, 'already exists, saved')
            return predict_output_path

        tmp_path = predict_output_path + '.part'
        ds_all.to_netcdf(tmp_path)
        os.replace(tmp_path, predict_output_path)
        print(predict_output_path, 'saved')
        return predict_output_path


def main(sat_path, scaler_x_path, model_path, scaler_y_path, output_path):
    for p in (sat_path, scaler_x_path, model_path, scaler_y_path):
        if not os.path.exists(p):
            raise FileNotFoundError(p)
    return ModelPred(sat_path, scaler_x_path, model_path, scaler_y_path, output_path).predict()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Predict Himawari-9 data to precip")
    parser.add_argument("--sat_path", required=True, help="model input Netcdf data")
    parser.add_argument("--scaler_x_path", required=True, help="standard normolized for model input data")
    parser.add_argument("--model_path", required=True, help="model save path")
    parser.add_argument("--scaler_y_path", required=True, help="standard normolized inverse for model output data")
    parser.add_argument("--output_path", required=True, help="prediction output path")
    args = parser.parse_args()

    try:
        main(args.sat_path, args.scaler_x_path, args.model_path, args.scaler_y_path, args.output_path)
    except Exception as e:
        print(f"Prediction failed: {type(e).__name__}: {e}")
        sys.exit(1)
