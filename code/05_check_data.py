"""检查合并后的 NetCDF 是否包含全部 7 个波段，不合格则删除。合格退出码 0，否则 1。"""
import argparse
import os
import sys

import xarray as xr

TARGET_VARS = ['tbb_08', 'tbb_09', 'tbb_10', 'tbb_11', 'tbb_13', 'tbb_14', 'tbb_16']


def check_data_quality(filename):
    """
    Check the quality of a NetCDF file and remove it if quality criteria are not met.

    Returns:
        bool: True if the file meets quality criteria, False otherwise.
    """
    try:
        with xr.open_dataset(filename) as ds:
            ok = all(var in ds.data_vars for var in TARGET_VARS)
    except Exception as e:
        print(f'cannot open {filename}: {e}')
        ok = False
    if ok:
        print('file is ok')
        return True
    print('bad file, file is removed')
    if os.path.exists(filename):
        os.remove(filename)
    return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check_path", required=True, help="NetCDF file to check")
    args = parser.parse_args()
    sys.exit(0 if check_data_quality(args.check_path) else 1)
