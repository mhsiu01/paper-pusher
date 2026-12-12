"""A scratch database of made-up papers, so tests never touch the real one
and never reach the network."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import paperpusher


def temp_db():
    """An empty database in a throwaway file. Returns (connection, path)."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    return paperpusher.connect(path), path


def paper(pid, title="A paper", year=2020, date="2020-04-15", cites=10,
          abstract="an abstract about things", arxiv=None, doi=None):
    """A record shaped the way the Semantic Scholar endpoints return them."""
    ext = {}
    if arxiv:
        ext["ArXiv"] = arxiv
    if doi:
        ext["DOI"] = doi
    return {
        "paperId": pid, "title": title, "year": year, "publicationDate": date,
        "citationCount": cites, "abstract": abstract, "venue": "A Venue",
        "fieldsOfStudy": ["Computer Science"], "externalIds": ext,
        "openAccessPdf": {"url": f"https://example.invalid/{pid}.pdf"},
    }


def small_graph(conn):
    """One seed, two references, three citing papers, plus one citing paper with
    no citations of its own so the default floor has something to exclude."""
    seed = paper("seed0", "Seed paper", 2021, "2021-06-01", 500, arxiv="2106.00001")
    paperpusher.upsert_paper(conn, seed)
    for i in range(2):
        paperpusher.upsert_paper(conn, paper(f"ref{i}", f"Reference {i}", 2018,
                                        f"2018-0{i+1}-10", 900 + i))
        paperpusher.add_edge(conn, "seed0", f"ref{i}", influential=(i == 0))
    for i in range(3):
        paperpusher.upsert_paper(conn, paper(f"cit{i}", f"Citing paper {i}", 2023,
                                        f"2023-0{i+1}-20", i + 1))
        paperpusher.add_edge(conn, f"cit{i}", "seed0")
    paperpusher.upsert_paper(conn, paper("uncited", "Brand new, nobody has cited it",
                                    2024, "2024-05-05", 0))
    paperpusher.add_edge(conn, "uncited", "seed0")
    paperpusher.record_seed(conn, "seed0", "complete", "complete", "all")
    conn.commit()
    return conn
