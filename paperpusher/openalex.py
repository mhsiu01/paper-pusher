"""OpenAlex graphs use their own IDs and counts, never title-based joins."""
import re
from urllib.parse import quote

from . import net
from .details import openalex_abstract
from .snapshot import Snapshot

FIELDS = ("id,title,publication_date,publication_year,cited_by_count,doi,ids,"
          "primary_location,abstract_inverted_index")
WORK = re.compile(r"(?:https?://openalex\.org/)?(W[0-9]+)", re.I)


def key(ref):
    match = WORK.fullmatch(ref)
    if match:
        return match[1].upper()
    if ref.startswith("ARXIV:"):
        return "https://doi.org/10.48550/arXiv." + re.sub(r"v[0-9]+$", "", ref[6:])
    if ref.startswith("DOI:"):
        return "https://doi.org/" + ref[4:]
    raise net.FetchError("OpenAlex needs a DOI, arXiv ID or OpenAlex work ID.")


def _record(work):
    if not isinstance(work, dict) or not WORK.fullmatch(work.get("id") or ""):
        raise net.FetchError("Missing OpenAlex work ID.")
    doi = (work.get("doi") or "").removeprefix("https://doi.org/")
    aid = (work.get("ids") or {}).get("arxiv")
    if doi.lower().startswith("10.48550/arxiv."):
        aid = doi.split(".", 2)[-1]
    elif aid:
        aid = aid.split("/abs/")[-1]
    location = work.get("primary_location") or {}
    return {"paperId": "https://openalex.org/" + key(work["id"]), "title": work.get("title"),
            "year": work.get("publication_year"), "publicationDate": work.get("publication_date"),
            "citationCount": work.get("cited_by_count"), "abstract": openalex_abstract(work),
            "externalIds": {"DOI": doi or None, "ArXiv": aid},
            "openAccessPdf": {"url": location.get("pdf_url")},
            "venue": (location.get("source") or {}).get("display_name")}


def _results(page):
    if not isinstance(page, dict) or not isinstance(page.get("results"), list):
        raise net.FetchError("OpenAlex returned no result list.")
    return page["results"]


def search(query, limit):
    page = net.oa("/works", {"filter": "title.search:" + query, "per-page": limit,
                             "select": "id,title,publication_year,cited_by_count,doi"})
    return [_record(w) for w in _results(page)]


def _references(snapshot, refs):
    if not isinstance(refs, list) or not all(isinstance(r, str) and WORK.fullmatch(r) for r in refs):
        snapshot.partial("refs", "no valid reference list")
        return
    ids = list(dict.fromkeys(key(r) for r in refs))
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        page = net.oa("/works", {"filter": "openalex:" + "|".join(chunk), "corpus": "all",
                                 "per-page": len(chunk), "select": FIELDS})
        for work in _results(page):
            rec = _record(work)
            if key(rec["paperId"]) in chunk:
                snapshot.add("refs", rec)
    if len(snapshot.refs) < len(ids):
        snapshot.partial("refs", f"resolved {len(snapshot.refs)} of {len(ids)} references")


def citation_pages(sid, maximum, fields, *, all_works=False):
    """Keep page size constant so the final page starts at the right offset."""
    if maximum <= 0:
        return
    size = min(100, maximum)
    params = {"filter": "cites:" + sid, "per-page": size,
              "sort": "cited_by_count:desc", "select": fields}
    if all_works:
        params["corpus"] = "all"
    for offset in range(0, maximum, size):
        page = net.oa("/works", dict(params, page=1 + offset // size))
        batch = _results(page)
        yield batch[:maximum - offset], page.get("meta") or {}
        if len(batch) < size:
            return


def _citations(snapshot, maximum):
    sid = key(snapshot.seed["paperId"])
    for batch, meta in citation_pages(sid, maximum, FIELDS, all_works=True):
        for work in batch:
            snapshot.add("cites", _record(work))
        count = meta.get("count")
        if not isinstance(count, int) or count < 0:
            raise net.FetchError("Missing OpenAlex citation total.")
        snapshot.rule = f"OpenAlex: {len(snapshot.cites)} of {count} by citation count"
        if len(snapshot.cites) >= count:
            return
        if len(snapshot.cites) == maximum:
            snapshot.cites_state = "sampled"
            return
    snapshot.partial("cites", "missing or duplicate citing papers")


def graph(ref, maximum):
    work = net.oa("/works/" + quote(key(ref), safe=":/"), {"select": FIELDS + ",referenced_works"})
    snapshot = Snapshot(_record(work), rule="OpenAlex")
    try:
        _references(snapshot, work.get("referenced_works"))
    except net.FetchError as exc:
        snapshot.partial("refs", exc)
    try:
        _citations(snapshot, maximum)
    except net.FetchError as exc:
        snapshot.partial("cites", exc)
    return snapshot
