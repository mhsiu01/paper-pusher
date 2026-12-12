"""Render the same geometry plot.js draws, as a PNG, so the layout can be
looked at without a browser. A faithful port of the scale, tick and label code
in web/plot.js -- not the real page, but the same arithmetic.

Supersampled 3x and downscaled, because Pillow does not antialias circles.
"""
import datetime as dt
import json
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFont
from py_mini_racer import MiniRacer
import matplotlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import paperpusher

FONT_PATH = os.path.join(os.path.dirname(matplotlib.__file__),
                         "mp" "l-data", "fonts", "ttf", "DejaVuSans.ttf")

# The frontier, the label placement and the scale fitting are the page's own
# code, run through a JavaScript engine. Reimplementing them here is what made
# this tool drift away from the real plot three times.
_JS = MiniRacer()
_JS.eval(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "web", "core.js")).read())


def js(expr):
    return json.loads(_JS.eval("JSON.stringify(%s)" % expr))

THEMES = {
    "light": dict(surface="#fcfcfb", grid="#e1e0d9", axis="#c3c2b7", muted="#898781",
                  primary="#0b0b0b", secondary="#52514e",
                  series=("#2a78d6", "#eb6834", "#1baf7a")),
    "dark":  dict(surface="#1a1a19", grid="#2c2c2a", axis="#383835", muted="#898781",
                  primary="#f0efec", secondary="#c3c2b7",
                  series=("#3987e5", "#d95926", "#199e70")),
}
BOX = dict(l=58, r=16, t=14, b=42)
SS = 3   # supersample factor


def y_raw(cites, age_years, by_rate):
    return cites / age_years if by_rate else cites


def build(conn, min_citations=1, mode="min", top_n=5, bucket=3, by_rate=False, full_range=False):
    p = paperpusher.graph_payload(conn, min_citations)
    c = p["cols"]
    now = dt.datetime.now(dt.timezone.utc)
    pts = []
    for i in range(p["n"]):
        d = dt.datetime.fromisoformat(c["date"][i]).replace(tzinfo=dt.timezone.utc)
        age = max((now - d).days / 365.25, 0.25)
        up, down = c["up"][i], c["down"][i]
        pts.append(dict(t=d, age=age, cites=c["cites"][i], prec=c["prec"][i],
                        seed=c["seed"][i], title=c["title"][i],
                        cluster=c["cluster"][i], pid=c["id"][i],
                        up=c["up"][i], down=c["down"][i],
                        group=2 if (up and down) else 1 if down else 0))
    pool = [i for i, q in enumerate(pts) if q["cites"] >= min_citations or q["seed"]]
    if mode == "bucket":
        buckets = {}
        for i in pool:
            q = pts[i]
            key = q["t"].year * 12 + (q["t"].month - 1) // bucket * bucket
            buckets.setdefault(key, []).append(i)
        keep = set()
        for lst in buckets.values():
            lst.sort(key=lambda i: -y_raw(pts[i]["cites"], pts[i]["age"], by_rate))
            keep.update(lst[:top_n])
        keep.update(i for i in pool if pts[i]["seed"])
        pool = [i for i in pool if i in keep]
    return p, pts, pool


def render(conn, path, theme="light", size=(1100, 620), highlight_cluster=None,
           highlight_seed=None, labels="frontier", **kw):
    T = THEMES[theme]
    p, pts, pool = build(conn, **kw)
    by_rate = kw.get("by_rate", False)
    W, H = size
    bw = W - BOX["l"] - BOX["r"]
    bh = H - BOX["t"] - BOX["b"]
    img = Image.new("RGB", (W * SS, H * SS), T["surface"])
    dr = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT_PATH, 12 * SS)

    times = [q["t"].timestamp() * 1000 for q in (pts[i] for i in pool)]
    values = [y_raw(pts[i]["cites"], pts[i]["age"], by_rate) for i in pool]
    fit = js("PaperPusherCore.fitScales(%s, %s, %s)"
             % (json.dumps(times), json.dumps(values),
                json.dumps({"full": bool(kw.get("full_range"))})))
    x_lo, x_hi = fit["x0"] / 1000, fit["x1"] / 1000
    clipped = fit["clipped"]
    y_lo, y_hi = fit["y0"], fit["y1"]

    sx = lambda t: (BOX["l"] + (t - x_lo) / (x_hi - x_lo) * bw) * SS
    sy = lambda v: (BOX["t"] + (1 - (v - y_lo) / (y_hi - y_lo)) * bh) * SS

    def fmt(v):
        return (f"{v/1000:.0f}K" if v >= 10000 else f"{v/1000:.1f}".rstrip("0").rstrip(".") + "K") \
            if v >= 1000 else str(round(v))

    # horizontal gridlines on decades, with 2 and 5 as minors
    for e in range(math.floor(y_lo), math.ceil(y_hi) + 1):
        for m in (1, 2, 5):
            v = math.log10(m * 10 ** e)
            if not (y_lo <= v <= y_hi):
                continue
            y = sy(v)
            dr.line([(BOX["l"] * SS, y), ((BOX["l"] + bw) * SS, y)],
                    fill=T["axis"] if m == 1 else T["grid"], width=SS)
            if m == 1 or bh > 320:
                lab = fmt(m * 10 ** e)
                tw = dr.textlength(lab, font=font)
                dr.text(((BOX["l"] - 8) * SS - tw, y - 7 * SS), lab, font=font, fill=T["muted"])

    # vertical gridlines on years, step chosen so labels cannot collide
    yr0 = dt.datetime.fromtimestamp(x_lo, dt.timezone.utc).year
    yr1 = dt.datetime.fromtimestamp(x_hi, dt.timezone.utc).year
    step = js("PaperPusherCore.yearStep(%d, %d)" % (yr1 - yr0, bw))
    for yr in range(math.ceil(yr0 / step) * step, yr1 + 1, step):
        t = dt.datetime(yr, 1, 1, tzinfo=dt.timezone.utc).timestamp()
        if not (x_lo <= t <= x_hi):
            continue
        x = sx(t)
        dr.line([(x, BOX["t"] * SS), (x, (BOX["t"] + bh) * SS)], fill=T["grid"], width=SS)
        tw = dr.textlength(str(yr), font=font)
        dr.text((x - tw / 2, (BOX["t"] + bh + 7) * SS), str(yr), font=font, fill=T["muted"])
    dr.line([(BOX["l"] * SS, (BOX["t"] + bh) * SS), ((BOX["l"] + bw) * SS, (BOX["t"] + bh) * SS)],
            fill=T["axis"], width=SS)

    seed_bit = None if highlight_seed is None else (1 << highlight_seed)
    seed_pid = None
    if seed_bit is not None:
        for s_ in p["seeds"]:
            if s_["seed_index"] == highlight_seed:
                seed_pid = s_["paper_id"]

    def lit(q):
        if highlight_cluster is not None:
            return q["cluster"] == highlight_cluster
        if seed_bit is not None:
            return q["pid"] == seed_pid or (q["up"] & seed_bit) or (q["down"] & seed_bit)
        return True

    def mix(hexcol, a):
        c1 = tuple(int(hexcol[j:j+2], 16) for j in (1, 3, 5))
        c0 = tuple(int(T["surface"][j:j+2], 16) for j in (1, 3, 5))
        return tuple(round(c0[j] + (c1[j] - c0[j]) * a) for j in range(3))

    # positions first, so the connector curves can go underneath the dots
    order = sorted(pool, key=lambda i: pts[i]["cites"])
    pos = {}
    for i in order:
        q = pts[i]
        x = sx(q["t"].timestamp())
        y = sy(math.log10(max(y_raw(q["cites"], q["age"], by_rate), 0.3)))
        if BOX["l"] * SS <= x <= (BOX["l"] + bw) * SS:
            pos[i] = (x, y)

    skipped = 0
    if seed_bit is not None and seed_pid:
        anchor = next((pos[i] for i in pos if pts[i]["pid"] == seed_pid), None)
        if anchor:
            for d, key in ((0, "up"), (1, "down")):
                targets = [i for i in pos if pts[i][key] & seed_bit]
                if len(targets) > 300:
                    targets.sort(key=lambda i: -pts[i]["cites"])
                    skipped += len(targets) - 300
                    targets = targets[:300]
                col = mix(T["series"][d], 0.30)
                for i in targets:
                    x1, y1 = pos[i]
                    dx, dy = x1 - anchor[0], y1 - anchor[1]
                    ln = math.hypot(dx, dy) or 1
                    bow = min(ln * 0.14, 46 * SS)
                    cxp = (anchor[0] + x1) / 2 - dy / ln * bow
                    cyp = (anchor[1] + y1) / 2 + dx / ln * bow
                    poly = []
                    for st in range(13):
                        t = st / 12
                        u = 1 - t
                        poly.append((u * u * anchor[0] + 2 * u * t * cxp + t * t * x1,
                                     u * u * anchor[1] + 2 * u * t * cyp + t * t * y1))
                    dr.line(poly, fill=col, width=SS, joint="curve")
    for i in order:
        q = pts[i]
        x = sx(q["t"].timestamp())
        y = sy(math.log10(max(y_raw(q["cites"], q["age"], by_rate), 0.3)))
        if x < (BOX["l"] - 2) * SS:
            continue
        pos[i] = (x, y)
        r = (6.5 if q["seed"] else 4) * SS
        ring = 2 * SS
        near = highlight_cluster is None or q["cluster"] == highlight_cluster
        def mix(hexcol, a):
            c1 = tuple(int(hexcol[j:j+2], 16) for j in (1, 3, 5))
            c0 = tuple(int(T["surface"][j:j+2], 16) for j in (1, 3, 5))
            return tuple(round(c0[j] + (c1[j] - c0[j]) * a) for j in range(3))
        a = 0.92 if highlight_cluster is None else (1.0 if near else 0.1)
        dr.ellipse([x - r - ring, y - r - ring, x + r + ring, y + r + ring], fill=T["surface"])
        dr.ellipse([x - r, y - r, x + r, y + r], fill=mix(T["series"][q["group"]], a))
        if q["seed"]:
            dr.ellipse([x - r, y - r, x + r, y + r], outline=mix(T["primary"], a), width=2 * SS)
        elif q["prec"] == 2:
            dr.ellipse([x - r + ring, y - r + ring, x + r - ring, y + r - ring], fill=T["surface"])

    # greedy, collision-checked labels: seeds first, then the most cited
    shown = [i for i in pool if i in pos
             and ((highlight_cluster is None and highlight_seed is None) or lit(pts[i]))]
    front = None
    if labels == "frontier":
        order = js("PaperPusherCore.frontier(%s)" % json.dumps(
            [{"t": pts[i]["t"].timestamp(), "v": y_raw(pts[i]["cites"], pts[i]["age"], by_rate)}
             for i in shown]))
        front = {shown[n] for n in order}
    cand = [i for i in shown if front is None or i in front or pts[i]["seed"]]
    if front is not None and len(front) > 1:
        stair = [i for i in sorted(front, key=lambda i: -pts[i]["t"].timestamp()) if i in pos]
        for a in range(len(stair) - 1):
            x0, y0p = pos[stair[a]]
            x1, y1p = pos[stair[a + 1]]
            dr.line([x0, y0p, x1, y0p], fill=mix(T["muted"], 0.45), width=SS)
            dr.line([x1, y0p, x1, y1p], fill=mix(T["muted"], 0.45), width=SS)

    titles = {}
    items = []
    for i in cand:
        t = pts[i]["title"][:44] + ("\u2026" if len(pts[i]["title"]) > 44 else "")
        titles[i] = t
        items.append({"ref": i, "x": pos[i][0] / SS, "y": pos[i][1] / SS,
                      "w": dr.textlength(t, font=font) / SS, "h": 16,
                      "priority": 1e18 if pts[i]["seed"]
                      else y_raw(pts[i]["cites"], pts[i]["age"], by_rate)})
    placed = js("PaperPusherCore.placeLabels(%s, %s, %s)" % (
        json.dumps(items),
        json.dumps({"x": BOX["l"], "y": BOX["t"], "w": bw, "h": bh}),
        json.dumps({"limit": 30 if front is not None else 22})))
    drawn = len(placed)
    for pl in placed:
        i = pl["ref"]
        w = dr.textlength(titles[i], font=font) / SS
        if pl["shifted"]:
            left = pl.get("side") == "left"
            dr.line([(pl["anchorX"] + (-5 if left else 5)) * SS, pl["anchorY"] * SS,
                     ((pl["x"] + w + 3) if left else (pl["x"] - 3)) * SS, pl["y"] * SS],
                    fill=T["axis"], width=SS)
        dr.rectangle([(pl["x"] - 3) * SS, (pl["y"] - 8) * SS,
                      (pl["x"] + w + 3) * SS, (pl["y"] + 8) * SS], fill=T["surface"])
        dr.text((pl["x"] * SS, (pl["y"] - 7) * SS), titles[i], font=font,
                fill=T["primary"] if pts[i]["seed"] else T["secondary"])

    # legend and caption, as the page shows them
    labels = ["Reference of a seed", "Cites a seed", "Both directions"]
    lx = BOX["l"]
    for k, lab in enumerate(labels):
        cy = (H - 14) * SS
        dr.ellipse([lx * SS, cy - 5 * SS, (lx + 10) * SS, cy + 5 * SS], fill=T["series"][k])
        dr.text(((lx + 15) * SS, cy - 7 * SS), lab, font=font, fill=T["secondary"])
        lx += 15 + dr.textlength(lab, font=font) / SS + 22
    cap = f"{len(pos)} of {p['n']} papers shown"
    if p["undated"]:
        cap += f" · {p['undated']} with no usable date left out"
    dr.text((BOX["l"] * SS, (H - 30) * SS), cap, font=font, fill=T["muted"])
    dr.text((14 * SS, BOX["t"] * SS),
            "citations per year" if by_rate else "citations", font=font, fill=T["muted"])

    img.resize((W, H), Image.LANCZOS).save(path)
    overlaps = sum(1 for a in range(len(placed)) for b in range(a + 1, len(placed))
                   if abs(placed[a]["y"] - placed[b]["y"]) < 16
                   and abs(placed[a]["x"] - placed[b]["x"]) < 60)
    return dict(points=len(pool), of=p["n"], labels=drawn, label_overlaps=overlaps,
                clipped=clipped, links_skipped=skipped,
                y_decades=round(y_hi - y_lo, 2), year_step=step)


if __name__ == "__main__":
    conn = paperpusher.connect()
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "preview")
    os.makedirs(out, exist_ok=True)
    active = [s_["seed_index"] for s_ in paperpusher.seed_rows(conn)]
    first = active[0] if active else None
    second = active[1] if len(active) > 1 else first
    topics = paperpusher.stored_clusters(conn)
    jobs = [
        ("seed-links.png", dict(theme="light", mode="bucket", top_n=6, bucket=3,
                                highlight_seed=first)),
        ("seed-links-all.png", dict(theme="light", mode="min", highlight_seed=second)),
        ("seed-links-dark.png", dict(theme="dark", mode="bucket", top_n=6, bucket=3,
                                     highlight_seed=first)),
        ("frontier-labels.png", dict(theme="light", mode="min", labels="frontier")),
        ("all-light.png", dict(theme="light", mode="min", labels="cited")),
        ("all-dark.png", dict(theme="dark", mode="min")),
        ("top5-per-quarter.png", dict(theme="light", mode="bucket", top_n=5, bucket=3)),
        ("rate-light.png", dict(theme="light", mode="min", by_rate=True)),
        ("full-range.png", dict(theme="light", mode="min", full_range=True)),
        ("topic.png", dict(theme="light", mode="min",
                           highlight_cluster=topics[0]["id"] if topics else None)),
    ]
    for name, kw in jobs:
        info = render(conn, os.path.join(out, name), **kw)
        print(f"{name:<24} {info}")
