"""The database layer: what gets kept, what gets shown, what gets hidden."""
import os
import unittest

import fixtures
from fixtures import paperpusher


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.conn, self.path = fixtures.temp_db()

    def tearDown(self):
        self.conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.unlink(self.path + suffix)
            except OSError:
                pass


class Upsert(StoreCase):
    def test_a_later_sparse_record_does_not_erase_what_is_known(self):
        paperpusher.upsert_paper(self.conn, fixtures.paper("p", abstract="the full text"))
        paperpusher.upsert_paper(self.conn, {"paperId": "p", "citationCount": 99})
        row = self.conn.execute("SELECT abstract, citation_count FROM papers").fetchone()
        self.assertEqual(row["abstract"], "the full text")
        self.assertEqual(row["citation_count"], 99)

    def test_a_record_with_no_id_is_ignored(self):
        self.assertIsNone(paperpusher.upsert_paper(self.conn, {"title": "nameless"}))


class Edges(StoreCase):
    def test_the_same_link_twice_is_stored_once(self):
        paperpusher.add_edge(self.conn, "a", "b")
        paperpusher.add_edge(self.conn, "a", "b")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0], 1)

    def test_being_influential_once_is_remembered(self):
        paperpusher.add_edge(self.conn, "a", "b", influential=False)
        paperpusher.add_edge(self.conn, "a", "b", influential=True)
        self.assertEqual(
            self.conn.execute("SELECT is_influential FROM edges").fetchone()[0], 1)

    def test_a_paper_cannot_cite_itself(self):
        paperpusher.add_edge(self.conn, "a", "a")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0], 0)


class Seeds(StoreCase):
    def test_slots_are_handed_out_from_the_bottom_and_reused(self):
        for name in "abc":
            paperpusher.upsert_paper(self.conn, fixtures.paper(name))
            paperpusher.record_seed(self.conn, name, "complete", "complete", "all")
        self.assertEqual([s["seed_index"] for s in paperpusher.seed_rows(self.conn)], [0, 1, 2])
        paperpusher.remove_seed(self.conn, "b")
        paperpusher.upsert_paper(self.conn, fixtures.paper("d"))
        self.assertEqual(paperpusher.record_seed(self.conn, "d", "complete", "complete", "all"), 3)

    def test_removing_keeps_the_papers_and_the_record(self):
        fixtures.small_graph(self.conn)
        paperpusher.remove_seed(self.conn, "seed0")
        self.assertEqual(paperpusher.seed_rows(self.conn), [])
        self.assertEqual(
            self.conn.execute("SELECT active, cites_state FROM seeds").fetchone()["active"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 7)

    def test_large_seed_masks_are_lossless_on_the_wire(self):
        for i in range(65):
            paperpusher.upsert_paper(self.conn, fixtures.paper(f"p{i}"))
            paperpusher.record_seed(self.conn, f"p{i}", "complete", "complete", "all")
        paperpusher.add_edge(self.conn, "p1", "p64")
        paperpusher.add_edge(self.conn, "p1", "p0")
        cols = paperpusher.graph_payload(self.conn)["cols"]
        self.assertEqual(cols["down"][cols["id"].index("p1")], hex((1 << 64) | 1))

    def test_only_active_seeds_light_up_papers(self):
        fixtures.small_graph(self.conn)
        cites, cited_by = paperpusher.seed_masks(self.conn)
        self.assertEqual(cited_by["ref0"], 1)
        self.assertEqual(cites["cit0"], 1)
        paperpusher.remove_seed(self.conn, "seed0")
        self.assertEqual(paperpusher.seed_masks(self.conn), ({}, {}))


class Payload(StoreCase):
    def test_every_column_is_the_same_length(self):
        fixtures.small_graph(self.conn)
        cols = paperpusher.graph_payload(self.conn, 1)["cols"]
        self.assertEqual(len({len(v) for v in cols.values()}), 1)

    def test_papers_with_no_date_are_left_out_and_counted(self):
        fixtures.small_graph(self.conn)
        paperpusher.upsert_paper(self.conn, {"paperId": "nodate", "title": "No date",
                                        "citationCount": 50})
        paperpusher.add_edge(self.conn, "nodate", "seed0")
        out = paperpusher.graph_payload(self.conn, 1)
        self.assertNotIn("nodate", out["cols"]["id"])
        self.assertEqual(out["undated"], 1)

    def test_the_undated_count_ignores_papers_off_the_plot(self):
        fixtures.small_graph(self.conn)
        paperpusher.upsert_paper(self.conn, {"paperId": "nodate", "title": "No date",
                                        "citationCount": 50})
        paperpusher.add_edge(self.conn, "nodate", "seed0")
        paperpusher.remove_seed(self.conn, "seed0")
        # its seed is gone, so it is not something the plot is leaving out
        self.assertEqual(paperpusher.graph_payload(self.conn, 1)["undated"], 0)

    def test_seeds_stay_visible_however_high_the_floor(self):
        fixtures.small_graph(self.conn)
        out = paperpusher.graph_payload(self.conn, 10_000)
        self.assertEqual(out["cols"]["id"], ["seed0"])

    def test_the_floor_hides_uncited_papers(self):
        fixtures.small_graph(self.conn)
        self.assertNotIn("uncited", paperpusher.graph_payload(self.conn, 1)["cols"]["id"])
        self.assertIn("uncited", paperpusher.graph_payload(self.conn, 0)["cols"]["id"])

    def test_papers_left_over_from_a_removed_seed_are_held_back(self):
        fixtures.small_graph(self.conn)
        paperpusher.remove_seed(self.conn, "seed0")
        out = paperpusher.graph_payload(self.conn, 1)
        self.assertEqual(out["n"], 0)
        self.assertEqual(out["orphans"], 6)

    def test_nothing_on_the_plot_is_unconnected_to_a_seed(self):
        fixtures.small_graph(self.conn)
        cols = paperpusher.graph_payload(self.conn, 1)["cols"]
        for i in range(len(cols["id"])):
            self.assertTrue(cols["seed"][i] or cols["up"][i] or cols["down"][i])

    def test_direction_bits_say_which_way_the_citation_goes(self):
        fixtures.small_graph(self.conn)
        cols = paperpusher.graph_payload(self.conn, 1)["cols"]
        at = {pid: i for i, pid in enumerate(cols["id"])}
        self.assertTrue(cols["up"][at["ref0"]])      # the seed cites it
        self.assertFalse(cols["down"][at["ref0"]])
        self.assertTrue(cols["down"][at["cit0"]])    # it cites the seed
        self.assertFalse(cols["up"][at["cit0"]])


class SlotRecycling(StoreCase):
    def test_adding_and_removing_many_seeds_does_not_wedge_the_tool(self):
        # someone exploring tries a seed, drops it, tries another, 32 times over
        for i in range(32):
            paperpusher.upsert_paper(self.conn, fixtures.paper(f"p{i}"))
            paperpusher.record_seed(self.conn, f"p{i}", "complete", "complete", "all")
            paperpusher.remove_seed(self.conn, f"p{i}")
        self.assertEqual(paperpusher.seed_rows(self.conn), [])
        paperpusher.upsert_paper(self.conn, fixtures.paper("next"))
        index = paperpusher.record_seed(self.conn, "next", "complete", "complete", "all")
        self.assertIn(index, range(32))
        self.assertEqual(len(paperpusher.seed_rows(self.conn)), 1)

    def test_the_slot_taken_back_is_the_one_removed_longest_ago(self):
        for i in range(32):
            paperpusher.upsert_paper(self.conn, fixtures.paper(f"p{i}"))
            paperpusher.record_seed(self.conn, f"p{i}", "complete", "complete", "all")
            self.conn.execute("UPDATE seeds SET added_at=? WHERE paper_id=?", (1000 + i, f"p{i}"))
            paperpusher.remove_seed(self.conn, f"p{i}")
        paperpusher.upsert_paper(self.conn, fixtures.paper("next"))
        paperpusher.record_seed(self.conn, "next", "complete", "complete", "all")
        gone = self.conn.execute("SELECT COUNT(*) FROM seeds WHERE paper_id='p0'").fetchone()[0]
        self.assertEqual(gone, 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM seeds WHERE paper_id='p31'").fetchone()[0], 1)

    def test_a_full_map_can_grow_without_reassigning_other_seeds(self):
        for i in range(33):
            paperpusher.upsert_paper(self.conn, fixtures.paper(f"p{i}"))
            index = paperpusher.record_seed(self.conn, f"p{i}", "complete", "complete", "all")
            self.assertEqual(index, i)
        self.assertEqual(len(paperpusher.seed_rows(self.conn)), 33)


class Export(StoreCase):
    def test_it_exports_the_plot_not_the_whole_database(self):
        fixtures.small_graph(self.conn)
        on_plot = paperpusher.graph_payload(self.conn, 1)["n"]
        paperpusher.remove_seed(self.conn, "seed0")
        paperpusher.upsert_paper(self.conn, fixtures.paper("other", "A second seed",
                                                      2022, "2022-01-01", 40))
        paperpusher.upsert_paper(self.conn, fixtures.paper("friend", "Cites the second",
                                                      2023, "2023-01-01", 7))
        paperpusher.add_edge(self.conn, "friend", "other")
        paperpusher.record_seed(self.conn, "other", "complete", "complete", "all")
        rows = paperpusher.export_rows(self.conn, 1)
        titles = {r["title"] for r in rows}
        self.assertEqual(len(rows), paperpusher.graph_payload(self.conn, 1)["n"])
        self.assertNotIn("Reference 0", titles)        # belonged to the removed seed
        self.assertIn("A second seed", titles)
        self.assertLess(len(rows), on_plot + 2)

    def test_it_comes_back_most_cited_first(self):
        fixtures.small_graph(self.conn)
        counts = [r["citation_count"] for r in paperpusher.export_rows(self.conn, 1)]
        self.assertEqual(counts, sorted(counts, reverse=True))


    def test_csv_has_a_header_and_one_line_per_paper(self):
        fixtures.small_graph(self.conn)
        text = paperpusher.to_csv(paperpusher.export_rows(self.conn, 1))
        lines = [l for l in text.splitlines() if l.strip()]
        self.assertTrue(lines[0].startswith("title,year,date,citations"))
        self.assertEqual(len(lines) - 1, 6)   # 7 papers, the uncited one is below the floor

    def test_bibtex_keys_are_unique(self):
        for i in range(3):
            paperpusher.upsert_paper(self.conn, fixtures.paper(f"p{i}", title="Same Title"))
        text = paperpusher.to_bibtex(paperpusher.export_rows(self.conn, 1))
        keys = [l.split("{", 1)[1].rstrip(",") for l in text.splitlines()
                if l.startswith("@article{")]
        self.assertEqual(len(keys), len(set(keys)))


if __name__ == "__main__":
    unittest.main()
