"""
切块与拼接。

三种预测模式：
  single  —— 单个 128×128 区域（位置可选），与原业务一致。
  mosaic  —— 全区域（0–45°N, 100–145°E）用重叠滑窗（默认步长 64 格，7×7=49 块）预测，
             每块乘以中心高、边缘低的余弦平方权重后加权平均，消除拼接边界。
  legacy  —— 原 regions.npy 的 16 块直接拼接（后面的块覆盖前面的块），保留用于对比。
"""
import numpy as np

from .config import GRID_RES, LAT_MIN, LON_MIN, NLAT, NLON, TILE


def clip_index(i, n):
    return int(max(0, min(n - TILE, i)))


def window_from_latlon(lat0, lon0):
    """左下角经纬度 -> 左下角格点索引（取最近格点并保证 128×128 窗口在区域内）。"""
    i0 = clip_index(round((lat0 - LAT_MIN) / GRID_RES), NLAT)
    j0 = clip_index(round((lon0 - LON_MIN) / GRID_RES), NLON)
    return i0, j0


def window_bounds(i0, j0):
    """格点索引 -> (lat_min, lat_max, lon_min, lon_max)，均为格点中心。"""
    return (round(LAT_MIN + i0 * GRID_RES, 2), round(LAT_MIN + (i0 + TILE - 1) * GRID_RES, 2),
            round(LON_MIN + j0 * GRID_RES, 2), round(LON_MIN + (j0 + TILE - 1) * GRID_RES, 2))


def axis_positions(n, stride):
    pos = list(range(0, n - TILE + 1, stride))
    if pos[-1] != n - TILE:
        pos.append(n - TILE)
    return pos


def mosaic_tiles(stride=64):
    return [(i, j) for i in axis_positions(NLAT, stride) for j in axis_positions(NLON, stride)]


def legacy_tiles(regions):
    """regions.npy: (n, 4) = lat_min, lat_max, lon_min, lon_max -> 左下角格点索引。"""
    return [window_from_latlon(r[0], r[2]) for r in np.asarray(regions)]


def blend_weight(tile=TILE, floor=1e-3):
    """二维余弦平方（Hann）权重：块中心为 1，边缘趋近 0；floor 保证区域边缘只有一块覆盖时也能归一化。"""
    w = np.sin(np.pi * (np.arange(tile) + 0.5) / tile) ** 2
    w = np.maximum(w, floor)
    return np.outer(w, w).astype(np.float32)


def assemble(preds, tiles, method="blend"):
    """
    preds: (n, 128, 128, T)；tiles: [(i0, j0)]。
    method='blend'：加权平均；'overwrite'：按顺序直接覆盖（原 16 块拼接方式）。
    返回 (NLAT, NLON, T)，未覆盖处为 NaN。
    """
    n_t = preds.shape[-1]
    if method == "overwrite":
        out = np.full((NLAT, NLON, n_t), np.nan, dtype=np.float32)
        for p, (i0, j0) in zip(preds, tiles):
            out[i0:i0 + TILE, j0:j0 + TILE] = p
        return out
    w = blend_weight()[..., None]
    acc = np.zeros((NLAT, NLON, n_t), dtype=np.float64)
    wsum = np.zeros((NLAT, NLON, 1), dtype=np.float64)
    for p, (i0, j0) in zip(preds, tiles):
        acc[i0:i0 + TILE, j0:j0 + TILE] += p * w
        wsum[i0:i0 + TILE, j0:j0 + TILE] += w
    with np.errstate(invalid="ignore", divide="ignore"):
        out = acc / wsum
    out[np.broadcast_to(wsum == 0, out.shape)] = np.nan
    return out.astype(np.float32)
