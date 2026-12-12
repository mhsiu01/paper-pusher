"""Pulling a seed in. The network is replaced with canned answers, so these
tests describe what the code does with a response, not what the APIs return."""
import os
import unittest
from unittest import mock

import fixtures
from fixtures import paperpusher

RECENT = 5    # pretend one page holds five citing papers


def fake_s2(seed, refs, cites, batch=None, refs_null=False):
    """Stands in for the Semantic Scholar endpoints."""
    def call(path, params=None, post=None, tries=6):
        if path.endswith("/references"):
            return {"data": None if refs_null else
                    [{"citedPaper": r, "isInfluential": False} for r in refs]}
        if path.endswith("/citations"):
            limit = (params or {}).get("limit", RECENT)
            return {"data": [{"citingPaper": c} for c in cites[:limit]]}
        if path == "/paper/batch":
            return batch or []
        return seed
    return call


class Expand(unittest.TestCase):
    def setUp(self):
        self.conn, self.path = fixtures.temp_db()

    def tearDown(self):
        self.conn.close()
        for s in ("", "-wal", "-shm"):
            try: os.unlink(self.path + s)
            except OSError: pass

    def test_a_quiet_paper_is_fetched_in_full(self):
        seed = fixtures.paper("s", "Seed", cites=3, arxiv="2101.00001")
        refs = [fixtures.paper(f"r{i}") for i in range(2)]
        cites = [fixtures.paper(f"c{i}") for i in range(3)]
        with mock.patch.object(paperpusher.net, "s2", fake_s2(seed, refs, cites)):
            info = paperpusher.expand(self.conn, "2101.00001", recent_n=RECENT, log=lambda *a: None)
        self.assertEqual(info["cites_state"], "complete")
        self.assertEqual(info["refs_state"], "complete")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 6)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0], 5)

    def test_links_point_the_right_way(self):
        seed = fixtures.paper("s", cites=1, arxiv="2101.00001")
        with mock.patch.object(paperpusher.net, "s2", fake_s2(
                seed, [fixtures.paper("r0")], [fixtures.paper("c0")])):
            paperpusher.expand(self.conn, "2101.00001", recent_n=RECENT, log=lambda *a: None)
        edges = {(r["src"], r["dst"]) for r in self.conn.execute("SELECT src, dst FROM edges")}
        self.assertIn(("s", "r0"), edges)     # the seed cites its reference
        self.assertIn(("c0", "s"), edges)     # the citing paper cites the seed

    def test_a_withheld_reference_list_is_recorded_not_fatal(self):
        seed = fixtures.paper("s", cites=1, arxiv="2101.00001")
        with mock.patch.object(paperpusher.net, "s2", fake_s2(
                seed, [], [fixtures.paper("c0")], refs_null=True)):
            info = paperpusher.expand(self.conn, "2101.00001", recent_n=RECENT, log=lambda *a: None)
        self.assertEqual(info["refs_state"], "unavailable")

    def test_a_heavily_cited_paper_is_marked_as_a_sample_and_topped_up(self):
        seed = fixtures.paper("s", cites=9999, arxiv="2101.00001")
        cites = [fixtures.paper(f"c{i}") for i in range(RECENT)]
        extra = [fixtures.paper("top1", "A much cited paper", cites=50000)]
        calls = []
        def fake_oa(path, params):
            calls.append(params.get("filter"))
            if params.get("sort"):
                return {"results": [{"id": "https://openalex.org/W1",
                                     "doi": "https://doi.org/10.48550/arXiv.9901.00001",
                                     "ids": {}, "cited_by_count": 50000}]}
            return {"results": [{"id": "https://openalex.org/W9"}]}
        with mock.patch.object(paperpusher.net, "s2", fake_s2(seed, [], cites, batch=extra)), \
             mock.patch.object(paperpusher.net, "oa", fake_oa):
            info = paperpusher.expand(self.conn, "2101.00001", recent_n=RECENT,
                                 top_n=10, log=lambda *a: None)
        self.assertEqual(info["cites_state"], "sampled")
        self.assertIn("top", info["cites_rule"])
        self.assertIn("top1", [r[0] for r in self.conn.execute("SELECT paper_id FROM papers")])
        self.assertTrue(any("cites:W9" in (f or "") for f in calls))

    def test_putting_back_a_removed_seed_costs_no_requests(self):
        seed = fixtures.paper("s", cites=1, arxiv="2101.00001")
        with mock.patch.object(paperpusher.net, "s2", fake_s2(seed, [], [fixtures.paper("c0")])):
            paperpusher.expand(self.conn, "2101.00001", recent_n=RECENT, log=lambda *a: None)
        paperpusher.remove_seed(self.conn, "s")

        def explode(*a, **k):
            raise AssertionError("the network should not be touched")
        with mock.patch.object(paperpusher.net, "s2", explode), mock.patch.object(paperpusher.net, "oa", explode):
            info = paperpusher.expand(self.conn, "2101.00001", log=lambda *a: None)
        self.assertTrue(info.get("restored"))
        self.assertEqual([s["seed_index"] for s in paperpusher.seed_rows(self.conn)], [0])


if __name__ == "__main__":
    unittest.main()
