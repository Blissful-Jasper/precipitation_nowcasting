#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Thu Jul 20 17:31:47 2023

@author: xpji

将一个时次目录下的葵花 HSD 原始数据（*.DAT.bz2）解压、转换为规则经纬度网格的
NetCDF，并把各波段合并为一个文件：
    <temp_nc_path>/<YYYYMMDD>/NC_HS_H09_<YYYYMMDD>_<HHMM>_FLDK_R100.nc

成功时退出码为 0 并打印 'all files haved converted finish'，否则退出码非 0。
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime

import xarray as xr

BANDS = ["B08", "B09", "B10", "B11", "B13", "B14", "B16"]
TARGET_VARS = ['tbb_' + b[1:] for b in BANDS]

# 输出网格：0–45°N, 100–145°E, 0.1°
LAT_END = 45
LON_START = 100
GRID_SCALE = 0.1
GRID_SIZE = 451


def find_executable(bin_path, rel_path, fallback=None):
    """优先使用 bin_path 下的程序，否则在 PATH 中查找 fallback。"""
    candidate = os.path.join(bin_path.strip(), rel_path)
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return candidate
    if fallback:
        found = shutil.which(fallback)
        if found:
            return found
    raise FileNotFoundError(
        f"Executable not found: {candidate}" + (f" (and '{fallback}' not in PATH)" if fallback else ""))


class DataConverter:
    def __init__(self, root_path, temp_path, temp_nc_path, bin_path):
        """
        Parameters:
            root_path (str): 某一时次原始数据目录。
            temp_path (str): 中间文件临时目录（每次运行会被清空）。
            temp_nc_path (str): 最终 NetCDF 存放目录。
            bin_path (str): 包含 hisd2/hisd2netcdf（以及可选 bzip2）的目录。
        """
        self.root_path = root_path
        self.temp_path = temp_path
        self.temp_nc_path = temp_nc_path
        self.bzip2 = find_executable(bin_path, 'bzip2', fallback='bzip2')
        self.hisd2netcdf = find_executable(bin_path, 'hisd2/hisd2netcdf')
        self.errors = []

    def clear_temp_dir(self):
        """清空临时目录。"""
        shutil.rmtree(self.temp_path, ignore_errors=True)
        os.makedirs(self.temp_path, exist_ok=True)

    def decompress_file(self, source_path, unzip_file_path):
        try:
            with open(unzip_file_path, 'wb') as output_file:
                subprocess.run([self.bzip2, '-d', '-k', '-c', source_path],
                               check=True, shell=False, stdout=output_file)
            return True
        except subprocess.CalledProcessError as e:
            msg = f"Error decompressing {source_path}: {e}"
            print(msg)
            self.errors.append(msg)
            if os.path.exists(unzip_file_path):
                os.remove(unzip_file_path)
            return False

    def run_conversion_command(self, cmd):
        try:
            subprocess.run(cmd, check=True)
            return True
        except subprocess.CalledProcessError as e:
            msg = f"Error running {' '.join(cmd)}: {e}"
            print(msg)
            self.errors.append(msg)
            return False

    def convert_data(self, lat_end, lon_start, grid_scale, bands):
        """解压并逐个分段文件转换为 NetCDF（写入 temp_path）。"""
        if not os.path.exists(self.root_path):
            raise FileNotFoundError(f"Input folder not found: {self.root_path}")

        for root, _, files in os.walk(self.root_path):
            for data_name in sorted(files):
                # 红外波段为 2km 分辨率（R20）
                if not (data_name.endswith(".bz2") and "R20" in data_name):
                    continue
                band_match = re.search(r"_(B\d{2})_", data_name)
                if not band_match or band_match.group(1) not in bands:
                    continue

                file_path = os.path.join(root, data_name)
                unzip_file_path = os.path.join(self.temp_path, data_name[:-len(".bz2")])
                output_file_name = re.search(r"HS_.*", os.path.basename(unzip_file_path)).group(0)
                output_file_name = output_file_name.replace(".DAT", ".nc")
                output_file_path = os.path.join(self.temp_path, output_file_name)
                if os.path.exists(output_file_path):
                    continue

                if not self.decompress_file(file_path, unzip_file_path):
                    continue

                cmd = [
                    self.hisd2netcdf,
                    "-width", str(GRID_SIZE),
                    "-height", str(GRID_SIZE),
                    "-lat", str(lat_end),
                    "-lon", str(lon_start),
                    "-dlat", str(grid_scale),
                    "-dlon", str(grid_scale),
                    "-i", unzip_file_path,
                    "-o", output_file_path,
                ]
                self.run_conversion_command(cmd)
                # 解压后的 DAT 很大，转换后立即删除
                os.remove(unzip_file_path)

    def combine_nc_files(self, bands):
        """
        将同一时次各波段、各分段的 NetCDF 合并为一个文件，并复制到 temp_nc_path/<date>/。
        返回生成的文件路径列表。
        """
        filtered_files = sorted(
            os.path.join(self.temp_path, f) for f in os.listdir(self.temp_path)
            if f.endswith('.nc') and not f.startswith('NC'))
        if not filtered_files:
            raise RuntimeError(f"No converted segment files found in {self.temp_path}")

        # 文件名形如 HS_H09_20230621_0600_B08_FLDK_R20_S0110.nc，前缀 = HS_H09_20230621_0600
        prefix_dict = {}
        for file_path in filtered_files:
            prefix = "_".join(os.path.basename(file_path).split('_')[:4])
            prefix_dict.setdefault(prefix, []).append(file_path)

        outputs = []
        for prefix, prefix_files in prefix_dict.items():
            date_str, time_str = prefix.split('_')[2:4]
            obs_time = datetime.strptime(f"{date_str}_{time_str}", '%Y%m%d_%H%M')

            concatenated_data = {}
            for band in bands:
                band_files = sorted(f for f in prefix_files if f"_{band}_" in os.path.basename(f))
                region_data = None
                for file_nc in band_files:
                    with xr.open_dataset(file_nc) as data:
                        tbb = data['tbb'].sortby('latitude').load()
                    region_data = tbb if region_data is None else region_data.combine_first(tbb)
                if region_data is not None:
                    concatenated_data['tbb_' + band[1:]] = region_data

            missing = [v for v in TARGET_VARS if v not in concatenated_data]
            if missing:
                raise RuntimeError(f"{prefix}: missing bands {missing}")

            file_name = f"NC_{prefix}_FLDK_R100.nc"
            output_nc_path = os.path.join(self.temp_path, file_name)
            xr.Dataset(concatenated_data, coords={'time': obs_time}).to_netcdf(output_nc_path)

            output_date_dir = os.path.join(self.temp_nc_path, date_str)
            os.makedirs(output_date_dir, exist_ok=True)
            target_path = os.path.join(output_date_dir, file_name)
            # 写到临时名再改名，避免其他步骤读到写了一半的文件
            tmp_target = target_path + ".part"
            shutil.copyfile(output_nc_path, tmp_target)
            os.replace(tmp_target, target_path)
            print(f"Saved {target_path}")
            outputs.append(target_path)
        return outputs


def main(root_path, temp_path, temp_nc_path, bin_path):
    converter = DataConverter(root_path, temp_path, temp_nc_path, bin_path)
    converter.clear_temp_dir()
    converter.convert_data(lat_end=LAT_END, lon_start=LON_START, grid_scale=GRID_SCALE, bands=BANDS)
    converter.combine_nc_files(bands=BANDS)
    if converter.errors:
        # 与原逻辑一致：有分段失败即视为本次转换失败，由 shell 重试或用前一时次补齐
        raise RuntimeError(f"{len(converter.errors)} segment(s) failed, output may be incomplete")
    print('all files haved converted finish')


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root_path", required=True, help="Path to the root directory of input data")
    parser.add_argument("--temp_path", required=True, help="Path to the temporary directory for intermediate files")
    parser.add_argument("--temp_nc_path", required=True, help="Path to the directory for storing final NetCDF files")
    parser.add_argument("--bin_path", required=True, help="Path to the directory containing hisd2/hisd2netcdf")
    args = parser.parse_args()

    try:
        main(args.root_path, args.temp_path, args.temp_nc_path, args.bin_path)
    except Exception as e:  # 让调用的 shell 通过退出码判断失败
        print(f"Convert failed: {type(e).__name__}: {e}")
        sys.exit(1)
