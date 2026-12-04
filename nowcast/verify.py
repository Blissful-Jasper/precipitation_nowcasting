"""预报检验：连续量误差、分级（二分类）评分、邻域评分 FSS。"""
import warnings

import numpy as np
from scipy.ndimage import uniform_filter

DEFAULT_THRESHOLDS = [0.1, 1.0, 2.0, 5.0, 10.0]   # mm/h
FSS_WINDOW = 5                                    # 邻域边长（格点数），0.5°


def _safe_div(a, b):
    return float(a) / float(b) if b else None


def _round(x, n=4):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


def continuous_scores(p, o):
    """p, o: 一维有效数据。"""
    if p.size == 0:
        return dict(rmse=None, mae=None, bias=None, corr=None, pred_mean=None, obs_mean=None)
    d = p - o
    corr = None
    if p.std() > 0 and o.std() > 0:
        corr = float(np.corrcoef(p, o)[0, 1])
    return dict(rmse=_round(np.sqrt(np.mean(d ** 2))), mae=_round(np.mean(np.abs(d))),
                bias=_round(np.mean(d)), corr=_round(corr),
                pred_mean=_round(p.mean()), obs_mean=_round(o.mean()))


def categorical_scores(p, o, thr):
    """命中 / 漏报 / 空报 -> CSI(TS)、POD、FAR、频率偏差。"""
    pe, oe = p >= thr, o >= thr
    hits = int(np.sum(pe & oe))
    misses = int(np.sum(~pe & oe))
    fa = int(np.sum(pe & ~oe))
    return dict(hits=hits, misses=misses, false_alarms=fa,
                csi=_round(_safe_div(hits, hits + misses + fa)),
                pod=_round(_safe_div(hits, hits + misses)),
                far=_round(_safe_div(fa, hits + fa)),
                fbias=_round(_safe_div(hits + fa, hits + misses)))


def fss(p2d, o2d, thr, window=FSS_WINDOW):
    """Fractions Skill Score（Roberts & Lean 2008），对 NaN 观测做掩膜。"""
    valid = np.isfinite(o2d) & np.isfinite(p2d)
    if not valid.any():
        return None
    v = valid.astype(np.float64)
    vf = uniform_filter(v, window, mode="constant")
    with np.errstate(invalid="ignore", divide="ignore"):
        fp = uniform_filter(((p2d >= thr) & valid).astype(np.float64), window, mode="constant") / vf
        fo = uniform_filter(((o2d >= thr) & valid).astype(np.float64), window, mode="constant") / vf
    m = vf > 0
    mse = np.mean((fp[m] - fo[m]) ** 2)
    ref = np.mean(fp[m] ** 2) + np.mean(fo[m] ** 2)
    return _round(1 - mse / ref) if ref > 0 else None


def verify(pred, obs, thresholds=DEFAULT_THRESHOLDS):
    """
    pred, obs: (T, lat, lon)，obs 缺测为 NaN。
    返回每个时效一条记录：连续量评分 + 各阈值分级评分与 FSS。
    """
    out = []
    for k in range(pred.shape[0]):
        p2, o2 = pred[k], obs[k]
        valid = np.isfinite(p2) & np.isfinite(o2)
        rec = {"lead": k, "valid_fraction": _round(valid.mean())}
        if valid.sum() == 0:
            rec["available"] = False
            out.append(rec)
            continue
        rec["available"] = True
        p, o = p2[valid], o2[valid]
        rec.update(continuous_scores(p, o))
        rec["categorical"] = {}
        for thr in thresholds:
            c = categorical_scores(p, o, thr)
            c["fss"] = fss(p2, o2, thr)
            rec["categorical"][f"{thr:g}"] = c
        out.append(rec)
    return out


def area_mean(field):
    """(T, lat, lon) -> (T,)，全 NaN 的时次为 None。"""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        m = np.nanmean(field.reshape(field.shape[0], -1), axis=1) if field.size else np.array([])
    return [_round(x) for x in m]
