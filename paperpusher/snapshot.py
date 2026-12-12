"""Stage a single provider response before opening a SQLite write transaction."""
from dataclasses import dataclass, field

from .net import FetchError
from .store import add_edge, record_seed, upsert_paper


def map_provider(conn):
    # Include inactive seeds: their data and identifiers are still on file.
    kinds = {"openalex" if row[0].startswith("https://openalex.org/") else "s2"
             for row in conn.execute("SELECT paper_id FROM seeds")}
    if len(kinds) > 1:
        raise FetchError("This map has mixed provider IDs. Use --db to start a separate map.")
    return next(iter(kinds), None)


@dataclass
class Snapshot:
    seed: dict
    refs: dict = field(default_factory=dict)
    cites: dict = field(default_factory=dict)
    refs_state: str = "complete"
    cites_state: str = "complete"
    rule: str = "all"
    warnings: list = field(default_factory=list)

    def __post_init__(self):
        if not isinstance(self.seed, dict) or not self.seed.get("paperId"):
            raise FetchError("The service returned no paper ID.")

    def partial(self, direction, reason):
        setattr(self, direction + "_state", "incomplete")
        self.warnings.append(f"{direction}: {reason}")

    def add(self, direction, paper, influential=False):
        pid = paper.get("paperId") if isinstance(paper, dict) else None
        if not pid or pid == self.seed["paperId"]:
            self.partial(direction, "invalid or missing paper ID")
            return
        rows = getattr(self, direction)
        if pid not in rows or influential:
            rows[pid] = (paper, influential)

    def save(self, conn, log):
        with conn:
            pid = self.seed["paperId"]
            upsert_paper(conn, self.seed)
            # A sample or interrupted response cannot establish that an old link disappeared.
            provider = "openalex" if pid.startswith("https://openalex.org/") else "s2"
            if map_provider(conn) not in (None, provider):
                raise FetchError("Provider mismatch. Use --db to start a separate map.")
            if self.refs_state == "complete":
                conn.execute("DELETE FROM edges WHERE src=?", (pid,))
            if self.cites_state == "complete":
                conn.execute("DELETE FROM edges WHERE dst=?", (pid,))
            for direction, rows in (("refs", self.refs), ("cites", self.cites)):
                for other, (paper, influential) in rows.items():
                    upsert_paper(conn, paper)
                    src, dst = (pid, other) if direction == "refs" else (other, pid)
                    add_edge(conn, src, dst, influential)
            index = record_seed(conn, pid, self.refs_state, self.cites_state, self.rule)
        warning = " ".join(dict.fromkeys(self.warnings))
        log(f"  references: {len(self.refs)} ({self.refs_state})")
        log(f"  citing papers: {len(self.cites)} ({self.cites_state}; {self.rule})")
        if warning:
            log(f"Saved the available papers. {warning} Repeat add to retry.")
        return {"warning": warning, "paper_id": pid, "seed_index": index,
                "title": self.seed.get("title"), "citation_count": self.seed.get("citationCount"),
                "refs_state": self.refs_state, "cites_state": self.cites_state,
                "refs_fetched": len(self.refs), "cites_fetched": len(self.cites),
                "cites_rule": self.rule}
