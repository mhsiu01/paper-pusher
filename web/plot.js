"use strict";

/* paper-pusher plot.
   Colour carries exactly one meaning: how a paper relates to the seeds.
   Three series, so three categorical slots. Seeds are marked by size and an
   outline rather than a fourth hue, highlight state uses opacity, and axis
   text stays in ink tokens. */

const GROUP = [
  { key: "ref",  label: "Reference of a seed", varName: "--series-1" },
  { key: "cite", label: "Cites a seed",        varName: "--series-2" },
  { key: "both", label: "Both directions",     varName: "--series-3" },
];

const core = PaperPusherCore;      // the tested arithmetic, from core.js

const base = document.getElementById("base");
const overlay = document.getElementById("overlay");
const bctx = base.getContext("2d");
const octx = overlay.getContext("2d");
const tip = document.getElementById("tip");

let S = null;            // payload from /api/graph
let pt = null;           // per-point derived arrays
let visible = [];        // indices passing the filters
let screenX = null, screenY = null;   // device-independent px per visible point
let hitGrid = new Map();
let highlight = null;    // {kind:"seed", i} or {kind:"cluster", id}
let highlightSet = null; // the point indices it lights up, worked out once
let frontierSet = null;
let frontierPath = [];
let legendDrawn = false;
let drawnCount = 0;      // dots actually painted, which the caption reports
let linksSkipped = 0;
let hoverIdx = -1;
let drag = null;
let plotBox = { l: 58, r: 16, t: 14, b: 42, w: 0, h: 0 };
let seedIdxById = new Map();
let posOf = new Map();   // point index -> position in `visible`

// getComputedStyle forces the browser to recalculate styles. It was being
// called on every mouse move and once per label, so the whole palette is read
// once and re-read only when the theme changes.
const ROOT = document.getElementById("root");
let PAL = {};
let sprites = null;

function readPalette() {
  const cs = getComputedStyle(ROOT);
  const get = (n) => cs.getPropertyValue(n).trim();
  PAL = {
    surface: get("--surface-1"), grid: get("--gridline"), axis: get("--axis"),
    muted: get("--text-muted"), primary: get("--text-primary"),
    secondary: get("--text-secondary"),
    series: GROUP.map((g) => get(g.varName)),
  };
  sprites = null;
  legendDrawn = false;
}

// Each dot is a ring in the surface colour plus a filled circle, and for a
// year-only date a hollow centre. Drawing those arcs per point costs three
// path operations each; drawing them once into small offscreen canvases and
// stamping the result is one operation per point.
const dotRadius = isSeed => (isSeed ? 6.5 : 4) * 0.88;

function buildSprites(dpr) {
  const kinds = [];
  for (let g = 0; g < 3; g++) {
    for (const variant of ["plain", "hollow", "seed"]) {
      const r = dotRadius(variant === "seed");
      const pad = 2 + (variant === "seed" ? 2 : 0);
      const size = Math.ceil((r + pad) * 2) + 2;
      const cv = document.createElement("canvas");
      cv.width = cv.height = Math.ceil(size * dpr);
      const cx = cv.getContext("2d");
      cx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const m = size / 2;
      cx.beginPath(); cx.arc(m, m, r + 2, 0, 6.2832);
      cx.fillStyle = PAL.surface; cx.fill();
      cx.beginPath(); cx.arc(m, m, r, 0, 6.2832);
      cx.fillStyle = PAL.series[g]; cx.fill();
      if (variant === "seed") {
        cx.lineWidth = 2; cx.strokeStyle = PAL.primary; cx.stroke();
      } else if (variant === "hollow") {
        cx.beginPath(); cx.arc(m, m, r - 2, 0, 6.2832);
        cx.fillStyle = PAL.surface; cx.fill();
      }
      kinds.push({ cv, half: size / 2 });
    }
  }
  return kinds;
}
const spriteIndex = (group, isSeed, yearOnly) =>
  group * 3 + (isSeed ? 2 : yearOnly ? 1 : 0);
const fmtCount = (v) =>
  v >= 1000 ? (v / 1000).toFixed(v >= 10000 ? 0 : 1).replace(/\.0$/, "") + "K" : String(Math.round(v));
const esc = (s) => String(s === null || s === undefined ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ---------------------------------------------------------------- status */

function status(msg, isError) {
  const el = document.getElementById("status");
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.textContent = msg;
  el.classList.toggle("error", !!isError);
}

/* ---------------------------------------------------------------- data */

let graphRequest = 0;
async function loadGraph() {
  const request = ++graphRequest;
  const min = Math.max(0, Math.floor(Number(document.getElementById("minCites").value) || 0));
  const res = await fetch("/api/graph?min=" + min);
  const next = await res.json();
  if (request !== graphRequest) return;
  if (next.error) { status(next.error, true); return; }
  S = next;
  for (const link of document.querySelectorAll(".exports a")) {
    const url = new URL(link.href);
    url.searchParams.set("min", S.min_citations);
    link.href = url.href;
  }
  openPaperId = null;
  selectedEdges = null;
  document.getElementById("detail").hidden = true;
  paperRequests.clear();
  derive();
  view = null;   // new data: start from a view that holds all of it
  highlight = null;
  highlightSet = null;
  seedIdxById = new Map((S.seeds || []).map((s) => [s.paper_id, s.seed_index]));
  renderSeeds();
  renderTopics();
  projection = null;
  projectionGraph = null;
  topicLayout = null;
  refreshFit();
  drawBase();
  maybeGroupTopics();
}

function derive() {
  const c = S.cols, n = c.id.length;
  pt = {
    t: new Float64Array(n),
    impactScale: new Float32Array(n),
    impactRate: new Float64Array(n),
    logCites: new Float64Array(n),
    labels: new Array(n),
    group: new Uint8Array(n),
    cites: new Float64Array(n),
  };
  for (let i = 0; i < n; i++) {
    pt.t[i] = Date.parse(c.date[i] + "T00:00:00Z");
    const observed = c.fetched_at?.[i] * 1000 || Date.now();
    const ageYears = Math.max(0, observed - pt.t[i]) / (365.25 * 864e5);
    pt.impactRate[i] = c.cites[i] / (1 + ageYears);
    pt.impactScale[i] = Math.min(3.4, 0.55 + 0.95 * Math.log10(1 + pt.impactRate[i]));
    pt.cites[i] = c.cites[i];
    pt.logCites[i] = Math.log10(Math.max(c.cites[i], 0.3));
    const up = c.up[i] !== 0, down = c.down[i] !== 0;
    pt.group[i] = up && down ? 2 : down ? 1 : 0;
  }
  visible = c.id.map((_, i) => i);
  pt.newest = visible.slice().sort((a, b) => pt.t[b] - pt.t[a] || c.cites[b] - c.cites[a]);
}

const yRaw = (i) => pt.cites[i];
/* ---------------------------------------------------------------- scales */

let xs = { lo: 0, hi: 1 }, ys = { lo: 0, hi: 1 };
let fit = null;     // bounds that hold all the filtered data
let view = null;    // what the user panned or zoomed to; null means "fit"
let seedScreen = null;
let redrawPending = 0;
let sizeDirty = true;

function schedule() {
  if (!redrawPending) redrawPending = requestAnimationFrame(() => {
    redrawPending = 0;
    drawBase();
  });
}

function clampView() {
  if (!view || !fit) return;
  const fx = fit.hi - fit.lo, fy = fit.yhi - fit.ylo;
  let w = Math.min(Math.max(view.x1 - view.x0, spatialMode() ? 0.05 : 15 * 864e5), fx * (spatialMode() ? 1 : 6));
  let h = Math.min(Math.max(view.y1 - view.y0, spatialMode() ? 0.05 : 0.25), fy * (spatialMode() ? 1 : 6));
  const cx = Math.min(Math.max((view.x0 + view.x1) / 2, fit.lo - fx), fit.hi + fx);
  const cy = Math.min(Math.max((view.y0 + view.y1) / 2, fit.ylo - fy), fit.yhi + fy);
  view = { x0: cx - w / 2, x1: cx + w / 2, y0: cy - h / 2, y1: cy + h / 2 };
}

function zoomAt(mx, my, factor) {
  if (!fit) return;
  // keep the point under the cursor where it is, the way a map zooms.
  // Work from the live view, not the drawn scales: the redraw happens a frame
  // later, so two quick notches would otherwise both use the same old numbers.
  const x0 = view ? view.x0 : xs.lo, x1 = view ? view.x1 : xs.hi;
  const y0 = view ? view.y0 : ys.lo, y1 = view ? view.y1 : ys.hi;
  const tx = x0 + (mx - plotBox.l) / plotBox.w * (x1 - x0);
  const ty = y0 + (1 - (my - plotBox.t) / plotBox.h) * (y1 - y0);
  view = {
    x0: tx - (tx - x0) * factor, x1: tx + (x1 - tx) * factor,
    y0: ty - (ty - y0) * factor, y1: ty + (y1 - ty) * factor,
  };
  clampView();
}

function resetView() { view = null; schedule(); }


const topicMode = () => document.getElementById("plotMode").value === "topics";
const embeddingMode = () => document.getElementById("plotMode").value === "tsne";
const spatialMode = () => topicMode() || embeddingMode();
let projection = null, projectionGraph = null, projectionMessage = "";

async function loadProjection() {
  const graph = S;
  if (projectionGraph === graph) return;
  projectionGraph = graph;
  projectionMessage = "Computing text embeddings and t-SNE layout…";
  try {
    const response = await fetch("/api/projection?min=" + graph.min_citations);
    const data = await response.json();
    if (!response.ok) throw Error(data.error || "Could not load projection.");
    if (graph !== S) return;
    const points = graph.cols.id.map(id => data.points[id]);
    let xmin = Infinity, xmax = -Infinity, ymin = Infinity, ymax = -Infinity;
    for (const point of points) {
      if (!point) continue;
      xmin = Math.min(xmin, point[0]); xmax = Math.max(xmax, point[0]);
      ymin = Math.min(ymin, point[1]); ymax = Math.max(ymax, point[1]);
    }
    if (!Number.isFinite(xmin)) throw Error("No papers with usable text.");
    const pad = Math.max(xmax-xmin, ymax-ymin, 1) * 0.05;
    projection = {points, bounds: {lo: xmin-pad, hi: xmax+pad, ylo: ymin-pad, yhi: ymax+pad}};
    if (embeddingMode()) { refreshFit(); schedule(); }
  } catch (error) {
    if (graph !== S) return;
    projectionMessage = error.message;
    projectionGraph = null;
    schedule();
  }
}

let topicLayout = null;
let grouping = false;
let lastAttempt = null;

function buildTopicLayout() {
  const groups = new Map();
  const names = new Map(S.clusters.map(c => [c.id, c.label]));
  for (const i of visible) {
    const id = S.cols.cluster[i];
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(i);
  }
  const entries = [...groups].sort(([a], [b]) => (a < 0) - (b < 0) || a - b);
  const columns = Math.ceil(Math.sqrt(entries.length));
  const rows = Math.ceil(entries.length / columns);
  const x = new Float64Array(visible.length), y = new Float64Array(visible.length);
  const headings = [];
  entries.forEach(([id, papers], cell) => {
    const cx = cell % columns + 0.5, cy = rows - Math.floor(cell / columns) - 0.55;
    const label = names.get(id);
    headings.push({x: cx, y: cy + 0.43, text: id < 0 ? "Unassigned" :
      label && label !== "(nothing distinctive)" ? label.split(", ").slice(0, 2).join(" · ") : S.cols.title[papers[0]]});
    papers.forEach((i, j) => {
      const radius = Math.sqrt((j + 0.5) / papers.length);
      const angle = j * Math.PI * (3 - Math.sqrt(5));
      x[i] = cx + 0.44 * radius * Math.cos(angle);
      y[i] = cy + 0.33 * radius * Math.sin(angle);
    });
  });
  return {x, y, headings, columns, rows};
}

function drawTopicHeadings() {
  bctx.save();
  bctx.beginPath();
  bctx.rect(plotBox.l, plotBox.t, plotBox.w, plotBox.h);
  bctx.clip();
  bctx.textAlign = "center";
  bctx.textBaseline = "middle";
  bctx.font = "600 12px system-ui, sans-serif";
  bctx.fillStyle = PAL.muted;
  const width = plotBox.w / (xs.hi - xs.lo) * 0.88;
  for (const heading of topicLayout.headings) {
    let text = heading.text;
    if (bctx.measureText(text).width > width) {
      while (text.length && bctx.measureText(text + "…").width > width) text = text.slice(0, -1);
      text += "…";
    }
    bctx.fillText(text, sx(heading.x), sy(heading.y));
  }
  bctx.restore();
}

async function groupTopics() {
  if (grouping || !S) return;
  grouping = true;
  lastAttempt = S;
  status("Grouping papers by topic…");
  try {
    const res = await fetch("/api/topics?min=" + S.min_citations);
    const out = await res.json();
    if (!res.ok || out.error) throw new Error(out.error || "Could not group papers.");
    if (out.assigned) await loadGraph();
    status(out.note || "");
  } catch (error) {
    status(error.message, true);
  } finally {
    grouping = false;
  }
}

function maybeGroupTopics() {
  if (S && topicMode() && visible.length && !S.clusters.length && lastAttempt !== S) groupTopics();
}

function refreshFit() {
  if (!visible.length) { fit = null; return; }
  if (embeddingMode()) {
    if (!projection) loadProjection();
    fit = projection?.bounds || null;
    return;
  }
  if (topicMode()) {
    topicLayout ||= buildTopicLayout();
    fit = {lo: 0, hi: topicLayout.columns, ylo: 0, yhi: topicLayout.rows};
    return;
  }
  const f = core.fitScales(visible.map((i) => pt.t[i]), visible.map((i) => yRaw(i)),
                           { full: document.getElementById("fullRange").checked });
  fit = { lo: f.x0, hi: f.x1, ylo: f.y0, yhi: f.y1 };
}

function computeScales() {
  if (view) {
    clampView();
    xs = { lo: view.x0, hi: view.x1 };
    ys = { lo: view.y0, hi: view.y1 };
  } else {
    xs = { lo: fit.lo, hi: fit.hi };
    ys = { lo: fit.ylo, hi: fit.yhi };
  }
}

function rebuildHighlight() {
  if (!S || !highlight) { highlightSet = null; return; }
  const byId = {};
  (S.seeds || []).forEach((s) => { byId[s.paper_id] = s.seed_index; });
  highlightSet = core.highlightSet(
    highlight.kind, highlight.kind === "cluster" ? highlight.id : highlight.i,
    S.cols, byId);
}

function inHighlight(i) {
  return !highlightSet || highlightSet.has(i);
}

/* Papers on the frontier of "newest" against "most cited": nothing else is
   both later and more cited. Computed over whatever is on screen, so it
   follows the filters, the height axis and any selection. */
function computeFrontier() {
  frontierSet = null;
  frontierPath = [];
  if (document.getElementById("labels").value !== "frontier") return;
  frontierSet = new Set();
  let best = -Infinity;
  for (const i of pt.newest) {
    if (!posOf.has(i) || !inHighlight(i) || yRaw(i) <= best) continue;
    best = yRaw(i);
    frontierSet.add(i);
    frontierPath.push(posOf.get(i));
  }
}

/* Smooth connectors from the selected seed out to the papers it cites and the
   papers citing it. Drawn under the dots, as one path per direction so the
   whole fan costs two strokes rather than one per line. */
const LINK_CAP = 300;

function drawLinks() {
  const selected = openPaperId !== null;
  let origin = seedScreen;
  if (selected) {
    if (!selectedEdges || !posOf.has(selectedEdges.index)) return 0;
    const k = posOf.get(selectedEdges.index);
    origin = {x: screenX[k], y: screenY[k]};
  } else if (!highlight || highlight.kind !== "seed" || !origin) return 0;
  const c = S.cols;
  let drawn = 0, skipped = 0;
  for (const dir of [0, 1]) {
    const targets = [];
    for (const [i, k] of posOf) {
      const mask = dir === 0 ? c.up[i] : c.down[i];
      if (selected ? !selectedEdges.groups[dir].has(c.id[i]) : !core.connected(mask, highlight.i)) continue;
      targets.push(i);
    }
    if (!selected && targets.length > LINK_CAP) {
      targets.sort((a, b) => c.cites[b] - c.cites[a]);
      skipped += targets.length - LINK_CAP;
      targets.length = LINK_CAP;
    }
    if (!targets.length) continue;
    bctx.beginPath();
    for (const i of targets) {
      const k = posOf.get(i);
      const x1 = screenX[k], y1 = screenY[k];
      const dx = x1 - origin.x, dy = y1 - origin.y;
      const len = Math.hypot(dx, dy) || 1;
      const bow = Math.min(len * 0.14, 46);
      // control point pushed sideways from the midpoint, so every line bows
      // the same way instead of crossing at random
      bctx.moveTo(origin.x, origin.y);
      bctx.quadraticCurveTo(
        (origin.x + x1) / 2 - dy / len * bow,
        (origin.y + y1) / 2 + dx / len * bow, x1, y1);
      drawn++;
    }
    bctx.setLineDash(selected && dir === 1 ? [4, 3] : []);
    bctx.globalAlpha = selected ? 0.65 : 0.3;
    bctx.strokeStyle = PAL.series[dir];
    bctx.lineWidth = 1;
    bctx.stroke();
  }
  bctx.setLineDash([]);
  bctx.globalAlpha = 1;
  return skipped;
}

const sx = (t) => plotBox.l + ((t - xs.lo) / (xs.hi - xs.lo)) * plotBox.w;
const sy = (v) => plotBox.t + (1 - (v - ys.lo) / (ys.hi - ys.lo)) * plotBox.h;

let lastSize = { w: 0, h: 0, dpr: 0 };

function sizeCanvases() {
  const dpr = window.devicePixelRatio || 1;
  if (!sizeDirty && lastSize.dpr === dpr) {
    return { cssW: lastSize.w, cssH: lastSize.h };
  }
  const wrap = base.parentElement;
  // a hidden or collapsed pane reports zero, and a negative canvas size throws
  const cssW = Math.max(wrap.clientWidth - 20, 120);
  const cssH = Math.max(wrap.clientHeight - 32, 120);
  if (cssW !== lastSize.w || cssH !== lastSize.h || dpr !== lastSize.dpr) {
    for (const cv of [base, overlay]) {
      cv.style.width = cssW + "px";
      cv.style.height = cssH + "px";
      cv.width = Math.round(cssW * dpr);
      cv.height = Math.round(cssH * dpr);
    }
    // setting width wipes the context state, so the scale has to go back on
    bctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    octx.setTransform(dpr, 0, 0, dpr, 0, 0);
    plotBox.w = cssW - plotBox.l - plotBox.r;
    plotBox.h = cssH - plotBox.t - plotBox.b;
    lastSize = { w: cssW, h: cssH, dpr };
    sprites = null;
  }
  sizeDirty = false;
  return { cssW, cssH };
}

/* ---------------------------------------------------------------- drawing */

/* Work out where every visible paper lands, and which of them are on screen.
   No drawing happens here, so the connector lines can be laid under the dots
   and the hover layer has somewhere to look things up. */
function layout() {
  const c = S.cols;
  if (!screenX || screenX.length !== visible.length) {
    screenX = new Float64Array(visible.length);
    screenY = new Float64Array(visible.length);
  }
  hitGrid.clear();
  posOf.clear();
  seedScreen = null;
  drawnCount = 0;
  const x0 = plotBox.l - 2, x1 = plotBox.l + plotBox.w + 2;
  const y0 = plotBox.t - 2, y1 = plotBox.t + plotBox.h + 2;
  const topics = topicMode(), embedded = embeddingMode();
  for (let k = 0; k < visible.length; k++) {
    const i = visible[k];
    const point = embedded && projection.points[i];
    if (embedded && !point) { screenX[k] = screenY[k] = NaN; continue; }
    const x = sx(embedded ? point[0] : topics ? topicLayout.x[i] : pt.t[i]);
    const y = sy(embedded ? point[1] : topics ? topicLayout.y[i] : pt.logCites[i]);
    screenX[k] = x; screenY[k] = y;
    if (highlight && highlight.kind === "seed" && c.seed[i] === 1
        && seedIdxById.get(c.id[i]) === highlight.i) {
      seedScreen = { x, y };          // kept even when it is off-screen
    }
    if (x < x0 || x > x1 || y < y0 || y > y1) continue;
    posOf.set(i, k);
    drawnCount++;
    const cell = (Math.floor(x / 18) << 12) ^ Math.floor(y / 18);
    let arr = hitGrid.get(cell);
    if (!arr) hitGrid.set(cell, (arr = []));
    arr.push(k);
  }
}

/* Paint the plot, back to front: the frontier staircase, the connector lines,
   the dots, then the labels on top. */
function paint(dpr) {
  const c = S.cols;
  bctx.save();
  bctx.beginPath();
  bctx.rect(plotBox.l, plotBox.t, plotBox.w, plotBox.h);
  bctx.clip();
  if (!spatialMode()) {
    computeFrontier();
    drawFrontierPath();
  }
  linksSkipped = drawLinks();

  const scaleDots = document.getElementById("impactSize").checked;
  let alpha = -1;
  for (const [i, k] of posOf) {
    const a = !highlight ? 0.92 : inHighlight(i) ? 1 : 0.1;
    if (a !== alpha) { bctx.globalAlpha = a; alpha = a; }
    const sp = sprites[spriteIndex(pt.group[i], c.seed[i] === 1, c.prec[i] === 2)];
    // land on whole device pixels: off-grid placement makes the browser
    // resample the bitmap, which is both slower and blurrier
    const half = sp.half * (scaleDots ? pt.impactScale[i] : 1);
    bctx.drawImage(sp.cv,
      Math.round((screenX[k] - half) * dpr) / dpr,
      Math.round((screenY[k] - half) * dpr) / dpr,
      half * 2, half * 2);
  }
  bctx.globalAlpha = 1;
  if (selectedEdges && posOf.has(selectedEdges.index)) {
    const i = selectedEdges.index, k = posOf.get(i);
    bctx.beginPath();
    bctx.arc(screenX[k], screenY[k], 3 + dotRadius(c.seed[i]) *
      (scaleDots ? pt.impactScale[i] : 1), 0, 2 * Math.PI);
    bctx.strokeStyle = PAL.primary;
    bctx.lineWidth = 2;
    bctx.stroke();
  }
  bctx.restore();
  if (topicMode()) drawTopicHeadings();
  else if (!embeddingMode()) drawLabels();
}

function drawBase() {
  if (!S) return;
  if (!PAL.surface) readPalette();
  const { cssW, cssH } = sizeCanvases();
  const dpr = window.devicePixelRatio || 1;
  if (!sprites) sprites = buildSprites(dpr);
  bctx.clearRect(0, 0, cssW, cssH);
  octx.clearRect(0, 0, cssW, cssH);
  hoverIdx = -1;
  tip.hidden = true;
  bctx.fillStyle = PAL.surface;
  bctx.fillRect(0, 0, cssW, cssH);
  if (!visible.length) {
    bctx.fillStyle = PAL.muted;
    bctx.font = "14px system-ui, sans-serif";
    bctx.fillText("No papers match these filters.", plotBox.l, plotBox.t + 24);
    document.getElementById("caption").textContent = "";
    return;
  }
  if (embeddingMode() && !projection) {
    posOf.clear(); hitGrid.clear(); screenX = screenY = null;
    document.getElementById("caption").textContent = projectionMessage;
    return;
  }
  if (embeddingMode() && !view) {
    const b = projection.bounds, w = b.hi-b.lo, h = b.yhi-b.ylo;
    const ratio = plotBox.w / Math.max(1, plotBox.h);
    const dx = Math.max(0, h*ratio-w)/2, dy = Math.max(0, w/ratio-h)/2;
    fit = {lo:b.lo-dx, hi:b.hi+dx, ylo:b.ylo-dy, yhi:b.yhi+dy};
  }
  computeScales();
  if (!spatialMode()) drawAxes();
  layout();
  paint(dpr);
  if (!legendDrawn) { renderLegend(); legendDrawn = true; }
  renderCaption();
}

function drawAxes() {
  const grid = PAL.grid, axis = PAL.axis, muted = PAL.muted;
  bctx.lineWidth = 1;
  bctx.font = "12px system-ui, sans-serif";
  bctx.fillStyle = muted;

  // vertical: decades, labelled compactly
  bctx.textAlign = "right";
  bctx.textBaseline = "middle";
  for (let e = Math.floor(ys.lo); e <= Math.ceil(ys.hi); e++) {
    for (const m of [1, 2, 5]) {
      const v = Math.log10(m * Math.pow(10, e));
      if (v < ys.lo || v > ys.hi) continue;
      const y = Math.round(sy(v)) + 0.5;
      bctx.strokeStyle = m === 1 ? axis : grid;
      bctx.beginPath();
      bctx.moveTo(plotBox.l, y);
      bctx.lineTo(plotBox.l + plotBox.w, y);
      bctx.stroke();
      if (m === 1 || plotBox.h > 320) bctx.fillText(fmtCount(m * Math.pow(10, e)), plotBox.l - 8, y);
    }
  }

  // horizontal: years, spaced so labels never collide
  const y0 = new Date(xs.lo).getUTCFullYear(), y1 = new Date(xs.hi).getUTCFullYear();
  const step = core.yearStep(y1 - y0, plotBox.w);
  bctx.textAlign = "center";
  bctx.textBaseline = "top";
  for (let yr = Math.ceil(y0 / step) * step; yr <= y1; yr += step) {
    const x = Math.round(sx(Date.UTC(yr, 0, 1))) + 0.5;
    if (x < plotBox.l || x > plotBox.l + plotBox.w) continue;
    bctx.strokeStyle = grid;
    bctx.beginPath();
    bctx.moveTo(x, plotBox.t);
    bctx.lineTo(x, plotBox.t + plotBox.h);
    bctx.stroke();
    bctx.fillText(String(yr), x, plotBox.t + plotBox.h + 7);
  }

  bctx.strokeStyle = axis;
  bctx.beginPath();
  bctx.moveTo(plotBox.l, plotBox.t + plotBox.h + 0.5);
  bctx.lineTo(plotBox.l + plotBox.w, plotBox.t + plotBox.h + 0.5);
  bctx.stroke();

  bctx.save();
  bctx.translate(14, plotBox.t + plotBox.h / 2);
  bctx.rotate(-Math.PI / 2);
  bctx.textAlign = "center";
  bctx.textBaseline = "top";
  bctx.fillStyle = muted;
  bctx.fillText("citations", 0, 0);
  bctx.restore();
}

function drawLabels() {
  const mode = document.getElementById("labels").value;
  if (mode === "none") return;
  const c = S.cols;
  const items = [];
  bctx.font = "12px system-ui, sans-serif";
  for (const [i, k] of posOf) {
    if (highlight && !inHighlight(i)) continue;
    if (frontierSet && !frontierSet.has(i) && c.seed[i] !== 1) continue;
    if (!pt.labels[i]) {
      const title = c.title[i] || "";
      const text = title.slice(0, 44) + (title.length > 44 ? "…" : "");
      pt.labels[i] = { text, w: bctx.measureText(text).width };
    }
    items.push({ ref: i, ...pt.labels[i], x: screenX[k], y: screenY[k], h: 16,
                 priority: c.seed[i] === 1 ? Infinity : yRaw(i) });
  }
  const placed = core.placeLabels(items, {
    x: plotBox.l, y: plotBox.t, w: plotBox.w, h: plotBox.h },
    { limit: frontierSet ? 30 : 22 });

  bctx.textBaseline = "middle";
  bctx.textAlign = "left";
  const byRef = new Map(items.map((it) => [it.ref, it]));
  for (const p of placed) {
    const it = byRef.get(p.ref);
    if (p.shifted) {
      // a short line back to the dot, so a nudged label still points at it
      const left = p.side === "left";
      bctx.strokeStyle = PAL.axis;
      bctx.lineWidth = 1;
      bctx.beginPath();
      bctx.moveTo(p.anchorX + (left ? -5 : 5), p.anchorY);
      bctx.lineTo(left ? p.x + it.w + 3 : p.x - 3, p.y);
      bctx.stroke();
    }
    // a plate in the surface colour, so the text stays readable over dense dots
    bctx.fillStyle = PAL.surface;
    bctx.globalAlpha = 0.85;
    bctx.fillRect(p.x - 3, p.y - 8, it.w + 6, 16);
    bctx.globalAlpha = 1;
    // text in ink tokens, never the series colour
    bctx.fillStyle = c.seed[p.ref] === 1 ? PAL.primary : PAL.secondary;
    bctx.fillText(it.text, p.x, p.y);
  }
}

/* The staircase through the frontier points, so the idea reads at a glance.
   Drawn in muted ink, not a series colour, because it is not a citation link. */
function drawFrontierPath() {
  if (!frontierPath.length || frontierPath.length < 2) return;
  bctx.save();
  bctx.strokeStyle = PAL.muted;
  bctx.globalAlpha = 0.45;
  bctx.lineWidth = 1;
  bctx.setLineDash([4, 3]);
  bctx.beginPath();
  for (let n = 0; n < frontierPath.length; n++) {
    const k = frontierPath[n];
    if (n === 0) { bctx.moveTo(screenX[k], screenY[k]); continue; }
    const prev = frontierPath[n - 1];
    bctx.lineTo(screenX[k], screenY[prev]);   // across at the old height
    bctx.lineTo(screenX[k], screenY[k]);      // then up to the new one
  }
  bctx.stroke();
  bctx.restore();
}

function renderLegend() {
  const root = document.getElementById("legend");
  root.innerHTML = GROUP.map((g) =>
    `<span class="key"><i style="background:${PAL.series[GROUP.indexOf(g)]}"></i>${g.label}</span>`).join("");
}

function renderCaption() {
  const sampled = (S.seeds || []).filter((s) => s.cites_state === "sampled");
  const bits = [`${drawnCount} of ${S.n} papers in view`];
  if (embeddingMode()) bits.push("t-SNE · nearby papers have similar text");
  if (view) bits.push("zoomed \u2014 double-click to fit");
  if (linksSkipped) bits.push(`${linksSkipped} fainter links not drawn`);
  if (S.undated) bits.push(`${S.undated} with no usable date left out`);
  if (S.orphans) bits.push(`${S.orphans} kept from a removed seed, not shown`);
  if (sampled.length) {
    bits.push(`${sampled.length} seed${sampled.length > 1 ? "s" : ""} too heavily cited to fetch in full ` +
      `(${sampled.map((s) => s.cites_rule).join("; ")})`);
  }
  document.getElementById("caption").textContent = bits.join(" \u00b7 ");
}

/* ---------------------------------------------------------------- hover layer */

function drawOverlay() {
  const dpr = window.devicePixelRatio || 1;
  octx.clearRect(0, 0, overlay.width / dpr, overlay.height / dpr);
  if (drag && drag.mode === "select") {
    octx.fillStyle = PAL.series[0] + "22";
    octx.strokeStyle = PAL.series[0];
    octx.lineWidth = 1;
    const x = Math.min(drag.x0, drag.x1), y = Math.min(drag.y0, drag.y1);
    const w = Math.abs(drag.x1 - drag.x0), h = Math.abs(drag.y1 - drag.y0);
    octx.fillRect(x, y, w, h);
    octx.strokeRect(x + 0.5, y + 0.5, w, h);
  }
  if (hoverIdx >= 0) {
    octx.beginPath();
    const i = visible[hoverIdx];
    const radius = document.getElementById("impactSize").checked
      ? dotRadius(S.cols.seed[i]) * pt.impactScale[i] + 3 : 9;
    octx.arc(screenX[hoverIdx], screenY[hoverIdx], radius, 0, 6.2832);
    octx.lineWidth = 2;
    octx.strokeStyle = PAL.primary;
    octx.stroke();
  }
}

function nearest(mx, my) {
  if (!screenX || !visible.length) return -1;
  let best = -1, bestD = Infinity;
  const scaled = document.getElementById("impactSize").checked;
  const reach = scaled ? 2 : 1;
  const cx = Math.floor(mx / 18), cy = Math.floor(my / 18);
  for (let dx = -reach; dx <= reach; dx++) {
    for (let dy = -reach; dy <= reach; dy++) {
      const arr = hitGrid.get(((cx + dx) << 12) ^ (cy + dy));
      if (!arr) continue;
      for (const k of arr) {
        const d = (screenX[k] - mx) ** 2 + (screenY[k] - my) ** 2;
        const i = visible[k];
        const hitRadius = scaled ? Math.max(12, dotRadius(S.cols.seed[i]) * pt.impactScale[i] + 1) : 12;
        if (d <= hitRadius * hitRadius && d < bestD) { bestD = d; best = k; }
      }
    }
  }
  return best;
}

function mousePos(ev) {
  const r = base.getBoundingClientRect();
  return { x: ev.clientX - r.left, y: ev.clientY - r.top };
}

base.style.cursor = "grab";

base.addEventListener("mousemove", (ev) => {
  if (!visible.length) return;
  const { x, y } = mousePos(ev);
  if (drag) {
    if (drag.mode === "pan") {
      // work from the live view rather than the drawn scales, because the
      // redraw is deferred to the next frame and would lag a fast drag
      const bx0 = view ? view.x0 : xs.lo, bx1 = view ? view.x1 : xs.hi;
      const by0 = view ? view.y0 : ys.lo, by1 = view ? view.y1 : ys.hi;
      const dx = (x - drag.lx) / plotBox.w * (bx1 - bx0);
      const dy = (y - drag.ly) / plotBox.h * (by1 - by0);
      view = { x0: bx0 - dx, x1: bx1 - dx, y0: by0 + dy, y1: by1 + dy };
      clampView();
      drag.lx = x; drag.ly = y;
      schedule();
    } else {
      drag.x1 = x; drag.y1 = y;
      drawOverlay();
    }
    return;
  }
  const k = nearest(x, y);
  if (k !== hoverIdx) {
    hoverIdx = k;
    drawOverlay();
    if (k < 0) { tip.hidden = true; }
    else {
      const i = visible[k], c = S.cols;
      const rel = GROUP[pt.group[i]].label;
      const approx = c.prec[i] === 2 ? " (year only)" : c.prec[i] === 1 ? " (month only)" : "";
      tip.hidden = false;
      tip.innerHTML = `<div>${esc(c.title[i])}</div>` +
        `<div class="m">${esc(c.date[i])}${approx} \u00b7 ${fmtCount(c.cites[i])} citations \u00b7 ${pt.impactRate[i].toFixed(1)} age-adjusted cites/yr \u00b7 ${rel}</div>`;
      const r = base.getBoundingClientRect();
      tip.style.left = Math.max(0, Math.min(x + 14, r.width - 340)) + "px";
      tip.style.top = Math.max(y - 10, 0) + "px";
    }
  }
});

base.addEventListener("mouseleave", () => { hoverIdx = -1; tip.hidden = true; drawOverlay(); });

base.addEventListener("mousedown", (ev) => {
  if (!fit) return;
  ev.preventDefault();          // otherwise dragging selects the page text
  const { x, y } = mousePos(ev);
  drag = { mode: ev.shiftKey ? "select" : "pan",
           x0: x, y0: y, x1: x, y1: y, lx: x, ly: y };
  base.style.cursor = drag.mode === "pan" ? "grabbing" : "crosshair";
});

window.addEventListener("mouseup", () => {
  if (!drag) return;
  const box = drag;
  drag = null;
  base.style.cursor = "grab";
  drawOverlay();
  if (box.mode === "pan") {
    // a press that barely moved is a click on a paper, not a drag
    if (Math.hypot(box.lx - box.x0, box.ly - box.y0) < 5) {
      const k = nearest(box.x0, box.y0);
      if (k >= 0) openPaper(S.cols.id[visible[k]]);
    }
    return;
  }
  if (Math.abs(box.x1 - box.x0) < 5 && Math.abs(box.y1 - box.y0) < 5) return;
  const lo = { x: Math.min(box.x0, box.x1), y: Math.min(box.y0, box.y1) };
  const hi = { x: Math.max(box.x0, box.x1), y: Math.max(box.y0, box.y1) };
  const picked = [];
  for (const [i, k] of posOf) {        // only dots that were painted
    if (screenX[k] >= lo.x && screenX[k] <= hi.x && screenY[k] >= lo.y && screenY[k] <= hi.y)
      picked.push(i);
  }
  showTable(picked);
});

base.addEventListener("wheel", (ev) => {
  ev.preventDefault();
  if (!visible.length) return;
  const { x, y } = mousePos(ev);
  // deltaMode 1 means the browser reported lines rather than pixels
  const amount = ev.deltaMode === 1 ? ev.deltaY * 16 : ev.deltaY;
  zoomAt(x, y, Math.exp(Math.max(-120, Math.min(120, amount)) * 0.0016));
  schedule();
}, { passive: false });

base.addEventListener("dblclick", (ev) => {
  ev.preventDefault();
  const { x, y } = mousePos(ev);
  if (nearest(x, y) < 0) resetView();   // double-clicking a dot opens it instead
});

/* ---------------------------------------------------------------- panels */

function renderSeeds() {
  const list = document.getElementById("seedList");
  const seeds = S.seeds || [];
  document.getElementById("seedHint").hidden = seeds.length > 0;
  list.innerHTML = seeds.map((s) => {
    const warn = [];
    if (s.paper_id.startsWith("https://openalex.org/")) warn.push("OpenAlex");
    if (s.refs_state === "incomplete" || s.cites_state === "incomplete") warn.push("incomplete fetch; add this paper again to retry");
    if (s.refs_state === "sampled") warn.push("reference list sampled");
    if (s.refs_state === "unavailable") warn.push("reference list withheld by the publisher");
    if (s.cites_state === "sampled") warn.push("citing papers sampled: " + s.cites_rule);
    const on = highlight && highlight.kind === "seed" && highlight.i === s.seed_index;
    return `<li data-i="${s.seed_index}" class="${on ? "on" : ""}">
      <span class="n">${fmtCount(s.citation_count || 0)}</span>
      <span class="t">${esc(s.title || s.paper_id)}
        ${warn.length ? `<span class="warn">${esc(warn.join(" · "))}</span>` : ""}</span>
      <button data-remove="${esc(s.paper_id)}" title="Remove this seed (keeps the papers already fetched)">×</button>
    </li>`;
  }).join("");
  list.querySelectorAll("li").forEach((li) => {
    li.addEventListener("click", (ev) => {
      if (ev.target.dataset.remove) return;
      const i = Number(li.dataset.i);
      const on = highlight && highlight.kind === "seed" && highlight.i === i;
      highlight = on ? null : { kind: "seed", i };
      rebuildHighlight();
      renderSeeds();
      renderTopics();
      drawBase();
    });
  });
  list.querySelectorAll("button[data-remove]").forEach((b) => {
    b.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await fetch("/api/seed/remove", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paper_id: b.dataset.remove }),
      });
      highlight = null;
      await loadGraph();
    });
  });
}

let openPaperId = null;
let selectedEdges = null;

// Share completed and in-flight lookups. A graph refresh clears paper records
// because their seed links and citation counts may have changed.
const paperRequests = new Map();
function paperData(kind, id) {
  const url = "/api/" + kind + "?id=" + encodeURIComponent(id);
  if (paperRequests.has(url)) return paperRequests.get(url);
  const request = fetch(url).then(async response => {
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || "Request failed");
    return result;
  }).catch(error => {
    if (paperRequests.get(url) === request) paperRequests.delete(url);
    throw error;
  });
  if (paperRequests.size >= 256) paperRequests.delete(paperRequests.keys().next().value);
  paperRequests.set(url, request);
  return request;
}

async function openPaper(id) {
  openPaperId = id;
  selectedEdges = null;
  schedule();
  const box = document.getElementById("detail");
  box.hidden = false;
  const i = S.cols.id.indexOf(id);
  box.innerHTML = i >= 0 ? `<h3>${esc(S.cols.title[i])}</h3>` : '<p>Loading…</p>';
  let rec;
  try {
    rec = await paperData("paper", id);
  } catch (error) {
    if (id === openPaperId) box.textContent = error.message;
    return;
  }
  if (id !== openPaperId) return;
  selectedEdges = {index: i, groups: [new Set(rec.references), new Set(rec.citers)]};
  schedule();
  const isSeed = (S.seeds || []).some((s) => s.paper_id === id);
  box.innerHTML = `
    <h3>${esc(rec.title)}</h3>
    <div class="meta">${esc(rec.pub_date || "date unknown")}
      ${rec.date_precision && rec.date_precision !== "day" ? "(" + rec.date_precision + " only)" : ""}
      · ${fmtCount(rec.citation_count || 0)} citations${i >= 0 ? " · " + pt.impactRate[i].toFixed(1) + " age-adjusted cites/yr" : ""}${rec.venue ? " · " + esc(rec.venue) : ""}</div>
    <div class="edgeKey"><span>References</span><span>Cited by</span></div>
    <p class="tldr" id="tldrSlot" hidden></p>
    <div class="row">
      ${isSeed ? "" : `<button class="primary" id="addSeed">Add as seed</button>`}
      ${/^https?:\/\//i.test(rec.pdf_url || "") ? `<a href="${esc(rec.pdf_url)}" target="_blank" rel="noopener"><button>PDF</button></a>` : ""}
      ${rec.doi ? `<a href="https://doi.org/${esc(rec.doi)}" target="_blank" rel="noopener"><button>DOI</button></a>` : ""}
      ${rec.arxiv_id ? `<a href="https://arxiv.org/abs/${esc(rec.arxiv_id)}" target="_blank" rel="noopener"><button>arXiv</button></a>` : ""}
      <button id="closeDetail" class="ghost">Close</button>
    </div>
    <p class="abs">${rec.abstract ? esc(rec.abstract) : "<em>Loading abstract…</em>"}</p>`;
  if (!rec.abstract) {
    const slot = box.querySelector(".abs");
    paperData("abstract", id).then(out => {
      slot.textContent = out.abstract || "No abstract available from the paper sources.";
    }).catch(() => { slot.textContent = "Could not retrieve the abstract."; });
  }
  for (const kind of ["affiliations", "figures"]) {
    const panel = document.createElement("section");
    panel.textContent = "Loading " + kind + "…";
    const load = () => paperData(kind, id).then(items => {
        if (!panel.isConnected) return;
        if (!items.length) {
          panel.textContent = kind === "figures"
            ? "Could not extract figures from the available sources."
            : "No affiliations available.";
        } else if (kind === "affiliations") {
          panel.innerHTML = items.map(a =>
            '<div>' + esc(a.name) + ' · ' + esc(a.institutions.join(", ")) + '</div>').join("");
        } else {
          renderFigureGallery(panel, items);
        }
      }).catch(() => { panel.textContent = "Could not load " + kind + "."; });
    if (kind === "affiliations") {
      const disclosure = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "Authors and affiliations";
      disclosure.append(summary, panel);
      box.append(disclosure);
      disclosure.addEventListener("toggle", () => { if (disclosure.open) load(); }, {once: true});
    } else {
      box.append(panel);
      load();
    }
  }
  // The one-sentence summary needs its own request, so fill it in once it lands
  // rather than making the panel wait for it.
  if (rec.tldr != null) { showTldr(id, rec.tldr); } else {
    paperData("tldr", id).then((out) => showTldr(id, out.tldr))
      .catch(() => {});
  }
  const add = document.getElementById("addSeed");
  if (add) add.addEventListener("click", () => expandSeed(id));
  document.getElementById("closeDetail").addEventListener("click", () => {
    box.hidden = true;
    openPaperId = null;
    selectedEdges = null;
    schedule();
  });
}

function showTldr(id, text) {
  if (id !== openPaperId) return;   // a different paper was opened meanwhile
  const slot = document.getElementById("tldrSlot");
  if (!slot || !text) return;
  slot.hidden = false;
  slot.textContent = text;
}

function showTable(indices) {
  const box = document.getElementById("tableView");
  if (!indices.length) { box.hidden = true; return; }
  const c = S.cols;
  const rows = indices.slice().sort((a, b) => c.cites[b] - c.cites[a]);
  box.hidden = false;
  box.innerHTML = `<h2>${rows.length} selected</h2>
    <div class="row">
      <button id="addMany">Add top ${Math.min(5, rows.length)} as seeds</button>
      <button id="closeTable" class="ghost">Close</button>
    </div>
    <p class="hint">Each seed takes a few seconds to fetch, limited by the API.</p>
    <table><thead><tr><th>Title</th><th>Year</th><th>Cites</th></tr></thead><tbody>
    ${rows.slice(0, 80).map((i) =>
      `<tr><td class="t" data-id="${esc(c.id[i])}">${esc(c.title[i])}</td>
           <td>${esc((c.date[i] || "").slice(0, 4))}</td>
           <td>${fmtCount(c.cites[i])}</td></tr>`).join("")}
    </tbody></table>
    ${rows.length > 80 ? `<p class="hint">Showing the 80 most cited.</p>` : ""}`;
  box.querySelectorAll("td.t").forEach((td) =>
    td.addEventListener("click", () => openPaper(td.dataset.id)));
  document.getElementById("closeTable").addEventListener("click", () => { box.hidden = true; });
  document.getElementById("addMany").addEventListener("click", async () => {
    for (const i of rows.slice(0, 5)) await expandSeed(c.id[i]);
  });
}

function renderTopics() {
  const box = document.getElementById("topics");
  const list = S.clusters || [];
  const stale = S.topics_stale;
  if (!list.length) {
    box.innerHTML = `
      <p class="hint">Group the papers by what they are about, using the words in
      their titles and abstracts.</p>
      <button id="runTopics">Find topics</button>`;
  } else {
    box.innerHTML = (stale
      ? `<p class="hint">These names were worked out for a different set of
         papers. Regroup to fit what is on the plot now
         (${S.untopiced} papers have no topic).</p>` : "") +
      `<ul class="seeds">` + list.map((c) => {
      const on = highlight && highlight.kind === "cluster" && highlight.id === c.id;
      return `<li data-c="${c.id}" class="${on ? "on" : ""}">
        <span class="n">${c.size}</span><span class="t">${esc(c.label)}</span></li>`;
    }).join("") + `</ul>
      <div class="row"><button id="runTopics" class="ghost">Regroup</button></div>`;
    box.querySelectorAll("li[data-c]").forEach((li) => li.addEventListener("click", () => {
      const id = Number(li.dataset.c);
      const on = highlight && highlight.kind === "cluster" && highlight.id === id;
      highlight = on ? null : { kind: "cluster", id };
      rebuildHighlight();
      renderTopics();
      renderSeeds();
      drawBase();
    }));
  }
  document.getElementById("runTopics").addEventListener("click", groupTopics);
}

/* ---------------------------------------------------------------- fetching */

async function expandSeed(ref) {
  status("Fetching references and citing papers for " + ref + " …");
  try {
    const res = await fetch("/api/expand", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ref }),
    });
    const info = await res.json();
    if (info.error) { status(info.error, true); return; }
    status((info.steps || []).join("  ·  "), Boolean(info.warning));
    document.getElementById("detail").hidden = true;
    await loadGraph();
  } catch (err) {
    status(String(err), true);
  }
}

document.getElementById("searchForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const q = document.getElementById("searchBox").value.trim();
  if (!q) return;
  // A DOI, arXiv id or link can be expanded directly; anything else is a title search.
  if (/^(10\.|arxiv:|doi:|https?:|W\d+$)/i.test(q) || /^\d{4}\.\d{4,5}$/.test(q) || /^[0-9a-f]{40}$/i.test(q)) {
    return expandSeed(q);
  }
  status("Searching…");
  let out;
  try {
    out = await (await fetch("/api/search?q=" + encodeURIComponent(q))).json();
  } catch (err) {
    status(String(err), true);
    return;
  }
  if (out.error) { status(out.error, true); return; }
  const box = document.getElementById("tableView");
  box.hidden = false;
  box.innerHTML = `<h2>Search results</h2>
    <table><thead><tr><th>Title</th><th>Year</th><th>Cites</th></tr></thead><tbody>
    ${(out.results || []).map((r) =>
      `<tr><td class="t" data-ref="${esc(r.paperId)}">${esc(r.title)}</td>
           <td>${esc(r.year || "")}</td><td>${fmtCount(r.citationCount || 0)}</td></tr>`).join("")}
    </tbody></table>
    <p class="hint">Click a title to use it as a seed.</p>`;
  status("");
  box.querySelectorAll("td.t").forEach((td) =>
    td.addEventListener("click", () => { box.hidden = true; expandSeed(td.dataset.ref); }));
});

/* ---------------------------------------------------------------- controls */

// Remember how the view was left. The seeds live in the database; these are
// just the view settings, so the browser is the right place for them.
const SETTING_IDS = ["plotMode", "minCites", "fullRange", "labels", "impactSize"];

function saveSettings() {
  const out = {};
  for (const id of SETTING_IDS) {
    const el = document.getElementById(id);
    out[id] = el.type === "checkbox" ? el.checked : el.value;
  }
  try { localStorage.setItem("paperpusher.view", JSON.stringify(out)); } catch (e) {}
}

function restoreSettings() {
  let saved;
  try { saved = JSON.parse(localStorage.getItem("paperpusher.view") || "null"); } catch (e) {}
  if (saved) {
    for (const id of SETTING_IDS) {
      if (!(id in saved)) continue;
      const el = document.getElementById(id);
      if (el.type === "checkbox") el.checked = !!saved[id];
      else el.value = saved[id];
    }
  }
  SETTING_IDS.forEach((id) =>
    document.getElementById(id).addEventListener("change", saveSettings));
}

function syncPlotControls() {
  for (const id of ["fullRange", "labels"]) {
    document.getElementById(id).parentElement.hidden = spatialMode();
  }
}
document.getElementById("plotMode").addEventListener("change", () => {
  syncPlotControls();
  view = null;
  if (!S) return;
  refreshFit();
  schedule();
  maybeGroupTopics();
});
document.getElementById("fullRange").addEventListener("change", () => {
  refreshFit();
  schedule();
});
["labels", "impactSize"].forEach((id) =>
  document.getElementById(id).addEventListener("change", schedule));
// Lowering the floor needs papers the server did not send, so refetch.
document.getElementById("minCites").addEventListener("change", loadGraph);

document.getElementById("fitBtn").addEventListener("click", resetView);

document.getElementById("themeBtn").addEventListener("click", () => {
  const root = document.documentElement;
  const dark = root.getAttribute("data-theme") === "dark";
  root.setAttribute("data-theme", dark ? "light" : "dark");
  document.getElementById("themeBtn").textContent = dark ? "Dark" : "Light";
  readPalette();
  drawBase();
});

const divider = document.getElementById("sideDivider");
const sidebar = document.getElementById("sidebar");
const layoutRow = sidebar.parentElement;
function resizeSidebar(width) {
  const total = layoutRow.clientWidth;
  const max = Math.max(1, total - Math.min(240, total * 0.45) - divider.offsetWidth);
  const min = Math.min(190, max);
  const value = Math.round(Math.max(min, Math.min(width, max)));
  sidebar.style.width = value + "px";
  divider.setAttribute("aria-valuemin", Math.round(min));
  divider.setAttribute("aria-valuemax", Math.round(max));
  divider.setAttribute("aria-valuenow", value);
}
divider.addEventListener("pointerdown", ev => {
  if (ev.button !== 0) return;
  ev.preventDefault();
  divider.focus();
  divider.setPointerCapture(ev.pointerId);
});
divider.addEventListener("pointermove", ev => {
  if (divider.hasPointerCapture(ev.pointerId)) {
    resizeSidebar(layoutRow.getBoundingClientRect().right - ev.clientX - divider.offsetWidth / 2);
  }
});
divider.addEventListener("keydown", ev => {
  if (!["ArrowLeft", "ArrowRight"].includes(ev.key)) return;
  ev.preventDefault();
  resizeSidebar(sidebar.offsetWidth + (ev.key === "ArrowLeft" ? 20 : -20));
});
new ResizeObserver(() => resizeSidebar(sidebar.offsetWidth)).observe(layoutRow);
new ResizeObserver(() => { sizeDirty = true; schedule(); }).observe(base.parentElement);
// the display can move to a screen with a different pixel density
if (window.matchMedia) {
  window.matchMedia("(prefers-color-scheme: dark)")
    .addEventListener("change", () => { readPalette(); drawBase(); });
}

restoreSettings();
syncPlotControls();
loadGraph();
