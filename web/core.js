/* Pure helpers for the plot.

   Nothing in here touches the document or a canvas, which is what lets it run
   under a plain JavaScript engine in the test suite. plot.js keeps the drawing
   and the event handling; the arithmetic lives here. */
(function (root) {
  "use strict";

  /* A paper is on the frontier when no other paper is both newer and more
     cited. Sort newest first and sweep: anything that beats every newer paper
     is on it. The result is the staircase running from the latest work up to
     the most cited, which is the trade-off worth reading along. */
  function frontier(points) {
    const idx = points.map(function (_, i) { return i; });
    idx.sort(function (a, b) {
      return (points[b].t - points[a].t) || (points[b].v - points[a].v);
    });
    const out = [];
    let best = -Infinity;
    for (let n = 0; n < idx.length; n++) {
      const p = points[idx[n]];
      if (p.v > best) { best = p.v; out.push(idx[n]); }
    }
    return out;                       // newest first
  }

  function overlaps(a, b, padX, padY) {
    return !(a.x > b.x + b.w + padX || a.x + a.w + padX < b.x ||
             a.y > b.y + b.h + padY || a.y + a.h + padY < b.y);
  }

  /* Lay out labels so none of them overlap.

     Each one wants to sit just to the right of its dot. If that spot is taken,
     it is nudged up and down in small steps and the first free slot wins. A
     label that had to move comes back with `shifted` set, so the caller can
     draw a short line back to the dot it belongs to. Anything that cannot be
     fitted is dropped rather than drawn on top of something else. */
  function placeLabels(items, box, opts) {
    const o = opts || {};
    const gap = o.gap === undefined ? 11 : o.gap;
    const limit = o.limit === undefined ? 24 : o.limit;
    const step = o.step === undefined ? 7 : o.step;
    const maxShift = o.maxShift === undefined ? 60 : o.maxShift;
    const padX = o.padX === undefined ? 4 : o.padX;
    const padY = o.padY === undefined ? 2 : o.padY;

    const sorted = items.slice().sort(function (a, b) {
      return (b.priority - a.priority) || (a.y - b.y);
    });
    const offsets = [0];
    for (let d = step; d <= maxShift; d += step) { offsets.push(-d); offsets.push(d); }

    const placed = [];
    const out = [];
    for (let n = 0; n < sorted.length && out.length < limit; n++) {
      const it = sorted[n];
      // to the right of the dot by preference; to its left when the right-hand
      // edge is too close, which is where the newest papers all sit
      const lefts = [it.x + gap, it.x - gap - it.w];
      let done = false;
      for (let si = 0; si < lefts.length && !done; si++) {
        const x = lefts[si];
        if (x < box.x || x + it.w > box.x + box.w) continue;
        for (let k = 0; k < offsets.length; k++) {
          const candidate = { x: x, y: it.y - it.h / 2 + offsets[k], w: it.w, h: it.h };
          if (candidate.y < box.y || candidate.y + candidate.h > box.y + box.h) continue;
          let clash = false;
          for (let m = 0; m < placed.length; m++) {
            if (overlaps(candidate, placed[m], padX, padY)) { clash = true; break; }
          }
          if (clash) continue;
          placed.push(candidate);
          out.push({ ref: it.ref, x: candidate.x, y: candidate.y + it.h / 2,
                     anchorX: it.x, anchorY: it.y,
                     side: si === 0 ? "right" : "left",
                     shifted: offsets[k] !== 0 || si !== 0 });
          done = true;
          break;
        }
      }
    }
    return out;
  }

  /* Which papers a selection lights up, worked out once instead of being
     re-tested for every dot on every redraw. */
  function connected(mask, index) {
    if (typeof mask === "number") return index < 32 && (mask & (1 << index)) !== 0;
    return (BigInt(mask) & (1n << BigInt(index))) !== 0n;
  }

  function highlightSet(kind, id, cols, seedIndexById) {
    if (kind === null || kind === undefined) return null;
    const out = new Set();
    const n = cols.id.length;
    if (kind === "cluster") {
      for (let i = 0; i < n; i++) if (cols.cluster[i] === id) out.add(i);
      return out;
    }
    for (let i = 0; i < n; i++) {
      if (connected(cols.up[i], id) || connected(cols.down[i], id)) { out.add(i); continue; }
      if (cols.seed[i] === 1 && seedIndexById[cols.id[i]] === id) out.add(i);
    }
    return out;
  }

  /* Choosing which papers to show. Each mode takes the pool that already
     cleared the citation floor and narrows it further. Adding a mode means
     adding one entry here. */
  const MODES = {
    min: function (pool) { return pool; },

    pct: function (pool, ctx) {
      const want = Math.max(1, Math.ceil(pool.length * ctx.pct / 100));
      const ranked = pool.slice().sort(function (a, b) {
        return ctx.value(b) - ctx.value(a);
      });
      const keep = new Set(ranked.slice(0, want));
      return pool.filter(function (i) { return keep.has(i) || ctx.isSeed(i); });
    },

    bucket: function (pool, ctx) {
      const buckets = new Map();
      for (let n = 0; n < pool.length; n++) {
        const i = pool[n];
        const key = ctx.bucketOf(i);
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(i);
      }
      const keep = new Set();
      buckets.forEach(function (list) {
        list.sort(function (a, b) { return ctx.value(b) - ctx.value(a); });
        for (let n = 0; n < Math.min(ctx.topN, list.length); n++) keep.add(list[n]);
      });
      return pool.filter(function (i) { return keep.has(i) || ctx.isSeed(i); });
    },

    frontier: function (pool, ctx) {
      const pts = pool.map(function (i) { return { t: ctx.time(i), v: ctx.value(i) }; });
      const keep = new Set(frontier(pts).map(function (n) { return pool[n]; }));
      return pool.filter(function (i) { return keep.has(i) || ctx.isSeed(i); });
    },
  };

  /* The bounds that hold the data. A couple of very old references should not
     spend half the canvas on empty decades, so unless the whole span is asked
     for, the earliest few per cent are framed out and counted. */
  function fitScales(times, values, opts) {
    const o = opts || {};
    const trim = o.full ? 0 : (o.trim === undefined ? 0.02 : o.trim);
    const floor = o.floor === undefined ? 0.3 : o.floor;
    if (!times.length) return null;
    const sorted = times.slice().sort(function (a, b) { return a - b; });
    const cut = Math.floor(sorted.length * trim);
    const t0 = sorted[cut], t1 = sorted[sorted.length - 1];
    const padT = Math.max((t1 - t0) * 0.03, 60 * 864e5);
    let lo = Infinity, hi = -Infinity;
    for (let n = 0; n < values.length; n++) {
      const v = Math.log10(Math.max(values[n], floor));
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    lo = Math.floor(lo * 2) / 2 - 0.1;
    hi = Math.ceil(hi * 2) / 2 + 0.1;
    if (hi - lo < 1) hi = lo + 1;
    return { x0: t0 - padT, x1: t1 + padT, y0: lo, y1: hi,
             clipped: sorted.filter(function (t) { return t < t0; }).length };
  }

  /* Year gaps wide enough that the tick labels cannot collide. */
  function yearStep(span, widthPx, perLabel) {
    const steps = [1, 2, 5, 10, 20, 25, 50, 100];
    for (let n = 0; n < steps.length; n++) {
      if (span / steps[n] <= widthPx / (perLabel || 54)) return steps[n];
    }
    return steps[steps.length - 1];
  }

  root.PaperPusherCore = { frontier: frontier, placeLabels: placeLabels,
                      connected: connected, highlightSet: highlightSet, MODES: MODES,
                      fitScales: fitScales, yearStep: yearStep };
})(typeof globalThis !== "undefined" ? globalThis : this);
