import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import fixtures
from paperpusher import fetch, net, store
from paperpusher.maps import create_example, import_map


class ReleaseTests(unittest.TestCase):
    def test_import_includes_live_wal_and_never_replaces_a_map(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "live.db"
            target = Path(folder) / "saved.db"
            with closing(store.connect(source)) as db:
                fixtures.small_graph(db)
                self.assertTrue(Path(str(source) + "-wal").is_file())
                import_map(source, target)
            with closing(store.connect(target)) as saved:
                self.assertEqual(len(store.seed_rows(saved)), 1)
            with self.assertRaises(ValueError):
                import_map(source, target)

    def test_invalid_import_leaves_destination_free(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = (Path(folder) / name for name in ("bad.db", "new.db"))
            source.write_bytes(b"not a database")
            with self.assertRaises(sqlite3.Error):
                import_map(source, target)
            self.assertFalse(target.exists())

    def test_partial_fetch_can_be_retried(self):
        with closing(store.connect(":memory:")) as db:
            responses = [fixtures.paper("seed", cites=0), {"data": [{"citedPaper": fixtures.paper("ref")}]},
                         net.FetchError("Rate limit")]
            with patch.object(net, "s2", side_effect=responses):
                result = fetch.expand(db, "seed", log=lambda *_: None)
            self.assertIn("Rate limit", result["warning"])
            self.assertEqual(result["cites_state"], "incomplete")
            responses = [fixtures.paper("seed", cites=0), {"data": [{"citedPaper": fixtures.paper("ref")}]},
                         {"data": []}]
            with patch.object(net, "s2", side_effect=responses):
                fetch.expand(db, "seed", log=lambda *_: None)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM edges").fetchone()[0], 1)
            self.assertEqual(store.seed_rows(db)[0]["cites_state"], "complete")

    def test_offline_example_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.db"
            create_example(path)
            create_example(path)
            with closing(store.connect(path)) as db:
                self.assertEqual(store.graph_payload(db, 1)["n"], 4)
