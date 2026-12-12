"""Find paper figures through exact identifiers and captioned PDF pages."""
import hashlib
import json
import os
import re
import tempfile
from .config import CACHE_DIR
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from . import details, net

CACHE = CACHE_DIR / "figures"
HOSTS = {"arxiv.org", "aclanthology.org", "openaccess.thecvf.com", "openreview.net",
         "proceedings.mlr.press", "proceedings.neurips.cc", "papers.nips.cc",
         "papers.neurips.cc", "www.jmlr.org", "jmlr.org", "aclanthology.coli.uni-saarland.de"}
ARXIV = r"(?:[a-z-]+(?:\.[a-z]+)?/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?"
# Accept appendix and supplementary labels, including A.1 and S2.
CAPTION = re.compile(
    r"^\s*(?:Supplementary\s+)?Fig(?:ure|\.)?\s*"
    r"([A-Z]{0,2}\.?\d+(?:\.\d+)*[a-z]?)\s*([|:．.\u2014\u2013-])(?=\s|[A-Z]|$)\s*", re.I)


def caption_key(item):
    match = CAPTION.match(item["caption"])
    return match[1].upper() if match else None


def caption_blocks(page):
    # A PDF block can begin with chart labels or contain two captions. Strong
    # delimiters can start a caption mid-block. A mid-paragraph "Figure 3."
    # is more likely to be a reference, so accept periods only at block start.
    for block in page.get_text("dict", flags=19)["blocks"]:
        lines = block.get("lines", [])
        texts = ["".join(span["text"] for span in line["spans"]).strip() for line in lines]
        starts = []
        for i, text in enumerate(texts):
            match = CAPTION.match(text)
            if match and (i == 0 or match[2] not in (".", "．")):
                starts.append(i)
        for j, i in enumerate(starts):
            end = starts[j+1] if j+1 < len(starts) else len(lines)
            yield (*lines[i]["bbox"], " ".join(texts[i:end]))


def reconcile(pdf_items, html_items):
    # A PDF crop preserves all panels of a numbered figure, even when the
    # HTML contains only the raster panel of a mixed raster/vector figure.
    keys = {caption_key(item) for item in pdf_items}
    urls = {item["url"] for item in pdf_items}
    return pdf_items + [item for item in html_items if item["url"] not in urls
                        and (not caption_key(item) or caption_key(item) not in keys)]


def allowed(url):
    parts = urlsplit(url or "")
    return parts.scheme == "https" and parts.hostname in HOSTS and not parts.username and parts.port in (None, 443)


class PDFRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, url):
        if not allowed(url):
            raise ValueError("Unsupported PDF redirect")
        return super().redirect_request(req, fp, code, msg, headers, url)


def cache_file(path, data):
    with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as out:
        out.write(data)
    os.replace(out.name, path)


def detail_image(name):
    """Rasterize a single crop from its original PDF when the viewer needs it."""
    import pymupdf as pdf
    target = CACHE / (name + ".detail.png")
    if not target.exists():
        digest, page_number, bounds = json.loads((CACHE / (name + ".json")).read_text())
        with pdf.open(CACHE / (digest + ".pdf")) as doc:
            crop = pdf.Rect(bounds)
            scale = 4096 / max(crop.width, crop.height)
            image = doc[page_number].get_pixmap(matrix=pdf.Matrix(scale, scale), clip=crop)
            cache_file(target, image.tobytes("png"))
    return target.read_bytes()


def vector_detail(name):
    """Keep PDF paths and glyphs sharp at any viewer zoom."""
    import pymupdf as pdf
    target = CACHE / (name + ".svg")
    if not target.exists():
        digest, number, bounds = json.loads((CACHE / (name + ".json")).read_text())
        with pdf.open(CACHE / (digest + ".pdf")) as source, pdf.open() as clipped:
            rect = pdf.Rect(bounds)
            page = clipped.new_page(width=rect.width, height=rect.height)
            page.show_pdf_page(page.rect, source, number, clip=rect)
            cache_file(target, page.get_svg_image(text_as_path=True).encode())
    return target.read_bytes()


def figure_region(page, caption, blocks, graphics):
    import pymupdf as pdf
    x0, y0, x1, y1 = caption[:4]
    mid = page.rect.width / 2
    # A short centered caption can belong to a full-width chart.
    if x1 < mid:
        col = pdf.Rect(0, 0, mid, page.rect.height)
    elif x0 > mid:
        col = pdf.Rect(mid, 0, page.rect.width, page.rect.height)
    else:
        col = page.rect
    relevant = [r for r in graphics if r.width > 12 and r.height > 8
                and r.intersects(col) and r.height < page.rect.height * .92]
    column_blocks = [b for b in blocks if b[0] < col.x1-12 and b[2] > col.x0+12]
    # Body paragraphs and earlier captions bound the figure. Short chart
    # annotations often contain dozens of words packed into one PDF block.
    prose = [b for b in column_blocks if CAPTION.match(b[4]) or
             (len(b[4].split()) >= 24 and b[3]-b[1] >= 2*(y1-y0)
              and (b[3]-b[1])/max(1,len(b[4].splitlines())) >= 0.75*(y1-y0))]
    top = max((b[3] for b in prose if b[3] <= y0), default=0)
    above = [r for r in relevant if r.y0 < y0-6 and r.y1 > top+8
             and r.y1 <= y0 + max(36, 2*(y1-y0))]
    if above and y0-max(r.y1 for r in above) < 90:
        prose_end = top
        top = max(top, min(r.y0 for r in above)-20)
        # Keep nearby axis labels inside the crop, excluding running headers.
        for b in column_blocks:
            if b[3] <= top and top-b[3] < 8 and b[1] > max(40, prose_end):
                top = min(top, b[1])
        return pdf.Rect(max(0, min(col.x0, min(r.x0 for r in above))-8), top,
                        min(page.rect.x1,max(col.x1,max(r.x1 for r in above))+8), y0)
    caption_end = max((b[3] for b in column_blocks if b[1] <= y0+1 and
                       b[3] >= y1-1 and CAPTION.match(b[4])), default=y1)
    below = [r for r in relevant if caption_end-3 <= r.y0 <= caption_end+30]
    if below:
        bottom = max(r.y1 for r in below)
        return pdf.Rect(col.x0, caption_end, col.x1, min(page.rect.y1, bottom+12))
    # For text-only diagrams, locate the contiguous text immediately above
    # the caption. A gap or body paragraph ends the region.
    start = y0
    for b in sorted(column_blocks, key=lambda b: -b[3]):
        if b[3] > y0 or b[1] < top:
            continue
        if start-b[3] > 30:
            break
        start = min(start, b[1])
    if y0-start > 8:
        return pdf.Rect(col.x0, max(top,start-3), col.x1, y0)
    return None


def trim_pdf_border(page, crop):
    """Remove exterior near-white rows and columns in original page coordinates."""
    import pymupdf as pdf
    scale = min(3, 1800 / max(crop.width, crop.height))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=crop,
                          colorspace=pdf.csRGB, alpha=False)
    samples = pix.samples
    white = bytes(range(253, 256))
    left, right, top, bottom = pix.width, 0, pix.height, 0
    for y in range(pix.height):
        row = samples[y * pix.stride:(y + 1) * pix.stride]
        ink = row.lstrip(white)
        if not ink:
            continue
        left = min(left, (len(row) - len(ink)) // 3)
        right = max(right, (len(row.rstrip(white)) + 2) // 3)
        top = min(top, y)
        bottom = y + 1
    if right <= left or bottom <= top:
        return crop
    xpad = max(3, round(0.012 * (right-left)))
    ypad = max(2, round(0.008 * (bottom-top)))
    bounds = pdf.Rect((pix.x + left-xpad)/scale, (pix.y + top-ypad)/scale,
                      (pix.x + right+xpad)/scale, (pix.y + bottom+ypad)/scale)
    trimmed = crop & bounds
    # Retain 5% of the whitespace previously removed from each edge.
    return pdf.Rect(*(inner + 0.05 * (outer - inner)
                      for inner, outer in zip(trimmed, crop)))


def pdf_figures(url):
    import pymupdf as pdf
    with build_opener(PDFRedirect()).open(url, timeout=15) as response:
        data = response.read(48 * 1024 * 1024 + 1)
    if len(data) > 48 * 1024 * 1024 or b"%PDF-" not in data[:1024]:
        return []
    digest = hashlib.sha256(data).hexdigest()
    CACHE.mkdir(parents=True, exist_ok=True)
    source = CACHE / (digest + ".pdf")
    if not source.exists():
        cache_file(source, data)
    items = []
    with pdf.open(stream=data, filetype="pdf") as doc:
        for page in doc:
            blocks = sorted(page.get_text("blocks"), key=lambda b: (b[1], b[0]))
            captions = list(caption_blocks(page))
            if not captions:
                continue
            # Both raster images and vector paths count as illustrations.
            graphics = [pdf.Rect(img["bbox"]) for img in page.get_image_info()]
            graphics.extend(page.cluster_drawings())
            for b in captions:
                caption = b[4]
                crop = figure_region(page, b, blocks, graphics)
                # Preserve access to an ambiguous figure's page as an explicit
                # fallback, without presenting a whole page as an isolated crop.
                context = crop is None
                if context:
                    crop = page.rect
                name = hashlib.sha256(f"{digest}:{page.number}:{b[:4]}:region4".encode()).hexdigest() + ".png"
                target = CACHE / name
                metadata = target.with_suffix(".json")
                if not (target.exists() and metadata.exists()):
                    crop = trim_pdf_border(page, crop)
                    scale = min(2, 1500/max(crop.width, crop.height))
                    png = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=crop).tobytes("png")
                    cache_file(target, png)
                    cache_file(metadata, json.dumps([digest, page.number, list(crop)]).encode())
                crop_id = target.stem
                if context:
                    caption += f" (PDF page {page.number+1} shown.)"
                items.append({"url": "/figure-image/" + name, "caption": caption,
                              "detail_url": "/figure-detail/" + crop_id + ".svg",
                              "raster_url": "/figure-detail/" + crop_id + ".png"})
    return items


def arxiv_from(value):
    m = re.search(r"(?:arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)(" + ARXIV + ")", value or "", re.I)
    return m.group(1) if m else None


@details.cached_metadata
def discover_v7(key):
    pid, doi, aid, url = json.loads(key)
    aid = aid or arxiv_from(doi) or arxiv_from(url)
    urls = [url] if url and allowed(url) else []
    if not aid and doi and doi.lower().startswith("10.18653/v1/"):
        slug = doi.split("/")[-1]
        # Older anthology identifiers use an uppercase volume letter.
        if re.fullmatch(r"[a-zA-Z]\d\d-\d+", slug):
            slug = slug.upper()
        urls.append("https://aclanthology.org/" + quote(slug) + ".pdf")
    if not aid and not urls:
        work = pid.rsplit("/", 1)[-1]
        if re.fullmatch(r"W\d+", work):
            try:
                locations = net.oa("/works/" + work, {"select": "locations"}).get("locations") or []
            except net.FetchError:
                if not doi:
                    raise
                locations = []
            for loc in locations:
                aid = aid or arxiv_from(loc.get("landing_page_url")) or arxiv_from(loc.get("pdf_url"))
                if loc.get("pdf_url") and allowed(loc["pdf_url"]):
                    urls.append(loc["pdf_url"])
        if not aid and not urls and (doi or re.fullmatch("[a-f0-9]{40}", pid)):
            rec = net.s2("/paper/" + quote("DOI:" + doi if doi else pid, safe=":/"),
                         {"fields":"externalIds,openAccessPdf"}, tries=1)
            aid = (rec.get("externalIds") or {}).get("ArXiv")
            pdf_url = (rec.get("openAccessPdf") or {}).get("url")
            if pdf_url and allowed(pdf_url):
                urls.append(pdf_url)
    html_items = []
    if aid and re.fullmatch(ARXIV, aid, re.I):
        try:
            html_items = details.figures(aid)
        except (URLError, TimeoutError):
            pass
        urls.insert(0, "https://arxiv.org/pdf/" + aid)
    for candidate in dict.fromkeys(urls):
        try:
            items = pdf_figures(candidate)
        except (URLError, TimeoutError, ValueError, RuntimeError):
            continue
        if items:
            return reconcile(items, html_items)
    return html_items
