#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Tue Aug 15 22:43:51 2023

@author: xpji

步骤 3：读取 6 个时次（3 小时）的葵花亮温，用 U-Net 预测随后 6 个时次（3 小时，间隔 30 分钟）的降水。

预测模式（--mode，可重复指定多个）：
  single  单个 128×128 区域，左下角由 --lat0/--lon0 指定（默认 24N, 116E，与原业务一致）
  mosaic  全区域 0–45°N, 100–145°E，重叠滑窗 + 余弦权重融合，无拼接边界
  legacy  原 regions.npy 16 块直接拼接（有拼接边界，仅用于对比）

输出：<output_path>/<YYYYMMDD>/NC_Pred_<t0>-<t5>_R100_f30_<tag>.nc
每个输出打印一行 'OUTPUT <path>'，全部成功时退出码 0。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from nowcast.config import DEFAULT_LAT0, DEFAULT_LON0  # noqa: E402
from nowcast.forecast import MODES, run_forecast  # noqa: E402
from nowcast.model import Predictor  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Predict Himawari-9 data to precip")
    parser.add_argument("--sat_path", required=True, help="model input Netcdf data")
    parser.add_argument("--scaler_x_path", required=True, help="standard normolized for model input data")
    parser.add_argument("--model_path", required=True, help="model save path")
    parser.add_argument("--scaler_y_path", required=True, help="standard normolized inverse for model output data")
    parser.add_argument("--output_path", required=True, help="prediction output path")
    parser.add_argument("--mode", action="append", choices=MODES,
                        help="prediction mode, may be repeated (default: single)")
    parser.add_argument("--lat0", type=float, default=DEFAULT_LAT0, help="single mode: south boundary")
    parser.add_argument("--lon0", type=float, default=DEFAULT_LON0, help="single mode: west boundary")
    parser.add_argument("--stride", type=int, default=64, help="mosaic mode: tile stride in grid cells")
    parser.add_argument("--region_path", default=None, help="legacy mode: regions.npy")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    modes = args.mode or ["single"]

    predictor = Predictor(args.model_path, args.scaler_x_path, args.scaler_y_path)
    print(predictor.describe())
    regions = None
    if "legacy" in modes:
        region_path = args.region_path or os.path.join(os.path.dirname(args.model_path), "regions.npy")
        regions = np.load(region_path)

    for mode in modes:
        path, new = run_forecast(predictor, args.sat_path, args.output_path, mode=mode,
                                 lat0=args.lat0, lon0=args.lon0, stride=args.stride,
                                 regions=regions, overwrite=args.overwrite)
        print(f"[{mode}] {path} {'saved' if new else 'already exists'}")
        print(f"OUTPUT {path}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f"Prediction failed: {type(e).__name__}: {e}")
        sys.exit(1)
