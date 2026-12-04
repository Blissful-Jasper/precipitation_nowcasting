#!/bin/bash
# 组装静态网站：web/static（前端）+ 一个或多个数据目录（tools/export_static.py 导出）→ 输出目录。
#   tools/build_site.sh [输出目录，默认 _site]
#   SITE_DATA="site/data work/rt_data" tools/build_site.sh _site    # 合并个例数据与实时数据
# 本地预览：python3 -m http.server -d _site 8080，然后打开 http://localhost:8080
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out="$(realpath -m "${1:-$root/_site}")"
case "$out" in
  /|"$root"|"$HOME"|"$root/web"*|"$root/site"*) echo "拒绝写入 $out，请换一个输出目录" >&2; exit 1 ;;
esac
dirs=()
for d in ${SITE_DATA:-$root/site/data}; do
  if [ -f "$d/meta.json" ]; then dirs+=("$d"); else echo "跳过 $d（没有 meta.json）"; fi
done
[ ${#dirs[@]} -gt 0 ] || { echo "没有可用的数据目录，请先运行 tools/export_static.py" >&2; exit 1; }
rm -rf "$out"
mkdir -p "$out/data"
cp -r "$root/web/static/." "$out/"
for d in "${dirs[@]}"; do
  cp -r "$d/." "$out/data/"
done
# 合并各目录的起报时刻列表；meta 取最后一个目录（实时数据）的，说明文字合并
python3 - "$out/data" "${dirs[@]}" <<'PY'
import json, os, sys
out, dirs = sys.argv[1], sys.argv[2:]
load = lambda p: json.load(open(p, encoding="utf-8"))
issues, notes, meta, modes = {}, [], None, []
for d in dirs:
    meta = load(os.path.join(d, "meta.json"))
    dm = meta.get("static", {}).get("modes") or ["single", "mosaic"]
    modes += [m for m in dm if m not in modes]
    for it in load(os.path.join(d, "issues.json")):
        it.setdefault("modes", dm)                 # 每个起报时刻导出了哪些模式
        issues[it["issue"]] = it
    note = meta.get("static", {}).get("note")
    if note:
        notes.append(note.replace("，结果为预先计算", ""))
meta.setdefault("static", {})["note"] = "；".join(notes) + "，结果为预先计算"
meta["static"]["modes"] = modes
json.dump(meta, open(os.path.join(out, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
json.dump([issues[k] for k in sorted(issues, reverse=True)], open(os.path.join(out, "issues.json"), "w", encoding="utf-8"),
          ensure_ascii=False, separators=(",", ":"))
if os.path.exists(os.path.join(out, "pinned.json")):
    os.remove(os.path.join(out, "pinned.json"))
print(f"起报时刻 {len(issues)} 个（{', '.join(os.path.basename(os.path.dirname(d.rstrip('/'))) + '/' + os.path.basename(d.rstrip('/')) for d in dirs)}）")
PY
printf '// 静态演示（由 tools/build_site.sh 生成）\nwindow.NOWCAST_STATIC = true;\n' > "$out/site-config.js"
touch "$out/.nojekyll"
echo "网站已组装到 $out（$(du -sh "$out" | cut -f1)）"
