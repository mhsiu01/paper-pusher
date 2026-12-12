#!/usr/bin/env python3
"""Compatibility command: import a single OpenAlex graph into its own map."""
import argparse
import os
from pathlib import Path
import sqlite3
import sys
from contextlib import closing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref", help="arXiv ID, DOI, or OpenAlex work ID")
    parser.add_argument("db", help="map to create or extend")
    parser.add_argument("--paperpusher-dir", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--max-citing", type=int, default=1000)
    parser.add_argument("--mailto")
    args = parser.parse_args()
    if args.max_citing < 1:
        parser.error("--max-citing must be positive")
    if args.mailto:
        os.environ["OPENALEX_MAILTO"] = args.mailto
    sys.path.insert(0, args.paperpusher_dir)
    from paperpusher import net, normalise_ref, openalex, store
    from paperpusher.snapshot import map_provider

    try:
        with closing(store.connect(args.db)) as conn:
            if map_provider(conn) == "s2":
                raise ValueError("Use a separate OpenAlex map.")
            with net.budget(45):
                snapshot = openalex.graph(normalise_ref(args.ref), args.max_citing)
            print("seed:", snapshot.seed["title"], snapshot.seed["paperId"],
                  "citations:", snapshot.seed["citationCount"])
            info = snapshot.save(conn, print)
            return int(bool(info["warning"]))
    except (net.FetchError, OSError, sqlite3.Error, ValueError) as exc:
        print(f"openalex_seed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
