# -*- coding: utf-8 -*-
"""
步骤 2：把 [start_time, end_time) 内每 30 分钟一个、共 6 个时次的 NetCDF 合并为模型输入：
    <output_dir>/<YYYYMMDD>/Model_input_<t0>-<t5>_FLDK_R100.nc
变量 tbb(time, lat, lon, band)。

--fill_missing：缺失时次用前一个可用时次补齐（原 02_copy_input.py 的功能）。
成功（或文件已存在）时退出码为 0，否则非 0。
"""
import argparse
import os
import sys
from datetime import datetime, timedelta

import xarray as xr

N_TIMES = 6
BANDS = [8, 9, 10, 11, 13, 14, 16]
INTERVAL = timedelta(minutes=30)


def build_time_list(start_time, end_time):
    times = []
    t = start_time
    while t < end_time:
        times.append(t)
        t += INTERVAL
    return times


def nc_path(input_dir, t):
    return os.path.join(input_dir, t.strftime('%Y%m%d'),
                        'NC_HS_H09_' + t.strftime('%Y%m%d_%H%M') + '_FLDK_R100.nc')


def load_one(path, t):
    """读取单个时次，并把 time 坐标统一设置为期望时刻（补齐的文件 time 可能不对）。"""
    with xr.open_dataset(path) as ds:
        ds = ds[['tbb_{:02d}'.format(b) for b in BANDS]].load()
    if 'time' in ds.dims:
        ds = ds.isel(time=0, drop=True)
    elif 'time' in ds.coords:
        ds = ds.drop_vars('time')
    return ds.expand_dims(time=[t])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("start_time", help="起始时间（格式：'%%Y%%m%%d %%H%%M'）")
    parser.add_argument("end_time", help="结束时间（不含，格式：'%%Y%%m%%d %%H%%M'）")
    parser.add_argument("--input_dir", required=True, help="步骤 1 输出目录（temp_nc）")
    parser.add_argument("--output_dir", required=True, help="模型输入输出目录")
    parser.add_argument("--fill_missing", action="store_true",
                        help="缺失时次用前一个可用时次补齐")
    args = parser.parse_args()

    start_time = datetime.strptime(args.start_time, '%Y%m%d %H%M')
    end_time = datetime.strptime(args.end_time, '%Y%m%d %H%M')
    time_list = build_time_list(start_time, end_time)
    if len(time_list) != N_TIMES:
        print(f"Error: expected {N_TIMES} time steps, got {len(time_list)} "
              f"({args.start_time} -> {args.end_time})")
        return 1

    output_date_dir = os.path.join(args.output_dir, time_list[0].strftime('%Y%m%d'))
    output_nc_path = os.path.join(
        output_date_dir,
        'Model_input_' + time_list[0].strftime('%Y%m%d_%H%M') + '-'
        + time_list[-1].strftime('%Y%m%d_%H%M') + "_FLDK_R100.nc")
    if os.path.exists(output_nc_path):
        print('Data already exists at {}'.format(output_nc_path))
        return 0

    datasets = []
    prev_path = None
    missing = []
    for t in time_list:
        path = nc_path(args.input_dir, t)
        print(path)
        if os.path.exists(path):
            prev_path = path
            datasets.append(load_one(path, t))
        elif args.fill_missing and prev_path is not None:
            print(f'{path} does not exist, using {prev_path}')
            datasets.append(load_one(prev_path, t))
        else:
            missing.append(path)

    if missing:
        print('Error: missing input files:\n  ' + '\n  '.join(missing))
        return 1

    merged = xr.concat(datasets, dim="time")
    tbb_list = ['tbb_{:02d}'.format(b) for b in BANDS]
    sub = merged[tbb_list]
    to_da = getattr(sub, 'to_dataarray', None) or sub.to_array  # xarray >= 2023.12 改名
    ds_band = (to_da().rename({'variable': 'band'})
               .transpose('time', 'latitude', 'longitude', 'band'))

    ds_all = xr.Dataset({'tbb': (['time', 'lat', 'lon', 'band'], ds_band.data)},
                        coords={'lat': ds_band.latitude.data,
                                'lon': ds_band.longitude.data,
                                'time': ds_band.time.data,
                                'band': ds_band.band.data})

    os.makedirs(output_date_dir, exist_ok=True)
    tmp_path = output_nc_path + '.part'
    ds_all.to_netcdf(tmp_path)
    os.replace(tmp_path, output_nc_path)
    print('Saved data to {}'.format(output_nc_path))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"Error processing files in the current interval: {type(e).__name__}: {e}")
        sys.exit(1)
