"""The database: what is kept, and the shapes the page asks for."""
from collections import Counter
import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path

from . import config
from .ids import resolve_date


SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
  paper_id       TEXT PRIMARY KEY,
  title          TEXT,
  abstract       TEXT,
  tldr           TEXT,
  venue          TEXT,
  fields         TEXT,
  pub_date       TEXT,
  date_precision TEXT,
  year           INTEGER,
  citation_count INTEGER,
  arxiv_id       TEXT,
  doi            TEXT,
  pdf_url        TEXT,
  cluster        INTEGER,
  fetched_at     INTEGER
);
CREATE TABLE IF NOT EXISTS edges (
  src            TEXT NOT NULL,
  dst            TEXT NOT NULL,
  is_influential INTEGER DEFAULT 0,
  PRIMARY KEY (src, dst)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS seeds (
  paper_id    TEXT PRIMARY KEY,
  seed_index  INTEGER UNIQUE,
  added_at    INTEGER,
  refs_state  TEXT,
  cites_state TEXT,
  cites_rule  TEXT,
  active      INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
CREATE INDEX IF NOT EXISTS idx_papers_cc ON papers(citation_count);
CREATE INDEX IF NOT EXISTS idx_papers_date ON papers(pub_date);
"""

PAPER_COLS = ("paper_id", "title", "abstract", "venue", "fields", "pub_date",
              "date_precision", "year", "citation_count", "arxiv_id", "doi",
              "pdf_url", "fetched_at")


def connect(path=None):
    path = path or config.DB_PATH
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(seeds)")}
    if "active" not in have:
        conn.execute("ALTER TABLE seeds ADD COLUMN active INTEGER DEFAULT 1")
    have = {r[1] for r in conn.execute("PRAGMA table_info(papers)")}
    if "cluster" not in have:
        conn.execute("ALTER TABLE papers ADD COLUMN cluster INTEGER")
    conn.commit()
    return conn


def upsert_paper(conn, rec):
    pid = rec.get("paperId")
    if not pid:
        return None
    date, precision = resolve_date(rec)
    ext = rec.get("externalIds") or {}
    fields = rec.get("fieldsOfStudy")
    row = {
        "paper_id": pid,
        "title": rec.get("title"),
        "abstract": rec.get("abstract"),
        "venue": rec.get("venue"),
        "fields": json.dumps(fields) if fields else None,
        "pub_date": date,
        "date_precision": precision,
        "year": rec.get("year"),
        "citation_count": rec.get("citationCount"),
        "arxiv_id": ext.get("ArXiv"),
        "doi": ext.get("DOI"),
        "pdf_url": (rec.get("openAccessPdf") or {}).get("url"),
        "fetched_at": int(time.time()),
    }
    # COALESCE keeps a value already on file when this response omits it, so a
    # sparse batch response never erases an abstract fetched earlier.
    updates = ", ".join(f"{c}=COALESCE(excluded.{c}, {c})"
                        for c in PAPER_COLS if c != "paper_id")
    conn.execute(
        f"INSERT INTO papers ({','.join(PAPER_COLS)}) "
        f"VALUES ({','.join('?' for _ in PAPER_COLS)}) "
        f"ON CONFLICT(paper_id) DO UPDATE SET {updates}",
        [row[c] for c in PAPER_COLS])
    return pid


def add_edge(conn, src, dst, influential=None):
    """src cites dst."""
    if not src or not dst or src == dst:
        return
    conn.execute(
        "INSERT INTO edges (src, dst, is_influential) VALUES (?,?,?) "
        "ON CONFLICT(src, dst) DO UPDATE SET "
        "is_influential=MAX(is_influential, excluded.is_influential)",
        (src, dst, 1 if influential else 0))


def record_seed(conn, pid, refs_state, cites_state, cites_rule):
    row = conn.execute("SELECT seed_index FROM seeds WHERE paper_id=?", (pid,)).fetchone()
    if row:
        index = row["seed_index"]
    else:
        # Keep cached indices for restoration. Recycle inactive slots first
        # when the compact 32-bit representation fills, otherwise grow.
        taken = {r[0] for r in conn.execute("SELECT seed_index FROM seeds")}
        index = next(i for i in range(len(taken) + 1) if i not in taken)
        if index >= 32:
            oldest = conn.execute(
                "SELECT paper_id, seed_index FROM seeds WHERE active = 0 "
                "ORDER BY added_at LIMIT 1").fetchone()
            if oldest is not None:
                conn.execute("DELETE FROM seeds WHERE paper_id=?", (oldest["paper_id"],))
                index = oldest["seed_index"]
    conn.execute(
        "INSERT INTO seeds (paper_id, seed_index, added_at, refs_state, cites_state, cites_rule) "
        "VALUES (?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET "
        "refs_state=excluded.refs_state, cites_state=excluded.cites_state, "
        "cites_rule=excluded.cites_rule, active=1",
        (pid, index, int(time.time()), refs_state, cites_state, cites_rule))
    return index


def remove_seed(conn, pid):
    """Mark it inactive rather than deleting it. The papers, the links and the
    record of how completely they were fetched all stay, so putting the seed
    back costs no requests."""
    conn.execute("UPDATE seeds SET active = 0 WHERE paper_id=?", (pid,))
    conn.commit()


def seed_rows(conn):
    rows = conn.execute(
        "SELECT s.paper_id, s.seed_index, s.refs_state, s.cites_state, s.cites_rule, "
        "       p.title, p.citation_count, p.pub_date "
        "FROM seeds s JOIN papers p ON p.paper_id = s.paper_id "
        "WHERE s.active = 1 ORDER BY s.seed_index").fetchall()
    return [dict(r) for r in rows]


def seed_masks(conn):
    """Which seeds each paper connects to, as bit patterns.

    Every link in the store has a seed on one end, because links are only ever
    fetched for seeds. So two bit patterns per paper describe the whole link
    structure, and the browser can highlight a seed's neighbourhood with a bit
    test instead of a server round trip.
    """
    cites, cited_by = {}, {}
    for row in conn.execute(
            "SELECT e.src AS paper, s.seed_index AS i FROM edges e "
            "JOIN seeds s ON e.dst = s.paper_id WHERE s.active = 1"):
        cites[row["paper"]] = cites.get(row["paper"], 0) | (1 << row["i"])
    for row in conn.execute(
            "SELECT e.dst AS paper, s.seed_index AS i FROM edges e "
            "JOIN seeds s ON e.src = s.paper_id WHERE s.active = 1"):
        cited_by[row["paper"]] = cited_by.get(row["paper"], 0) | (1 << row["i"])
    return cites, cited_by


def plot_papers(conn, min_citations=1, *, include_abstract=True):
    """Everything the plot needs about the papers that belong on it.

    "Belongs on it" means: has a usable date, clears the citation floor (or is
    a seed), and is still attached to a live seed. Working it out once here
    keeps the payload and the topic grouping from drifting apart, and doing the
    attachment check against the masks in memory is far cheaper than asking the
    database about it one row at a time.

    Returns (rows, cites, cited_by, seed_ids, orphan_count, undated_count).
    """
    cites, cited_by = seed_masks(conn)
    seed_ids = {r["paper_id"] for r in seed_rows(conn)}
    abstract = ", abstract" if include_abstract else ""
    rows = conn.execute(
        f"SELECT paper_id, title{abstract}, pub_date, date_precision, "
        "       citation_count, cluster, fetched_at "
        "FROM papers WHERE pub_date IS NOT NULL "
        "  AND (citation_count >= ? OR paper_id IN "
        "       (SELECT paper_id FROM seeds WHERE active = 1)) "
        "ORDER BY pub_date", (min_citations,)).fetchall()
    kept, orphans = [], 0
    for r in rows:
        pid = r["paper_id"]
        if pid in seed_ids or cites.get(pid) or cited_by.get(pid):
            kept.append(r)
        else:
            orphans += 1          # its only seed was removed
    undated = 0
    for pid, in conn.execute("SELECT paper_id FROM papers WHERE pub_date IS NULL"):
        if pid in seed_ids or cites.get(pid) or cited_by.get(pid):
            undated += 1          # attached to a live seed, but unplaceable
    return kept, cites, cited_by, seed_ids, orphans, undated


def plot_paper_rows(conn, min_citations=1):
    """Just the rows, for callers that do not need the link masks."""
    return plot_papers(conn, min_citations)[0]


def stored_clusters(conn):
    row = conn.execute("SELECT v FROM settings WHERE k='clusters'").fetchone()
    return json.loads(row["v"]) if row else []


def _membership(ids):
    return hashlib.sha256(json.dumps(sorted(ids)).encode()).hexdigest()


def save_clusters(conn, groups, assignments, members):
    """assignments is a list of (paper_id, group number)."""
    conn.execute("INSERT OR REPLACE INTO settings (k,v) VALUES ('cluster_members',?)",
                 (_membership(members),))
    conn.execute("UPDATE papers SET cluster = NULL")
    conn.executemany("UPDATE papers SET cluster=? WHERE paper_id=?",
                     [(g, pid) for pid, g in assignments])
    conn.execute("INSERT INTO settings (k, v) VALUES ('clusters', ?) "
                 "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (json.dumps(groups),))
    conn.commit()


def _wire_mask(mask):
    # JSON numbers lose large integer bits before JavaScript can decode them.
    return hex(mask) if mask.bit_length() > 32 else mask


def graph_payload(conn, min_citations=1):
    """Columns for the plot, and nothing else.

    Abstracts are over half the bytes on disk and only one is read at a time,
    so they stay in the database and travel on click instead.
    """
    rows, cites, cited_by, seed_ids, orphans, dropped = plot_papers(
        conn, min_citations, include_abstract=False)
    out = {"id": [], "title": [], "date": [], "prec": [], "cites": [],
           "up": [], "down": [], "seed": [], "cluster": [], "fetched_at": []}
    for r in rows:
        pid = r["paper_id"]
        out["id"].append(pid)
        out["title"].append(r["title"] or "(untitled)")
        out["date"].append(r["pub_date"])
        out["fetched_at"].append(r["fetched_at"])
        out["prec"].append({"day": 0, "month": 1, "year": 2}.get(r["date_precision"], 2))
        out["cites"].append(r["citation_count"] or 0)
        out["up"].append(_wire_mask(cited_by.get(pid, 0)))    # a seed cites this paper
        out["down"].append(_wire_mask(cites.get(pid, 0)))     # this paper cites a seed
        out["seed"].append(1 if pid in seed_ids else 0)
        out["cluster"].append(-1 if r["cluster"] is None else r["cluster"])
    # Topic labels describe whatever papers were on file when they were worked
    # out. Change the seeds and they quietly stop matching, so say so rather
    # than show names for a set of papers that is no longer there.
    untopiced = sum(1 for v in out["cluster"] if v < 0)
    groups = stored_clusters(conn)
    stale = False
    if groups:
        counts = Counter(out["cluster"])
        membership = conn.execute("SELECT v FROM settings WHERE k='cluster_members'").fetchone()
        stale = not membership or membership[0] != _membership(out["id"])
        groups = [dict(g, size=counts[g["id"]]) for g in groups if counts[g["id"]]]
    return {"cols": out, "n": len(out["id"]), "min_citations": min_citations,
            "undated": dropped, "orphans": orphans, "seeds": seed_rows(conn),
            "clusters": groups, "topics_stale": stale,
            "untopiced": untopiced}


def paper_detail(conn, pid):
    row = conn.execute("SELECT * FROM papers WHERE paper_id=?", (pid,)).fetchone()
    if not row:
        return None
    rec = dict(row)
    rec["fields"] = json.loads(rec["fields"]) if rec["fields"] else []
    links = conn.execute(
        "SELECT s.paper_id, s.seed_index, p.title, "
        "  EXISTS(SELECT 1 FROM edges WHERE src=? AND dst=s.paper_id) AS this_cites_seed, "
        "  EXISTS(SELECT 1 FROM edges WHERE src=s.paper_id AND dst=?) AS seed_cites_this "
        "FROM seeds s JOIN papers p ON p.paper_id=s.paper_id ORDER BY s.seed_index",
        (pid, pid)).fetchall()
    rec["references"] = [r[0] for r in conn.execute(
        "SELECT dst FROM edges WHERE src=? AND dst<>src", (pid,))]
    rec["citers"] = [r[0] for r in conn.execute(
        "SELECT src FROM edges WHERE dst=? AND dst<>src", (pid,))]
    rec["links"] = [dict(r) for r in links if r["this_cites_seed"] or r["seed_cites_this"]]
    return rec


def export_rows(conn, min_citations=1):
    """The papers on the plot, most cited first.

    Not everything ever fetched: papers kept from a seed you have since removed
    are on file but are not what you are looking at, and should not turn up in
    the reading list you export.
    """
    ids = [r["paper_id"] for r in plot_papers(conn, min_citations, include_abstract=False)[0]]
    rows = []
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        rows += conn.execute(
            "SELECT title, year, pub_date, citation_count, venue, doi, arxiv_id "
            "FROM papers WHERE paper_id IN (%s)" % ",".join("?" * len(chunk)),
            chunk).fetchall()
    rows.sort(key=lambda r: -(r["citation_count"] or 0))
    return rows


def to_csv(rows):
    import csv, io
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["title", "year", "date", "citations", "venue", "doi", "arxiv"])
    for r in rows:
        writer.writerow([r["title"], r["year"], r["pub_date"], r["citation_count"],
                         r["venue"], r["doi"], r["arxiv_id"]])
    return buf.getvalue()


def to_bibtex(rows):
    out = []
    seen = set()
    for i, r in enumerate(rows):
        base = re.sub(r"[^A-Za-z0-9]", "", (r["title"] or "ref").split(" ")[0])[:20] or "ref"
        key = f"{base}{r['year'] or ''}"
        while key in seen:
            key += "a"
        seen.add(key)
        body = [f"  title = {{{r['title'] or ''}}}"]
        if r["year"]:
            body.append(f"  year = {{{r['year']}}}")
        if r["venue"]:
            body.append(f"  journal = {{{r['venue']}}}")
        if r["doi"]:
            body.append(f"  doi = {{{r['doi']}}}")
        if r["arxiv_id"]:
            body.append(f"  eprint = {{{r['arxiv_id']}}}")
        out.append("@article{" + key + ",\n" + ",\n".join(body) + "\n}")
    return "\n\n".join(out)
