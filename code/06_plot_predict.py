#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Sun Jul  7 13:58:17 2024

@author: Jianpu

@blog:  https://blog.csdn.net/weixin_44237337?spm=1000.2115.3001.5343

@email: Xpji@hhu.edu.cn

@introduction: keep learning although slowly

"""

import matplotlib
matplotlib.use('Agg')  # 服务器 / cron 下无显示设备
import xarray as xr
import numpy as np
import matplotlib.pyplot as plt
import cartopy.crs as ccrs
import cartopy.feature as cfeature
import cmaps
import pandas as pd
import os
import argparse

parser = argparse.ArgumentParser(description="plot the netcdf of prediction.")
parser.add_argument("--input_file", type=str, required=True, help="Path to the input NetCDF file")
parser.add_argument("--fig_dir", type=str,
                    default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'figure'),
                    help="Directory for output figures (default: <repo>/figure)")

args = parser.parse_args()
input_file = args.input_file

path  = input_file

figpath = args.fig_dir

output_folder = os.path.basename(path).split('_')[2][:8]

out_path =  os.path.join(figpath,output_folder)

# 确保输出文件夹存在，如果不存在则创建
os.makedirs(out_path, exist_ok=True)

ds    = xr.open_dataset(path)
lon   = ds.longitude
lat   = ds.latitude
cmap  = cmaps.WhiteBlueGreenYellowRed
time  = np.array( ds.time)

formatted_times = [str(np.datetime_as_string(t, unit='m')).replace(':', '') for t in time]


output_name = os.path.basename(path).replace('NC_Pred_', 'Precip_prediction_').replace('.nc', '.png')


# 创建一个包含6个子图的图形
fig, axs = plt.subplots(2, 3, figsize=(18, 12), dpi=200, subplot_kw={'projection': ccrs.PlateCarree()})
cax   = fig.add_axes([0.26,0.05,0.5,0.02])
# 将 axs 展开为一维数组，方便后续操作
axs = axs.ravel()

# 所有子图使用相同的色标，保证共用的 colorbar 正确
levels = [0, 0.1, 0.5, 1, 2, 4, 6, 8, 10, 15, 20, 30, 50]

# 循环绘制每个子图
for i in range(min(6, ds.sizes['time'])):
    ax = axs[i]
    f  = ds.precip.isel(time=i).plot.contourf(ax=ax, cmap=cmap,
                            levels=levels, extend='max',
                            add_colorbar=False,
                            # cbar_kwargs={'orientation': 'vertical', 
                            #               'shrink':0.6, 
                            #        'aspect':40,
                            #       'label': 'Precipitation (mm/hour)'}
                            )

    ax.set_title(formatted_times[i] + ' UTC')  # 放在 contourf 之后，否则会被 xarray 自动标题覆盖

    # 添加地图特征（陆地放在最底层，避免遮住降水）
    ax.add_feature(cfeature.LAND, facecolor='lightgray', zorder=0)
    ax.add_feature(cfeature.COASTLINE)
    ax.add_feature(cfeature.BORDERS, linestyle=':')

    # 设置地图范围
    ax.set_extent([lon.min(), lon.max(), lat.min(), lat.max()], crs=ccrs.PlateCarree())

    # 添加网格线
    gl = ax.gridlines(draw_labels=True)
    gl.top_labels = False
    gl.right_labels = False

    # 设置坐标轴标签
    ax.set_xlabel('Longitude')
    ax.set_ylabel('Latitude')

# 调整子图布局
# plt.tight_layout()

f = plt.colorbar(f,cax=cax,orientation='horizontal',pad=0.1, label='Precipitation (mm/h)')



fig.savefig(os.path.join(out_path, output_name),dpi=300)
plt.close(fig)
print('figure saved:', os.path.join(out_path, output_name))
