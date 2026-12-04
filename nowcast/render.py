"""把格点场渲染为透明 PNG，并沿纬度方向重采样到 Web 墨卡托，供 Leaflet ImageOverlay 精确叠加。"""
import io

import numpy as np
from PIL import Image

from .config import GRID_RES

# 降水色标（mm/h），左闭右开；最后一档为 >= 50
PRECIP_LEVELS = [0.1, 0.5, 1, 2, 4, 6, 8, 10, 15, 20, 30, 50]
PRECIP_COLORS = ["#b4f0b4", "#78dc78", "#3cb43c", "#78c8ff", "#3c8cff", "#0050f0",
                 "#ffdc3c", "#ffa000", "#ff5000", "#e10000", "#b40096", "#78005a"]


def _hex(c):
    return [int(c[i:i + 2], 16) for i in (1, 3, 5)]


_PRECIP_RGB = np.array([_hex(c) for c in PRECIP_COLORS], dtype=np.uint8)


def image_bounds(lat, lon):
    """格点中心 -> 图像四边（[[south, west], [north, east]]）。"""
    h = GRID_RES / 2
    return [[float(lat[0]) - h, float(lon[0]) - h], [float(lat[-1]) + h, float(lon[-1]) + h]]


def _merc(lat_deg):
    return np.log(np.tan(np.pi / 4 + np.radians(lat_deg) / 2))


def _to_mercator(rgba, lat, lon, scale):
    """rgba: (nlat, nlon, 4)，纬度升序。返回北在上、按墨卡托等距行采样的图像。"""
    nlat, nlon = rgba.shape[:2]
    (s, w), (n, e) = image_bounds(lat, lon)
    H, W = nlat * scale, nlon * scale
    y = _merc(n) - (np.arange(H) + 0.5) * (_merc(n) - _merc(s)) / H
    lat_rows = np.degrees(2 * np.arctan(np.exp(y)) - np.pi / 2)
    ri = np.clip(((lat_rows - s) / GRID_RES).astype(int), 0, nlat - 1)
    ci = np.clip(((np.arange(W) + 0.5) / scale).astype(int), 0, nlon - 1)
    return rgba[ri][:, ci]


def _png(rgba, palette=False):
    """palette=True：颜色不超过 256 种时存为调色板 PNG（无损，体积约为 RGBA 的几分之一）。"""
    buf = io.BytesIO()
    if palette:
        packed = np.ascontiguousarray(rgba).view(np.uint32)[..., 0]
        colors, inv = np.unique(packed, return_inverse=True)
        if len(colors) <= 256:
            table = colors.view(np.uint8).reshape(-1, 4)
            im = Image.fromarray(inv.reshape(packed.shape).astype(np.uint8), "P")
            im.putpalette(table[:, :3].ravel().tolist())
            im.save(buf, "PNG", optimize=True, transparency=table[:, 3].tobytes())
            return buf.getvalue()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", compress_level=3)
    return buf.getvalue()


def precip_png(field, lat, lon, scale=3, alpha=220):
    """field: (nlat, nlon) mm/h，纬度升序；< 0.1 mm/h 与 NaN 透明。"""
    f = np.asarray(field, dtype=np.float32)
    idx = np.digitize(np.nan_to_num(f, nan=-1), PRECIP_LEVELS) - 1      # -1 表示低于第一档
    rgba = np.zeros(f.shape + (4,), dtype=np.uint8)
    m = idx >= 0
    rgba[m, :3] = _PRECIP_RGB[np.clip(idx[m], 0, len(PRECIP_COLORS) - 1)]
    rgba[m, 3] = alpha
    return _png(_to_mercator(rgba, lat, lon, scale), palette=True)


def missing_png(field, lat, lon, scale=3):
    """观测缺测区域画成半透明灰色斜线，便于区分“无降水”和“无数据”。"""
    nan = ~np.isfinite(np.asarray(field))
    rgba = np.zeros(nan.shape + (4,), dtype=np.uint8)
    yy, xx = np.indices(nan.shape)
    stripe = ((yy + xx) % 6) < 2
    rgba[nan & stripe] = (120, 120, 120, 150)
    return _png(_to_mercator(rgba, lat, lon, scale), palette=True)


def tbb_png(field, lat, lon, scale=2, vmin=190.0, vmax=300.0):
    """红外亮温：越冷越白（云顶），暖地表透明；< 220 K 的强对流云顶叠加冷色。"""
    f = np.asarray(field, dtype=np.float32)
    v = np.clip((vmax - np.nan_to_num(f, nan=vmax)) / (vmax - vmin), 0, 1)
    rgba = np.zeros(f.shape + (4,), dtype=np.uint8)
    g = (80 + 175 * v).astype(np.uint8)
    rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = g
    rgba[..., 3] = (230 * np.clip(v * 1.4, 0, 1)).astype(np.uint8)
    cold = f < 220
    rgba[cold, 0] = np.clip(255 - (220 - f[cold]) * 6, 60, 255).astype(np.uint8)
    rgba[cold, 1] = np.clip(255 - (220 - f[cold]) * 3, 120, 255).astype(np.uint8)
    rgba[cold, 2] = 255
    return _png(_to_mercator(rgba, lat, lon, scale))
