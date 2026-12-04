/* 葵花 9 号降水短临预报 —— 前端 */
"use strict";

const $ = (id) => document.getElementById(id);
const S = {
  meta: null, issues: [], fc: null, verify: null, point: null,
  issue: null, mode: "single", lat0: 24.0, lon0: 116.0, lead: 0, thr: "1",
  playing: null, pointMarker: null,
};
const MODE_HINT = {
  single: "只预测所选 128×128 区域（与原业务一致）。",
  mosaic: "以 64 格步长的重叠滑窗覆盖 0–45°N、100–145°E（49 块），按余弦权重融合，消除拼接边界。所选区域用作统计区域。",
  legacy: "按原 regions.npy 的 16 块直接拼接，块与块之间有明显边界，仅用于与平滑融合对比。所选区域用作统计区域。",
};

// 静态演示模式（GitHub Pages 等）：没有 Python 后端，读取 tools/export_static.py 预先导出的文件
const STATIC = !!window.NOWCAST_STATIC;

// ---------------------------------------------------------------- utils
function qs(extra = {}) {
  const p = new URLSearchParams({ issue: S.issue, mode: S.mode, lat0: S.lat0, lon0: S.lon0, ...extra });
  return p.toString();
}
const f1 = (v) => (+v).toFixed(1);
function fcKey() {  // 与 tools/export_static.py 的 fc_key 一致
  return S.mode === "single" ? `${S.issue}_single_${f1(S.lat0)}_${f1(S.lon0)}` : `${S.issue}_${S.mode}`;
}
function url(endpoint, extra = {}) {
  if (!STATIC) {
    if (endpoint === "meta" || endpoint === "issues") return `api/${endpoint}`;
    if (endpoint === "layer/tbb.png") return "api/layer/tbb.png?" + new URLSearchParams({ issue: S.issue, k: 5, band: 13 });
    return `api/${endpoint}?` + qs(extra);
  }
  switch (endpoint) {
    case "meta": case "issues": return `data/${endpoint}.json?t=${Date.now()}`;  // 网站定时更新，不用缓存
    case "forecast": return `data/forecast/${fcKey()}.json`;
    case "verify": return `data/verify/${S.issue}_${S.mode}_${f1(S.lat0)}_${f1(S.lon0)}.json`;
    case "layer/pred.png": return `data/pred/${fcKey()}_${extra.lead}.png`;
    case "layer/obs.png": return `data/obs/${S.issue}_${extra.lead}${extra.missing ? "_m" : ""}.png`;
    case "layer/tbb.png": return `data/tbb/${S.issue}.png`;
    default: return null;
  }
}
async function api(path, opts = {}) {
  if (!path) throw new Error("静态演示不支持此功能");
  const r = await fetch(path, opts);
  if (!r.ok) {
    if (STATIC) throw new Error("静态演示中没有这个组合（只预先计算了预设区域）");
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  return r.json();
}
function busy(text) {
  $("busy").classList.toggle("hidden", !text);
  if (text) $("busyText").textContent = text;
}
function notify(msg, isError = false) {
  const el = $("status");
  el.textContent = msg;
  el.style.color = isError ? "#ffb4a8" : "";
}
function utc(s) { return new Date(s.replace(" ", "T") + ":00Z"); }
function hhmm(d) { return d.toISOString().slice(11, 16); }
function bjt(s) { const d = utc(s); d.setUTCHours(d.getUTCHours() + 8); return hhmm(d); }
function fmt(v, n = 2) { return v === null || v === undefined ? "–" : Number(v).toFixed(n); }
function snap(lat0, lon0) {
  const d = S.meta.domain, n = Math.round((d.lat_max - d.lat_min) / d.res) + 1, t = d.tile;
  const i0 = Math.max(0, Math.min(n - t, Math.round((lat0 - d.lat_min) / d.res)));
  const j0 = Math.max(0, Math.min(n - t, Math.round((lon0 - d.lon_min) / d.res)));
  return [+(d.lat_min + i0 * d.res).toFixed(1), +(d.lon_min + j0 * d.res).toFixed(1)];
}
function windowBounds(lat0, lon0) {
  const h = S.meta.domain.res / 2, span = (S.meta.domain.tile - 1) * S.meta.domain.res;
  return [[lat0 - h, lon0 - h], [lat0 + span + h, lon0 + span + h]];
}
function boxBounds(b) {
  const h = S.meta.domain.res / 2;
  return [[b.lat_min - h, b.lon_min - h], [b.lat_max + h, b.lon_max + h]];
}

// ---------------------------------------------------------------- maps
const maps = {};
const layers = { pred: null, obs: null, obsMissing: null, tbb: [], tiles: [], win: [], osm: [] };

function makeMap(id) {
  const m = L.map(id, { zoomSnap: 0.25, minZoom: 3, maxZoom: 10, attributionControl: true, worldCopyJump: false });
  m.attributionControl.setPrefix("");
  m.createPane("basemap"); m.getPane("basemap").style.zIndex = 450; m.getPane("basemap").style.pointerEvents = "none";
  m.createPane("tbb"); m.getPane("tbb").style.zIndex = 350;
  m.createPane("precip"); m.getPane("precip").style.zIndex = 400;
  return m;
}
function syncMaps(a, b) {
  let lock = false;
  const f = (src, dst) => () => {
    if (lock) return;
    lock = true; dst.setView(src.getCenter(), src.getZoom(), { animate: false }); lock = false;
  };
  a.on("move", f(a, b)); b.on("move", f(b, a));
}
async function initMaps() {
  maps.pred = makeMap("mapPred");
  maps.obs = makeMap("mapObs");
  const d = S.meta.domain;
  const dom = [[d.lat_min - 0.05, d.lon_min - 0.05], [d.lat_max + 0.05, d.lon_max + 0.05]];
  for (const m of [maps.pred, maps.obs]) {
    m.fitBounds(dom);
    L.rectangle(dom, { color: "#52606d", weight: 1, fill: false, dashArray: "4 4", interactive: false }).addTo(m);
    L.control.scale({ imperial: false }).addTo(m);
  }
  syncMaps(maps.pred, maps.obs);
  try {
    const gj = await (await fetch("basemap.geojson")).json();
    const style = (f) => ({
      coast: { color: "#33475b", weight: 1.1 },
      border: { color: "#52606d", weight: 1, dashArray: "5 3" },
      province: { color: "#8796a8", weight: 0.6 },
    }[f.properties.kind] || { color: "#555", weight: 1 });
    for (const m of [maps.pred, maps.obs]) {
      L.geoJSON(gj, { style, pane: "basemap", interactive: false,
        attribution: "边界：Natural Earth（非标准地图）" }).addTo(m);
    }
  } catch (e) { console.warn("basemap", e); }
  for (const m of [maps.pred, maps.obs]) m.on("click", onMapClick);
}
function setOsm(on) {
  layers.osm.forEach((l) => l.remove()); layers.osm = [];
  if (!on) return;
  for (const m of [maps.pred, maps.obs]) {
    layers.osm.push(L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      { maxZoom: 10, attribution: "© OpenStreetMap", opacity: 0.6 }).addTo(m));
  }
}
function drawWindow() {
  layers.win.forEach((l) => l.remove()); layers.win = [];
  const b = windowBounds(S.lat0, S.lon0);
  for (const m of [maps.pred, maps.obs]) {
    layers.win.push(L.rectangle(b, { color: "#d6336c", weight: 2, fill: false, interactive: false }).addTo(m));
  }
}
function drawTiles() {
  layers.tiles.forEach((l) => l.remove()); layers.tiles = [];
  if (!$("showTiles").checked || !S.fc || S.mode === "single") return;
  for (const m of [maps.pred, maps.obs]) {
    for (const t of S.fc.tiles) {
      layers.tiles.push(L.rectangle(boxBounds(t), { color: S.mode === "legacy" ? "#c2410c" : "#7c3aed",
        weight: 0.8, fill: false, dashArray: S.mode === "legacy" ? null : "2 4", interactive: false }).addTo(m));
    }
  }
}
function setOverlay(key, map, url, bounds, pane, opacity = 1) {
  if (layers[key] && layers[key]._bkey === JSON.stringify(bounds)) {
    layers[key].setUrl(url);
    return layers[key];
  }
  if (layers[key]) layers[key].remove();
  const l = L.imageOverlay(url, bounds, { pane, opacity, interactive: false }).addTo(map);
  l._bkey = JSON.stringify(bounds);
  layers[key] = l;
  return l;
}
function updateTbb() {
  layers.tbb.forEach((l) => l.remove()); layers.tbb = [];
  if (!$("showTbb").checked || !S.issue) return;
  const src = url("layer/tbb.png");
  for (const m of [maps.pred, maps.obs]) {
    layers.tbb.push(L.imageOverlay(src, S.meta.image_bounds_domain, { pane: "tbb", opacity: 0.85 }).addTo(m));
  }
}
function updateLayers() {
  if (!S.fc) return;
  const k = S.lead, t = S.fc.times[k];
  setOverlay("pred", maps.pred, url("layer/pred.png", { lead: k }), S.fc.image_bounds, "precip");
  const obsOk = S.verify && S.verify.obs_available[S.verify.series.n_input + k];
  // 静态演示中观测图层为全区域（与模式无关），在线服务中与预测范围相同
  const obsBounds = STATIC ? S.meta.image_bounds_domain : S.fc.image_bounds;
  if (obsOk) {
    setOverlay("obs", maps.obs, url("layer/obs.png", { lead: k }), obsBounds, "precip");
    setOverlay("obsMissing", maps.obs, url("layer/obs.png", { lead: k, missing: true }), obsBounds, "precip");
  } else {
    ["obs", "obsMissing"].forEach((key) => { if (layers[key]) { layers[key].remove(); layers[key] = null; } });
  }
  const label = `T+${(k + 1) * S.meta.step_min} min · ${t.slice(5)} UTC（北京时 ${bjt(t)}）`;
  $("leadLabel").textContent = label;
  $("predTime").textContent = label;
  $("obsTime").textContent = obsOk ? `${t.slice(5)} UTC · ${S.verify.obs_name}` :
    (S.verify ? "该时次暂无观测" : "");
}
function preload() {
  for (let k = 0; k < S.meta.n_lead; k++) {
    new Image().src = url("layer/pred.png", { lead: k });
    if (S.verify && S.verify.obs_available[S.verify.series.n_input + k]) {
      new Image().src = url("layer/obs.png", { lead: k });
    }
  }
}

// ---------------------------------------------------------------- interaction
function setRegion(lat0, lon0) {
  [S.lat0, S.lon0] = snap(lat0, lon0);
  $("lat0").value = S.lat0; $("lon0").value = S.lon0;
  drawWindow();
}
function onMapClick(e) {
  const mode = document.querySelector("input[name=click]:checked").value;
  if (mode === "point") { loadPoint(e.latlng.lat, e.latlng.lng); return; }
  const span = (S.meta.domain.tile - 1) * S.meta.domain.res;
  if (STATIC) {
    // 静态演示只有预设区域：选中心离点击处最近的一个
    const d2 = (p) => (p.lat_min + span / 2 - e.latlng.lat) ** 2 + (p.lon_min + span / 2 - e.latlng.lng) ** 2;
    const k = S.meta.presets.reduce((best, p, i) => (d2(p) < d2(S.meta.presets[best]) ? i : best), 0);
    setRegion(S.meta.presets[k].lat_min, S.meta.presets[k].lon_min);
    $("preset").value = k;
  } else {
    setRegion(e.latlng.lat - span / 2, e.latlng.lng - span / 2);
    $("preset").value = "";
  }
  if (S.mode === "single") runForecast(); else loadVerify();
}
async function runForecast() {
  if (!S.issue) return;
  stopPlay();
  busy(STATIC ? "加载…" : S.mode === "single" ? "正在预测所选区域…" : "正在预测全区域并拼接…");
  try {
    S.fc = await api(url("forecast"));
    S.verify = null;
    const a = S.fc.attrs;
    notify(`${S.fc.file}${STATIC ? "（静态演示，预先计算）" : S.fc.new ? `（新生成，用时 ${S.fc.elapsed_s}s）` : "（已有结果）"} · ${a.model || ""}`);
    if (!STATIC) {
      $("downloadLink").href = url("download");
      $("downloadLink").classList.remove("disabled");
    }
    drawTiles(); updateTbb(); updateLayers();
    if (S.mode === "single") maps.pred.fitBounds(S.fc.image_bounds, { padding: [30, 30] });
    else maps.pred.fitBounds(S.meta.image_bounds_domain);
    writeHash();
    await loadVerify();
  } catch (e) {
    notify("预测失败：" + e.message, true);
  } finally { busy(null); }
}
async function loadVerify() {
  if (!S.fc) return;
  busy(STATIC ? "加载…" : "读取 / 下载观测并检验…");
  try {
    S.verify = await api(url("verify"));
    const v = S.verify, nAvail = v.obs_available.filter(Boolean).length;
    $("obsHint").textContent = `观测：${v.obs_name}，可用 ${nAvail}/${v.obs_available.length} 个时次`
      + (v.obs_error ? `（${v.obs_error}）` : "");
    $("statBox").textContent = `${v.bbox[0]}–${v.bbox[1]}°N, ${v.bbox[2]}–${v.bbox[3]}°E，${v.n_points} 个格点`;
  } catch (e) {
    S.verify = null;
    $("obsHint").textContent = "观测读取失败：" + e.message;
  } finally { busy(null); }
  updateLayers(); renderCharts(); renderTable(); preload();
  if (S.point) loadPoint(S.point.lat, S.point.lon);
}
async function loadPoint(lat, lon) {
  try {
    S.point = await api(url("point", { lat, lon }));
    if (S.pointMarker) S.pointMarker.forEach((mk) => mk.remove());
    S.pointMarker = [maps.pred, maps.obs].map((m) =>
      L.circleMarker([S.point.lat, S.point.lon], { radius: 6, color: "#111", weight: 2, fillColor: "#fde047",
        fillOpacity: 1 }).addTo(m));
    renderPoint();
  } catch (e) { notify("单点：" + e.message, true); }
}
function stopPlay() {
  if (S.playing) { clearInterval(S.playing); S.playing = null; $("playBtn").textContent = "▶ 播放"; }
}
function togglePlay() {
  if (S.playing) { stopPlay(); return; }
  $("playBtn").textContent = "⏸ 暂停";
  S.playing = setInterval(() => {
    S.lead = (S.lead + 1) % S.meta.n_lead; $("lead").value = S.lead; updateLayers(); renderMarkers();
  }, 1200);
}
function writeHash() {
  location.hash = new URLSearchParams({ issue: S.issue, mode: S.mode, lat0: S.lat0, lon0: S.lon0 }).toString();
}
function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  if (p.get("issue")) S.issue = p.get("issue");
  if (p.get("mode")) S.mode = p.get("mode");
  if (p.get("lat0")) S.lat0 = +p.get("lat0");
  if (p.get("lon0")) S.lon0 = +p.get("lon0");
}

// ---------------------------------------------------------------- charts
const charts = {};
const C = { obs: "#111827", pred: "#1b6ac9", pers: "#9ca3af", csi: "#1b6ac9", pod: "#0b7a3e", far: "#d6336c",
  fss: "#7c3aed" };
function leadLabels() {
  return S.fc.times.map((t, k) => `${t.slice(11)}\n+${(k + 1) * S.meta.step_min}'`);
}
function baseOpt(title) {
  return { title: { text: title, left: 8, top: 4, textStyle: { fontSize: 13 } },
    grid: { left: 52, right: 52, top: 52, bottom: 46 }, tooltip: { trigger: "axis" },
    legend: { top: 24, textStyle: { fontSize: 11 }, itemHeight: 8 } };
}
function empty(chart, title, msg) {
  chart.setOption({ title: [{ text: title, left: 8, top: 4, textStyle: { fontSize: 13 } },
    { text: msg, left: "center", top: "middle", textStyle: { fontSize: 13, color: "#8796a8", fontWeight: "normal" } }],
  series: [], xAxis: { show: false }, yAxis: { show: false } }, true);
}
function renderMarkers() {
  // 在时间序列图上标出当前时效
  if (!S.verify || !charts.series) return;
  const n = S.verify.series.n_input;
  charts.series.setOption({ series: [{ id: "obs", markLine: { symbol: "none", silent: true, data: [
    { xAxis: n - 1, lineStyle: { color: "#d6336c", type: "solid" },
      label: { formatter: "起报", fontSize: 11, position: "insideStartTop" } },
    { xAxis: n + S.lead, lineStyle: { color: "#f59e0b", type: "dashed" },
      label: { formatter: "当前", fontSize: 11, position: "insideStartTop" } },
  ] } }] });
}
function renderCharts() {
  const v = S.verify;
  if (!v) {
    empty(charts.series, "区域平均降水时间序列", "暂无观测");
    empty(charts.cat, "分级检验评分", "暂无观测");
    empty(charts.cont, "误差与相关系数", "暂无观测");
    return;
  }
  const times = v.series.times.map((t) => t.slice(11));
  charts.series.setOption({ ...baseOpt("区域平均降水时间序列（mm/h）"),
    xAxis: { type: "category", data: times, axisLabel: { fontSize: 11 } },
    yAxis: { type: "value", name: "mm/h", nameTextStyle: { fontSize: 11 } },
    series: [
      { id: "obs", name: "观测", type: "line", data: v.series.obs_mean, color: C.obs, symbolSize: 5,
        areaStyle: { opacity: 0.06 } },
      { name: "模型预测", type: "line", data: v.series.pred_mean, color: C.pred, symbolSize: 6, lineStyle: { width: 2.5 } },
      { name: "持续性基准", type: "line", data: v.series.persistence_mean, color: C.pers,
        lineStyle: { type: "dashed" }, symbol: "none" },
    ] }, true);
  renderMarkers();

  if (!v.scores) {
    empty(charts.cat, "分级检验评分", "预报时段暂无观测（观测尚未发布，或观测源未配置）");
    empty(charts.cont, "误差与相关系数", "预报时段暂无观测");
    return;
  }
  const thr = S.thr, sc = v.scores, ps = v.persistence_scores;
  const cat = (arr, key) => arr ? arr.map((r) => r.available ? r.categorical[thr][key] : null) : [];
  const cont = (arr, key) => arr ? arr.map((r) => r.available ? r[key] : null) : [];
  charts.cat.setOption({ ...baseOpt(`分级检验评分（阈值 ≥ ${thr} mm/h）`),
    xAxis: { type: "category", data: leadLabels(), axisLabel: { fontSize: 11 } },
    yAxis: { type: "value", min: 0, max: 1 },
    series: [
      { name: "CSI(TS)", type: "line", data: cat(sc, "csi"), color: C.csi, lineStyle: { width: 2.5 } },
      { name: "POD", type: "line", data: cat(sc, "pod"), color: C.pod },
      { name: "FAR", type: "line", data: cat(sc, "far"), color: C.far },
      { name: "FSS(0.5°)", type: "line", data: cat(sc, "fss"), color: C.fss },
      { name: "持续性 CSI", type: "line", data: cat(ps, "csi"), color: C.pers, lineStyle: { type: "dashed" } },
    ] }, true);
  charts.cont.setOption({ ...baseOpt("误差与相关系数"),
    xAxis: { type: "category", data: leadLabels(), axisLabel: { fontSize: 11 } },
    yAxis: [{ type: "value", name: "mm/h", nameTextStyle: { fontSize: 11 } },
      { type: "value", name: "相关系数", min: -0.2, max: 1, nameTextStyle: { fontSize: 11 }, splitLine: { show: false } }],
    series: [
      { name: "RMSE", type: "bar", data: cont(sc, "rmse"), color: "#93c5fd", barMaxWidth: 18 },
      { name: "平均偏差", type: "bar", data: cont(sc, "bias"), color: "#fca5a5", barMaxWidth: 18 },
      { name: "相关系数", type: "line", yAxisIndex: 1, data: cont(sc, "corr"), color: C.pred, lineStyle: { width: 2.5 } },
      { name: "持续性 相关", type: "line", yAxisIndex: 1, data: cont(ps, "corr"), color: C.pers,
        lineStyle: { type: "dashed" } },
    ] }, true);
}
function renderPoint() {
  const p = S.point;
  if (!p) {
    empty(charts.point, "单点时间序列", STATIC ? "静态演示不支持单点查询，部署完整版后可点击任意格点查看"
      : "选择“查看单点时间序列”后点击地图");
    return;
  }
  charts.point.setOption({ ...baseOpt(`单点时间序列 ${p.lat.toFixed(1)}°N, ${p.lon.toFixed(1)}°E（${2 * p.radius + 1}×${2 * p.radius + 1} 格平均）`),
    xAxis: { type: "category", data: p.times.map((t) => t.slice(11)), axisLabel: { fontSize: 11 } },
    yAxis: { type: "value", name: "mm/h", nameTextStyle: { fontSize: 11 } },
    series: [
      { name: "观测", type: "line", data: p.obs, color: C.obs,
        markLine: { symbol: "none", silent: true, data: [{ xAxis: p.n_input - 1, lineStyle: { color: "#d6336c" },
          label: { formatter: "起报", fontSize: 11, position: "insideStartTop" } }] } },
      { name: "模型预测", type: "line", data: p.pred, color: C.pred, lineStyle: { width: 2.5 } },
    ] }, true);
}
function renderTable() {
  const tb = $("scoreTable"), v = S.verify;
  if (!v || !v.scores) {
    tb.innerHTML = `<tr><td>${v ? "预报时段暂无观测，无法检验" : "无检验结果"}</td></tr>`;
    return;
  }
  const thr = S.thr, n = v.series.n_input;
  let h = `<tr><th>时效</th><th>有效时间 UTC</th><th>预测均值</th><th>观测均值</th><th>预测最大</th><th>观测最大</th>
    <th>RMSE</th><th>偏差</th><th>相关</th><th>CSI</th><th>POD</th><th>FAR</th><th>FSS</th>
    <th>持续性 CSI</th><th>持续性 FSS</th></tr>`;
  v.scores.forEach((r, k) => {
    const t = v.series.times[n + k];
    if (!r.available) {
      h += `<tr><td>+${(k + 1) * S.meta.step_min} min</td><td>${t}</td><td colspan="13">无观测</td></tr>`;
      return;
    }
    const c = r.categorical[thr];
    const p = v.persistence_scores && v.persistence_scores[k].available ? v.persistence_scores[k].categorical[thr] : null;
    const better = p && c.csi !== null && p.csi !== null && c.csi > p.csi ? "better" : "";
    h += `<tr><td>+${(k + 1) * S.meta.step_min} min</td><td>${t}</td><td>${fmt(r.pred_mean, 3)}</td>
      <td>${fmt(r.obs_mean, 3)}</td><td>${fmt(v.series.pred_max[n + k], 1)}</td><td>${fmt(v.series.obs_max[n + k], 1)}</td>
      <td>${fmt(r.rmse, 3)}</td><td>${fmt(r.bias, 3)}</td><td>${fmt(r.corr)}</td>
      <td class="${better}">${fmt(c.csi)}</td><td>${fmt(c.pod)}</td><td>${fmt(c.far)}</td><td>${fmt(c.fss)}</td>
      <td>${p ? fmt(p.csi) : "–"}</td><td>${p ? fmt(p.fss) : "–"}</td></tr>`;
  });
  tb.innerHTML = h;
}
function renderLegend() {
  const m = S.meta;
  let h = '<span style="margin-right:8px">降水 mm/h</span>';
  m.colors.forEach((c, k) => {
    h += `<div class="item"><div class="sw" style="background:${c}"></div><div class="lb">${m.levels[k]}</div></div>`;
  });
  h += '<span style="margin-left:14px;display:inline-flex;align-items:center;gap:4px">' +
    '<span style="width:28px;height:12px;background:repeating-linear-gradient(45deg,#888 0 2px,transparent 2px 6px)"></span>观测缺测</span>' +
    '<span style="margin-left:14px;display:inline-flex;align-items:center;gap:4px">' +
    '<span style="width:20px;height:0;border-top:2px solid #d6336c"></span>所选区域</span>';
  $("legend").innerHTML = h;
}

// ---------------------------------------------------------------- init
async function init() {
  try {
    S.meta = await api(url("meta"));
    S.issues = await api(url("issues"));
  } catch (e) { notify("无法连接服务：" + e.message, true); return; }
  if (STATIC) setupStatic();
  S.lat0 = S.meta.default.lat0; S.lon0 = S.meta.default.lon0;
  readHash();

  fillIssues();
  if (!S.issues.some((i) => i.issue === S.issue)) S.issue = S.issues.length ? S.issues[0].issue : null;
  $("issue").value = S.issue;
  $("preset").innerHTML = (STATIC ? "" : '<option value="">自定义（点击地图或输入）</option>') +
    S.meta.presets.map((p, k) => `<option value="${k}">${p.name}：${p.lat_min}–${p.lat_max}°N, ${p.lon_min}–${p.lon_max}°E</option>`).join("");
  $("thr").innerHTML = S.meta.thresholds.map((t) => `<option value="${t}">≥ ${t} mm/h</option>`).join("");
  $("thr").value = "1"; S.thr = "1";
  document.querySelector(`input[name=mode][value=${S.mode}]`).checked = true;
  setModeLabels();
  syncModes();
  notify(`模型：${S.meta.model} · 观测：${S.meta.obs_name} · 可用起报 ${S.issues.length} 个`);
  if (!STATIC && !S.meta.model_files_ok) notify("缺少模型文件（modelconfig/），只能查看已有预测", true);

  ["Series", "Cat", "Cont", "Point"].forEach((k) => { charts[k.toLowerCase()] = echarts.init($("chart" + k)); });
  window.addEventListener("resize", () => Object.values(charts).forEach((c) => c.resize()));
  renderLegend(); renderPoint();
  await initMaps();
  setRegion(S.lat0, S.lon0);
  const presetIdx = S.meta.presets.findIndex((p) => p.lat_min === S.lat0 && p.lon_min === S.lon0);
  $("preset").value = presetIdx >= 0 ? presetIdx : "";
  if (STATIC && presetIdx < 0) { setRegion(S.meta.presets[0].lat_min, S.meta.presets[0].lon_min); $("preset").value = 0; }

  $("issue").onchange = () => { S.issue = $("issue").value; S.point = null; renderPoint(); syncModes(); runForecast(); };
  $("follow").onchange = () => { if ($("follow").checked) checkNewIssues(); };
  setInterval(checkNewIssues, STATIC ? 10 * 60 * 1000 : 3 * 60 * 1000);
  initDataPanel();
  document.querySelectorAll("input[name=mode]").forEach((r) => r.onchange = () => {
    S.mode = r.value; setModeLabels();
    runForecast();
  });
  $("preset").onchange = () => {
    if ($("preset").value === "") return;
    const p = S.meta.presets[+$("preset").value];
    setRegion(p.lat_min, p.lon_min);
    if (S.mode === "single") runForecast(); else loadVerify();
  };
  const onInput = () => { setRegion(+$("lat0").value, +$("lon0").value); $("preset").value = ""; };
  $("lat0").onchange = onInput; $("lon0").onchange = onInput;
  $("runBtn").onclick = runForecast;
  $("lead").oninput = () => { S.lead = +$("lead").value; updateLayers(); renderMarkers(); };
  $("playBtn").onclick = togglePlay;
  $("showTbb").onchange = updateTbb;
  $("showTiles").onchange = drawTiles;
  $("osm").onchange = () => setOsm($("osm").checked);
  $("thr").onchange = () => { S.thr = $("thr").value; renderCharts(); renderTable(); };

  if (S.issue) runForecast();
}
// ---------------------------------------------------------------- issues / data panel
function fillIssues() {
  const sel = $("issue");
  sel.innerHTML = "";
  for (const it of S.issues) {
    const o = document.createElement("option");
    o.value = it.issue; o.textContent = `${it.label}（北京时 ${bjt(it.label)}）`;
    sel.appendChild(o);
  }
  $("issueHint").textContent = S.issues.length ? `共 ${S.issues.length} 个起报时刻` :
    (STATIC ? "暂无数据" : "还没有模型输入：用下方“数据获取与预测”下载数据，或运行流水线。");
  if (S.issue) sel.value = S.issue;
}
async function reloadIssues(selectNewest = false) {
  const before = S.issues.length ? S.issues[0].issue : null;
  try { S.issues = await api(url("issues")); } catch (e) { return false; }
  fillIssues();
  const newest = S.issues.length ? S.issues[0].issue : null;
  if (newest && newest !== S.issue && (selectNewest || !S.issue)) {
    S.issue = newest; $("issue").value = newest; syncModes(); await runForecast();
  }
  return newest !== before;
}
async function checkNewIssues() {
  if (!$("follow").checked) { if (STATIC) return; await reloadIssues(false); return; }
  await reloadIssues(true);
}
const toInput = (s) => s ? s.replace(" ", "T") : "";             // "2026-12-04 12:30" -> datetime-local
const fromInput = (v) => v.replace(/[-T:]/g, "").slice(0, 12);    // -> "202612041230"
function shiftStr(s, minutes) {
  const d = utc(s); d.setUTCMinutes(d.getUTCMinutes() + minutes);
  return d.toISOString().slice(0, 16).replace("T", " ");
}
async function initDataPanel() {
  if (STATIC) {
    $("jobForm").style.display = "none";
    const st = S.meta.static || {}, a = st.availability;
    let h = st.updated_utc ? `网站数据更新于 ${st.updated_utc} UTC` : "";
    if (a) {
      h += `；葵花最新 ${a.himawari.latest_issue || "—"}，${a.obs.name.split("（")[0]} 最新 ${a.obs.latest || "—"}（UTC）`;
    }
    if (st.realtime) h += "。网站每小时自动更新最新预测，观测发布后自动补上检验";
    if (st.repo_url) h += `。回算其他时段：在 <a href="${st.repo_url}/actions/workflows/site.yml" target="_blank">GitHub Actions</a> 中运行 “Update site” 并填写起止时间`;
    $("availHint").innerHTML = (h || "静态演示，结果为预先计算") + "。";
    return;
  }
  let a;
  try { a = await api("api/availability"); } catch (e) { $("availHint").textContent = "查询失败：" + e.message; return; }
  S.avail = a;
  const h = a.himawari, o = a.obs;
  $("availHint").innerHTML = `葵花 9 号（NOAA AWS）：${h.first_issue.slice(0, 10)} 至 <b>${h.latest_issue || "—"}</b>` +
    (h.error ? `（${h.error}）` : "") + `<br>${o.name.split("（")[0]}：最新 <b>${o.latest || "—"}</b>` +
    (o.complete_issue ? `，起报 ≤ ${o.complete_issue} 可完整检验` : o.error ? `（${o.error}）` : "") + "（UTC）";
  if (!a.jobs_enabled) { $("jobForm").innerHTML = '<div class="hint">此服务未开启数据获取（ENABLE_JOBS=0）。</div>'; return; }
  for (const id of ["jobStart", "jobEnd"]) {
    $(id).min = toInput(h.first_issue); if (h.latest_issue) $(id).max = toInput(h.latest_issue);
  }
  const set = (s, e) => { $("jobStart").value = toInput(s); $("jobEnd").value = toInput(e); };
  if (h.latest_issue) set(h.latest_issue, h.latest_issue);
  $("jobLatest").onclick = () => h.latest_issue && set(h.latest_issue, h.latest_issue);
  $("jobRecent").onclick = () => h.latest_issue && set(shiftStr(h.latest_issue, -150), h.latest_issue);
  $("jobVerif").onclick = () => o.complete_issue && set(shiftStr(o.complete_issue, -90), o.complete_issue);
  $("jobVerif").disabled = !o.complete_issue;
  $("jobRun").onclick = startJob;
  $("jobCancel").onclick = () => fetch("api/jobs/cancel", { method: "POST" });
  const j = await api("api/jobs/current").catch(() => null);
  if (j && j.status === "running") pollJob();
}
async function startJob() {
  const s = $("jobStart").value, e = $("jobEnd").value || s;
  if (!s) { notify("请选择起报时间", true); return; }
  try {
    await api("api/jobs?" + new URLSearchParams({ start: fromInput(s), end: fromInput(e), lat0: S.lat0, lon0: S.lon0 }),
      { method: "POST" });
  } catch (err) { notify("无法开始：" + err.message, true); return; }
  pollJob();
}
async function pollJob() {
  $("jobBox").classList.remove("hidden"); $("jobRun").disabled = true;
  let j;
  try { j = await api("api/jobs/current"); } catch (e) { setTimeout(pollJob, 3000); return; }
  if (!j) return;
  const pct = j.total ? Math.round(100 * j.done / j.total) : (j.status === "running" ? 2 : 100);
  $("jobBar").style.width = pct + "%";
  $("jobMsg").textContent = `${j.start}${j.end !== j.start ? " – " + j.end.slice(11) : ""}：${j.message}` +
    (j.total ? `（${j.done}/${j.total}）` : "");
  $("jobCancel").style.display = j.status === "running" ? "" : "none";
  if (j.status === "running") { setTimeout(pollJob, 2000); return; }
  $("jobRun").disabled = false;
  if (j.result && j.result.failed && Object.keys(j.result.failed).length) {
    $("jobMsg").textContent += "；" + Object.entries(j.result.failed).map(([k, v]) => `${k.slice(8)}: ${v}`).join("；");
  }
  await reloadIssues(false);
  const last = j.result && j.result.done.length ? j.result.done[j.result.done.length - 1] : null;
  if (last && S.issues.some((i) => i.issue === last)) { S.issue = last; $("issue").value = last; runForecast(); }
}
function syncModes() {
  // 静态网站：每个起报时刻只导出了部分模式（实时结果没有 legacy），不可用的模式置灰
  if (!STATIC) return;
  const it = S.issues.find((i) => i.issue === S.issue);
  const avail = (it && it.modes) || (S.meta.static && S.meta.static.modes) || ["single", "mosaic", "legacy"];
  document.querySelectorAll("input[name=mode]").forEach((r) => {
    r.disabled = !avail.includes(r.value);
    r.parentElement.classList.toggle("disabled", r.disabled);
  });
  if (!avail.includes(S.mode)) {
    S.mode = avail.includes("mosaic") ? "mosaic" : avail[0];
    document.querySelector(`input[name=mode][value=${S.mode}]`).checked = true;
    setModeLabels();
  }
}
function setModeLabels() {
  $("modeHint").textContent = MODE_HINT[S.mode];
  $("regionLabel").textContent = S.mode === "single" ? "预测区域" : "统计区域（检验 / 时间序列）";
}
function setupStatic() {
  // 静态演示：只能选预设区域；不能在线运行预测、单点查询和下载
  const st = S.meta.static || {};
  $("banner").innerHTML = `静态演示：${st.note || "结果为预先计算"}。在线运行预测、任意区域、单点时间序列和下载需要部署完整版`
    + (st.repo_url ? `（<a href="${st.repo_url}/blob/main/docs/DEPLOY.md" target="_blank">部署说明</a>）` : "") + "。";
  $("banner").classList.remove("hidden");
  $("runBtn").textContent = "显示预测";
  ["lat0", "lon0"].forEach((id) => { $(id).disabled = true; });
  $("regionHint").textContent = "静态演示只能选择预设区域；在地图上点击会选中离点击处最近的预设区域。";
  const pt = document.querySelector("input[name=click][value=point]");
  pt.disabled = true; pt.parentElement.classList.add("disabled");
  $("downloadLink").style.display = "none";
  $("apiLink").style.display = "none";
}
init();
