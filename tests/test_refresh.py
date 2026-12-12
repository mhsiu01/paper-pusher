"""Offline regression cases for partial and repeated provider requests."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fixtures
from paperpusher import cli, fetch, net, store


class Refresh(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "scratch.db")
        self.db = store.connect(self.path)
        self.addCleanup(self.db.close)
        self.seed = fixtures.paper("s", cites=1)

    def expand(self, refs, cites):
        with patch.object(net, "s2", side_effect=[self.seed, refs, cites]):
            return fetch.expand(self.db, "s", log=lambda _: None)

    def edges(self):
        return set(map(tuple, self.db.execute("SELECT src,dst FROM edges")))

    def test_no_title_guess(self):
        with patch.object(net, "oa", return_value={"results": [{"id": "W1", "title": "Other"}]}):
            self.assertIsNone(fetch.openalex_id_for(self.seed))

    def test_refresh_replaces_only_complete_directions(self):
        self.expand({"data": [{"citedPaper": fixtures.paper("r")}]},
                    {"data": [{"citingPaper": fixtures.paper("c")}]})
        self.expand({"data": []}, net.FetchError("busy"))
        self.assertEqual(self.edges(), {("c", "s")})
        self.expand({"data": []}, {"data": [{"citingPaper": fixtures.paper("d")}], "next": 1})
        self.assertEqual(self.edges(), {("c", "s"), ("d", "s")})
        self.expand({"data": []}, {"data": [{"citingPaper": fixtures.paper("e")}]})
        self.assertEqual(self.edges(), {("e", "s")})

    def test_null_page_is_partial_even_without_http_error(self):
        replies = [self.seed, {"data": [{"citedPaper": fixtures.paper("r")}]}, {"data": None}]
        with patch.object(net, "s2", side_effect=replies), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["--db", self.path, "add", "s"]), 1)
        self.assertTrue(err.getvalue())
        self.assertEqual(self.edges(), {("s", "r")})

    def test_missing_rows_not_counted_complete(self):
        for page in ({"data": []}, {"data": [{"citingPaper": None}]}, {"data": [{}]}):
            info = self.expand({"data": []}, page)
            self.assertEqual(info["cites_state"], "incomplete")
            self.assertTrue(info["warning"])

    def test_network_does_not_hold_sqlite_write_lock(self):
        def call(path, params):
            with contextlib.closing(store.connect(self.path)) as other, other:
                other.execute("PRAGMA busy_timeout=10")
                other.execute("INSERT OR REPLACE INTO settings VALUES ('other','ok')")
            return {"data": []} if path.endswith(("/references", "/citations")) else self.seed
        with patch.object(net, "s2", call):
            fetch.expand(self.db, "s", log=lambda _: None)

    def test_duplicate_top_ups_are_not_counted_twice(self):
        self.seed.update(citationCount=20, externalIds={"DOI": "10.1/test"})
        citer = fixtures.paper("c")
        with patch.object(net, "s2", side_effect=[self.seed, {"data": []},
                {"data": [{"citingPaper": citer}], "next": 1}, [citer]]), \
                patch.object(net, "oa", side_effect=[{"results": [{"id": "W9"}]},
                                                      {"results": [{"doi": "10.1/c"}]}]):
            info = fetch.expand(self.db, "s", log=lambda _: None)
        self.assertNotIn("+ top 1", info["cites_rule"])
        self.assertEqual(self.edges(), {("c", "s")})
