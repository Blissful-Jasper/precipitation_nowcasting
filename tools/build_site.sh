#!/bin/bash
# 组装静态演示网站：web/static（前端）+ site/data（tools/export_static.py 导出的数据）→ 输出目录。
#   tools/build_site.sh [输出目录，默认 _site]
# 本地预览：python3 -m http.server -d _site 8080，然后打开 http://localhost:8080
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out="$(realpath -m "${1:-$root/_site}")"
data="${SITE_DATA:-$root/site/data}"
case "$out" in
  /|"$root"|"$HOME"|"$root/web"*|"$root/site"*) echo "拒绝写入 $out，请换一个输出目录" >&2; exit 1 ;;
esac
[ -f "$data/meta.json" ] || { echo "缺少 $data/meta.json，请先运行 tools/export_static.py" >&2; exit 1; }
rm -rf "$out"
mkdir -p "$out"
cp -r "$root/web/static/." "$out/"
cp -r "$data" "$out/data"
printf '// 静态演示（由 tools/build_site.sh 生成）\nwindow.NOWCAST_STATIC = true;\n' > "$out/site-config.js"
touch "$out/.nojekyll"
echo "网站已组装到 $out（$(du -sh "$out" | cut -f1)）"
