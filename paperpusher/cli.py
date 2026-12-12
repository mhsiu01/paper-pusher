"""The command line."""
import argparse
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from . import config
from .maps import create_example, import_map
from .net import FetchError
from .fetch import expand, search_papers
from .store import connect, export_rows, remove_seed, seed_rows, to_bibtex, to_csv
from .server import serve
from .snapshot import map_provider


def stats(conn):
    papers, dated, nonzero, absent = conn.execute("""
        SELECT COUNT(*), COUNT(pub_date), COUNT(*) FILTER (WHERE citation_count >= 1),
               COUNT(*) - COUNT(abstract) FROM papers
    """).fetchone()
    edges = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
    print(f"papers {papers}   links {edges}")
    print(f"  with a usable date   {dated}")
    print(f"  with 1+ citations    {nonzero}")
    print(f"  without an abstract  {absent}")
    for s in seed_rows(conn):
        print(f"  seed [{s['seed_index']}] {s['citation_count'] or 0:>7} cites  "
              f"refs={s['refs_state']:<12} cites={s['cites_state']} ({s['cites_rule']})  "
              f"{(s['title'] or '')[:54]}  id={s['paper_id']}")


def positive_int(value):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive integer")
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def parser():
    root = argparse.ArgumentParser(prog="paper-pusher", description="Build and explore a local citation map.")
    root.add_argument("--version", action="version", version=f"%(prog)s {config.VERSION}")
    root.add_argument("--db", metavar="PATH", help="use this SQLite map instead of the default map")
    commands = root.add_subparsers(dest="command")
    add = commands.add_parser("add", help="add papers by DOI, link or ID")
    add.add_argument("ref", nargs="+", help="paper DOI, link or ID")
    add.add_argument("--max-citing", type=positive_int, metavar="N", help="fetch at most N citing papers per seed (skip top-up)")
    commands.add_parser("search", help="search for papers by title").add_argument("words", nargs="+")
    commands.add_parser("stats", help="show saved papers, citations and seed IDs")
    commands.add_parser("topics", help="group saved papers by topic")
    remove = commands.add_parser("remove", help="remove a seed from the map")
    remove.add_argument("seed", help="seed index shown by stats, or exact paper ID")
    export = commands.add_parser("export", help="write the current map's reading list to standard output")
    export.add_argument("--format", choices=("csv", "bibtex"), default="csv", help="output format (default: csv)")
    export.add_argument("--min", type=int, default=1, metavar="INT", help="minimum citations for non-seed papers (default: 1)")
    for name, help_text in (("serve", "open your local map in a browser using the printed address"),
                            ("example", "explore a temporary offline example")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("port", nargs="?", default=8765, type=int, help="use 0 for a free port")
    importer = commands.add_parser("import", help="copy an existing SQLite map to a new file")
    importer.add_argument("source", type=Path)
    importer.add_argument("--to", help="destination (default: your map, or --db PATH)")
    return root


def add_papers(conn, args):
    incomplete = False
    options = {} if args.max_citing is None else {"recent_n": args.max_citing, "top_n": 0}
    for ref in args.ref:
        result = expand(conn, ref, **options)
        if result.get("warning"):
            print(f"paper-pusher: {result['warning']}", file=sys.stderr)
            incomplete = True
        if any(result.get(key) == "incomplete" for key in ("refs_state", "cites_state")):
            incomplete = True
    stats(conn)
    return int(incomplete)


def deactivate_seed(conn, seed):
    seeds = seed_rows(conn)
    match = next((s for s in seeds if s["paper_id"] == seed), None)
    if match is None and seed.isdecimal():
        match = next((s for s in seeds if s["seed_index"] == int(seed)), None)
    if match is None:
        raise ValueError(f"No active seed matches {seed!r}. Use stats to list seeds.")
    remove_seed(conn, match["paper_id"])
    print(f"Removed seed [{match['seed_index']}] {match['paper_id']}")


def export_map(conn, args):
    rows = export_rows(conn, args.min)
    text = to_csv(rows) if args.format == "csv" else to_bibtex(rows)
    if text:
        print(text, end="" if text.endswith("\n") else "\n")


def show_topics(conn):
    from .topics import build_clusters

    out = build_clusters(conn)
    print(out.get("note") or f"{out['assigned']} papers in {len(out['clusters'])} topics")
    for group in out["clusters"]:
        print(f"  {group['size']:>4}  {group['label']}")


def search(words, db_path):
    provider = None
    if Path(db_path).is_file():
        with closing(connect(db_path)) as conn:
            provider = map_provider(conn)
    rows = search_papers(" ".join(words), provider=provider)
    for row in rows:
        print(f"{row.get('citationCount') or 0:>7}  {row.get('year') or 'unknown'}  {row.get('title')}  {row.get('paperId')}")
    if not rows:
        print("No papers found.")


def run_command(args, db_path):
    if args.command == "example":
        with tempfile.TemporaryDirectory(prefix="paper-pusher-example-") as directory:
            path = str(Path(directory) / "example.sqlite3")
            create_example(path)
            serve(args.port, db_path=path)
        return 0

    if args.command == "import":
        target = args.to if args.to is not None else db_path
        import_map(args.source, target)
        print(f"Imported map into {target}")
        return 0

    if args.command == "search":
        search(args.words, db_path)
        return 0

    if args.command in ("serve", None):
        with closing(connect(db_path)):
            pass  # Fail before printing a URL if the map cannot be opened.
        serve(getattr(args, "port", 8765), db_path=db_path)
        return 0

    with closing(connect(db_path)) as conn:
        if args.command == "add":
            return add_papers(conn, args)
        if args.command == "stats":
            stats(conn)
        elif args.command == "remove":
            deactivate_seed(conn, args.seed)
        elif args.command == "export":
            export_map(conn, args)
        elif args.command == "topics":
            show_topics(conn)
    return 0


def main(argv=None):
    args = parser().parse_args(argv)
    db_path = str(Path(args.db).expanduser()) if args.db is not None else config.DB_PATH
    try:
        return run_command(args, db_path)
    except KeyboardInterrupt:
        return 0 if args.command in ("serve", "example", None) else 130
    except (FetchError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"paper-pusher: {exc}", file=sys.stderr)
        return 1
