#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
@author: Jianpu

调试工具：把单个葵花 HSD 分段文件（.DAT.bz2 或 .DAT）转换为 0–45°N、100–145°E、
0.1° 网格的 NetCDF。

用法：
    python read_h9_single_file.py <input.DAT.bz2> <output.nc> [--hisd2netcdf PATH]
"""
import argparse
import os
import subprocess
import sys
import tempfile

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HISD2NETCDF = os.path.join(REPO_DIR, "bin", "hisd2", "hisd2netcdf")


def decompress_file(source_path: str, unzip_file_path: str) -> None:
    with open(unzip_file_path, 'wb') as out:
        subprocess.run(["bzip2", "-d", "-k", "-c", source_path], check=True, stdout=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", help="HSD file (.DAT.bz2 or .DAT)")
    parser.add_argument("output", help="output NetCDF file")
    parser.add_argument("--hisd2netcdf", default=DEFAULT_HISD2NETCDF, help="path to hisd2netcdf")
    args = parser.parse_args()

    lat_end, lon_start, grid_scale, size = 45, 100, 0.1, 451

    with tempfile.TemporaryDirectory() as tmp:
        dat_path = args.input
        if args.input.endswith(".bz2"):
            dat_path = os.path.join(tmp, os.path.basename(args.input)[:-4])
            decompress_file(args.input, dat_path)

        cmd = [
            args.hisd2netcdf,
            "-width", str(size), "-height", str(size),
            "-lat", str(lat_end), "-lon", str(lon_start),
            "-dlat", str(grid_scale), "-dlon", str(grid_scale),
            "-i", dat_path, "-o", args.output,
        ]
        result = subprocess.run(cmd)
    if result.returncode != 0:
        print(f"Error running command: {' '.join(cmd)}")
        return 1
    print(f"Saved {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
