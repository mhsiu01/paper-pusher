"""Turning the many ways of naming a paper into one form, and working
out the best date available."""
import re


ARXIV_NEW = re.compile(r"^(\d{2})(\d{2})\.\d{4,5}")

ARXIV_OLD = re.compile(r"^[a-z-]+(?:\.[A-Z]{2})?/(\d{2})(\d{2})\d+")

HEX40 = re.compile(r"^[0-9a-f]{40}$")

PREFIXES = {
    "arxiv": "ARXIV", "doi": "DOI", "corpusid": "CorpusId", "mag": "MAG",
    "acl": "ACL", "pmid": "PMID", "pmcid": "PMCID", "url": "URL",
}


def normalise_ref(ref):
    """Turn whatever was pasted in into a form the API accepts.

    Handles a bare arXiv id, a DOI, an arxiv.org or doi.org link, an explicit
    prefix such as DOI:10.1/x, and a raw 40-character Semantic Scholar id.
    """
    ref = (ref or "").strip()
    if not ref:
        raise ValueError("empty paper reference")
    low = ref.lower()
    if HEX40.match(low):
        return low
    head, _, rest = ref.partition(":")
    if rest and head.lower() in PREFIXES:
        return PREFIXES[head.lower()] + ":" + rest.strip()
    m = re.search(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+)", low)
    if m:
        return "ARXIV:" + re.sub(r"(v\d+)?(\.pdf)?$", "", m.group(1))
    m = re.search(r"doi\.org/(10\.[^\s]+)", low)
    if m:
        return "DOI:" + m.group(1)
    if low.startswith("10."):
        return "DOI:" + ref
    if ARXIV_NEW.match(low) or ARXIV_OLD.match(low):
        return "ARXIV:" + ref
    return ref


def resolve_date(rec):
    """Best available date, plus how precise it is.

    Semantic Scholar leaves publicationDate empty on a meaningful minority of
    records, so fall back to the month encoded in the arXiv id, then the year.
    Storing the precision keeps an approximate position from being drawn as if
    it were exact.
    """
    pub = rec.get("publicationDate")
    if pub and len(pub) >= 10:
        return pub[:10], "day"
    arxiv = (rec.get("externalIds") or {}).get("ArXiv") or ""
    m = ARXIV_NEW.match(arxiv) or ARXIV_OLD.match(arxiv)
    if m:
        yy, mm = int(m.group(1)), int(m.group(2))
        if 1 <= mm <= 12:
            year = 1900 + yy if yy >= 91 else 2000 + yy
            return f"{year:04d}-{mm:02d}-15", "month"
    year = rec.get("year")
    if year:
        return f"{int(year):04d}-07-01", "year"
    return None, None


def to_s2_id(oa_work):
    """OpenAlex work -> a Semantic Scholar id.

    arXiv DOIs (10.48550/arXiv.x) do not resolve as DOIs but do resolve as
    ARXIV ids, which lifted the batch hit rate from 152/197 to 195/197.
    """
    doi = (oa_work.get("doi") or "").replace("https://doi.org/", "")
    ids = oa_work.get("ids") or {}
    arxiv = None
    if "arxiv." in doi.lower():
        arxiv = doi.lower().split("arxiv.")[-1]
    elif ids.get("arxiv"):
        arxiv = ids["arxiv"].rsplit("/", 1)[-1]
    if arxiv:
        return "ARXIV:" + arxiv
    if doi:
        return "DOI:" + doi
    return None
