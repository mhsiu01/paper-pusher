import unittest
from unittest.mock import patch

import fixtures
from paperpusher import fetch, net, store


def work(i):
    return {"id": f"https://openalex.org/W{i}", "title": f"Test {i}", "publication_year": 2020,
            "referenced_works": [], "cited_by_count": 5, "doi": f"https://doi.org/10.1/{i}"}


class OpenAlex(unittest.TestCase):
    def setUp(self):
        self.db = store.connect(":memory:")
        self.addCleanup(self.db.close)

    def expand(self, ref="W1", limit=1):
        return fetch.expand(self.db, ref, recent_n=limit, log=lambda _: None)

    def test_rate_limit_routes_to_openalex_and_obeys_limit(self):
        seed = dict(work(1), referenced_works=[work(2)["id"]])
        cites = {"results": [work(3), work(4)], "meta": {"count": 5}}
        with patch.object(net, "s2", side_effect=net.RateLimited("busy")) as s2, \
                patch.object(net, "oa", side_effect=[seed, {"results": [work(2)]}, cites]):
            info = self.expand("10.1/1")
            self.assertEqual(s2.call_count, 1)
        self.assertEqual(info["cites_state"], "sampled")
        self.assertFalse(info["warning"])
        detail = store.paper_detail(self.db, work(1)["id"])
        assert detail is not None
        self.assertEqual(detail["references"], [work(2)["id"]])
        self.assertEqual(detail["citers"], [work(3)["id"]])
        self.assertEqual(fetch.fetch_tldr(self.db, work(1)["id"]), {"tldr": None})

    def test_search_then_expand_and_refresh_stay_on_provider(self):
        replies = [{"results": [work(1)]}, work(1), {"results": [], "meta": {"count": 0}},
                   work(1), net.FetchError("unreachable")]
        with patch.object(net, "s2", side_effect=net.RateLimited("busy")) as s2, \
                patch.object(net, "oa", side_effect=replies):
            row, = fetch.search_papers("test")
            self.expand(row["paperId"])
            result = self.expand("10.1/1")
            self.assertEqual(result["cites_state"], "incomplete")
            self.assertTrue(result["warning"])
            self.assertEqual(s2.call_count, 1)

    def test_no_silent_provider_mixing(self):
        fixtures.small_graph(self.db)
        with patch.object(net, "s2", side_effect=net.RateLimited("busy")), patch.object(net, "oa") as oa:
            with self.assertRaisesRegex(net.FetchError, "--db"):
                self.expand("10.1/1")
            oa.assert_not_called()

    def test_top_up_uses_the_same_page_size_without_changing_corpus(self):
        replies = [{"results": [work(i) for i in range(100)]},
                   {"results": [work(100), work(101)]}]
        with patch.object(net, "oa", side_effect=replies) as oa:
            papers = fetch.top_cited_citing("W1", 101)
        self.assertEqual(papers, [work(i) for i in range(101)])
        params = [call.args[1] for call in oa.call_args_list]
        self.assertEqual([(p["page"], p["per-page"]) for p in params], [(1, 100), (2, 100)])
        self.assertTrue(all("corpus" not in p for p in params))

    def test_last_page_has_stable_offsets(self):
        replies = [dict(work(1), cited_by_count=120),
                   {"results": [work(i) for i in range(2, 102)], "meta": {"count": 120}},
                   {"results": [work(i) for i in range(102, 122)], "meta": {"count": 120}}]
        with patch.object(net, "s2", side_effect=AssertionError), patch.object(net, "oa", side_effect=replies) as oa:
            info = self.expand(limit=101)
            self.assertEqual(info["cites_fetched"], 101)
            self.assertEqual(info["cites_state"], "sampled")
            self.assertEqual([c.args[1]["per-page"] for c in oa.call_args_list[1:]], [100, 100])
