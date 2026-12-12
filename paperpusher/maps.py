"""Copy an existing map and create the separate offline example."""
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .store import add_edge, connect, record_seed, upsert_paper


def import_map(source, target):
    source = Path(source).expanduser().resolve(strict=True)
    target = Path(target).expanduser()
    if target.exists():
        raise ValueError(f"{target} already exists. Choose a new file with --to.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        snapshot = Path(directory) / "map.sqlite3"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old:
            with closing(sqlite3.connect(snapshot)) as copy:
                old.backup(copy)
                for query in ("SELECT paper_id, title, citation_count FROM papers",
                              "SELECT src, dst FROM edges", "SELECT paper_id, seed_index FROM seeds"):
                    copy.execute(query + " LIMIT 0")
                if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("The source map failed its database integrity check.")
                copy.execute("PRAGMA journal_mode=DELETE")
        # Run the same migrations as the application and check all columns it uses.
        with closing(connect(":memory:")) as schema, closing(connect(snapshot)) as migrated:
            for table in ("papers", "edges", "seeds", "settings"):
                expected = {row[1] for row in schema.execute(f"PRAGMA table_info({table})")}
                present = {row[1] for row in migrated.execute(f"PRAGMA table_info({table})")}
                if not expected <= present:
                    raise ValueError(f"The source map has an unsupported {table} table.")
            migrated.execute("PRAGMA journal_mode=DELETE")
        # A same-filesystem link publishes the complete copy without replacing another map.
        os.link(snapshot, target)


def create_example(path):
    titles = ["Mapping a wetland", "A survey of wetland birds",
              "Estimating rainfall from river flow", "Measuring water quality"]
    with closing(connect(path)) as conn, conn:
        if conn.execute("SELECT 1 FROM papers LIMIT 1").fetchone():
            return
        for i, title in enumerate(titles):
            pid = f"example-{i}"
            upsert_paper(conn, {"paperId": pid, "title": title, "citationCount": 15 - 3*i,
                                "year": 2020 + i, "abstract": f"Fictional example. {title}."})
            if i:
                add_edge(conn, pid, "example-0")
        record_seed(conn, "example-0", "complete", "complete", "example")
        conn.execute("UPDATE papers SET tldr = ''")
