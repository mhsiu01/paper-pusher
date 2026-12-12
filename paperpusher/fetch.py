"""Pulling one seed's references and citing papers into the store."""
import urllib.parse

from .config import PAPER_FIELDS, EDGE_FIELDS, RECENT_N, TOP_N
from . import net, openalex
from .net import FetchError
from .ids import normalise_ref, to_s2_id
from .snapshot import Snapshot, map_provider


def openalex_id_for(seed):
    """Find the seed in OpenAlex so its citing papers can be ranked."""
    ext = seed.get("externalIds") or {}
    candidates = []
    if ext.get("DOI"):
        candidates.append(f"doi:{ext['DOI']}")
    if ext.get("ArXiv"):
        candidates.append(f"doi:10.48550/arXiv.{ext['ArXiv']}")
    for filt in candidates:
        got = net.oa("/works", {"filter": filt, "select": "id", "per-page": 2})
        if len(got.get("results") or []) == 1:
            return got["results"][0]["id"].rsplit("/", 1)[-1]
    # Never infer citation edges from title similarity.
    return None


def top_cited_citing(oa_id, want):
    """The most-cited papers citing oa_id, which Semantic Scholar cannot rank."""
    fields = "id,doi,ids,title,publication_year,cited_by_count"
    pages = openalex.citation_pages(oa_id, want, fields)
    return [work for batch, _ in pages for work in batch]


def s2_batch(ids, fields=PAPER_FIELDS):
    out = []
    for i in range(0, len(ids), 500):
        got = net.s2("/paper/batch", {"fields": fields}, post={"ids": ids[i:i + 500]})
        out += [x for x in (got or []) if x]
    return out


def _page(snapshot, direction, limit):
    endpoint, key = ("references", "citedPaper") if direction == "refs" else ("citations", "citingPaper")
    pid = snapshot.seed["paperId"]
    try:
        got = net.s2(f"/paper/{pid}/{endpoint}", {"fields": EDGE_FIELDS, "limit": limit})
    except FetchError as exc:
        snapshot.partial(direction, exc)
        return
    data = got.get("data") if isinstance(got, dict) else None
    if not isinstance(data, list):
        if direction == "refs" and isinstance(got, dict) and "data" in got and data is None:
            snapshot.refs_state = "unavailable"  # publisher withholding references
        else:
            snapshot.partial(direction, "no usable list returned")
        return
    for item in data[:limit]:
        if not isinstance(item, dict):
            snapshot.partial(direction, "malformed row")
            continue
        snapshot.add(direction, item.get(key), item.get("isInfluential"))
    rows = getattr(snapshot, direction)
    if len(rows) != min(limit, len(data)):
        snapshot.partial(direction, "some records were missing or duplicated")
        return
    count = snapshot.seed.get("citationCount" if direction == "cites" else "referenceCount")
    if got.get("next") is not None or len(data) > limit or (len(data) == limit and (count or 0) > limit):
        setattr(snapshot, direction + "_state", "sampled")
    elif count is not None and len(rows) < count:
        snapshot.partial(direction, f"received {len(rows)} of {count} reported papers")


def _semantic_graph(seed, recent_n, top_n):
    snapshot = Snapshot(seed)
    _page(snapshot, "refs", 1000)
    _page(snapshot, "cites", min(1000, recent_n))
    if snapshot.cites_state == "incomplete":
        snapshot.rule = "retry fetch"
    if snapshot.cites_state != "sampled":
        return snapshot
    initial = len(snapshot.cites)
    snapshot.rule = f"first {initial} from Semantic Scholar"
    if not top_n:
        return snapshot
    try:
        oa_id = openalex_id_for(seed)
        if not oa_id:
            return snapshot
        ranked = top_cited_citing(oa_id, top_n)
        ids = dict.fromkeys(filter(None, map(to_s2_id, ranked)))
        for paper in s2_batch(list(ids)):
            snapshot.add("cites", paper)
        snapshot.rule += f" + top {len(snapshot.cites) - initial} distinct additional by citations"
    except FetchError as exc:
        snapshot.partial("cites", exc)
    return snapshot


def _fetch_graph(ref, provider, recent_n, top_n, log):
    if provider == "openalex" or openalex.WORK.fullmatch(ref):
        if provider == "s2":
            raise FetchError("Use --db to keep OpenAlex separate from Semantic Scholar.")
        return openalex.graph(ref, recent_n)

    try:
        seed = net.s2(f"/paper/{urllib.parse.quote(ref, safe=':/.')}",
                      {"fields": PAPER_FIELDS + ",referenceCount"})
    except net.RateLimited as exc:
        if not ref.startswith(("ARXIV:", "DOI:")):
            raise
        if provider:
            raise FetchError(f"{exc} Use --db to start a separate OpenAlex map.") from exc
        log("Semantic Scholar rate limited; using OpenAlex IDs and citation counts.")
        return openalex.graph(ref, recent_n)
    return _semantic_graph(seed, recent_n, top_n)


def expand(conn, ref, recent_n=RECENT_N, top_n=TOP_N, log=print):
    """Fetch without a write lock, then publish the available graph atomically."""
    ref = normalise_ref(ref)
    known = conn.execute(
        "SELECT s.*, p.title FROM seeds s JOIN papers p ON p.paper_id = s.paper_id "
        "WHERE s.active = 0 AND (s.paper_id = ? OR p.doi = ? COLLATE NOCASE OR p.arxiv_id = ? COLLATE NOCASE)",
        (ref, ref.removeprefix("DOI:"), ref.removeprefix("ARXIV:"))).fetchone()
    if known and "incomplete" not in (known["refs_state"], known["cites_state"]):
        conn.execute("UPDATE seeds SET active = 1 WHERE paper_id = ?", (known["paper_id"],))
        conn.commit()
        log(f"seed: {known['title']!r} was already on file; restored without refetching")
        return {"paper_id": known["paper_id"], "seed_index": known["seed_index"],
                "title": known["title"], "citation_count": None,
                "refs_state": known["refs_state"], "cites_state": known["cites_state"],
                "cites_rule": known["cites_rule"], "restored": True}
    if recent_n < 1:
        raise ValueError("The citing paper limit must be positive.")
    provider = map_provider(conn)
    with net.budget(45):
        snapshot = _fetch_graph(ref, provider, recent_n, top_n, log)
    log(f"seed: {snapshot.seed.get('title')!r} ({snapshot.seed.get('citationCount')} citations)")
    return snapshot.save(conn, log)


def search_papers(query, limit=10, provider=None):
    with net.budget(25):
        if provider == "openalex":
            return openalex.search(query, limit)
        try:
            got = net.s2("/paper/search", {"query": query, "limit": limit,
                          "fields": "paperId,title,year,citationCount,venue,externalIds"})
        except net.RateLimited:
            if provider == "s2":
                raise
            return openalex.search(query, limit)
        return got.get("data") or []


def fetch_tldr(conn, pid):
    """The one-line summary, which the references and citations endpoints reject,
    so it has to be asked for one paper at a time. Kept out of paper_detail so a
    slow or rate-limited lookup never holds up opening a paper."""
    if openalex.WORK.fullmatch(pid):
        return {"tldr": None}
    row = conn.execute("SELECT tldr FROM papers WHERE paper_id=?", (pid,)).fetchone()
    if row is None:
        return {"error": "unknown paper"}
    if row["tldr"] is not None:
        return {"tldr": row["tldr"]}
    got = net.s2(f"/paper/{pid}", {"fields": "tldr"}, tries=2)
    text = (got.get("tldr") or {}).get("text") or ""
    conn.execute("UPDATE papers SET tldr=? WHERE paper_id=?", (text, pid))
    conn.commit()
    return {"tldr": text}
