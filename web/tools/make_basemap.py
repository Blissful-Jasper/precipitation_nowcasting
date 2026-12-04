"""
生成网页离线底图 web/static/basemap.geojson（海岸线、国界、中国省界），来源 Natural Earth（公有领域）。
用法：python web/tools/make_basemap.py
注意：Natural Earth 边界不是中国标准地图，正式业务展示请替换为带审图号的标准地图数据（同样的 GeoJSON 格式，
      properties.kind 取 coast / border / province）。
"""
import json
import os

import cartopy.io.shapereader as shpreader
from shapely.geometry import box, mapping

BBOX = box(90, -10, 155, 55)
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "basemap.geojson")


def rounded(geom, nd=3):
    def r(c):
        if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
            return [round(c[0], nd), round(c[1], nd)]
        return [r(x) for x in c]
    m = mapping(geom)
    return {"type": m["type"], "coordinates": r(m["coordinates"])}


def features(resolution, category, name, kind, tol, keep=lambda rec: True):
    out = []
    reader = shpreader.Reader(shpreader.natural_earth(resolution=resolution, category=category, name=name))
    for rec in reader.records():
        if not keep(rec):
            continue
        g = rec.geometry.intersection(BBOX)
        if g.is_empty:
            continue
        g = g.simplify(tol, preserve_topology=False)
        if g.is_empty:
            continue
        out.append({"type": "Feature", "properties": {"kind": kind}, "geometry": rounded(g)})
    return out


feats = []
feats += features("50m", "physical", "coastline", "coast", 0.02)
feats += features("50m", "cultural", "admin_0_boundary_lines_land", "border", 0.02)
feats += features("10m", "cultural", "admin_1_states_provinces_lines", "province", 0.03,
                  keep=lambda rec: rec.attributes.get("adm0_name") == "China")
with open(OUT, "w") as f:
    json.dump({"type": "FeatureCollection", "features": feats}, f, separators=(",", ":"))
print(f"{len(feats)} features -> {OUT} ({os.path.getsize(OUT) / 1024:.0f} KB)")
