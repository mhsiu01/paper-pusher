"""Grouping papers by subject, and naming the groups."""
import os
import unittest

import fixtures
from fixtures import paperpusher
from paperpusher import topics


class Stemming(unittest.TestCase):
    def test_singular_and_plural_land_on_the_same_word(self):
        for a, b in [("embedding", "embeddings"), ("question", "questions"),
                     ("video", "videos"), ("policy", "policies")]:
            self.assertEqual(topics.stem(a), topics.stem(b), f"{a}/{b}")

    def test_short_words_are_left_alone(self):
        self.assertEqual(topics.stem("bias"), "bias")

    def test_it_does_not_keep_changing_when_applied_again(self):
        for w in ["embeddings", "representations", "classifications", "running"]:
            self.assertEqual(topics.stem(topics.stem(w)), topics.stem(w), w)


class Tokenizing(unittest.TestCase):
    def test_scaffolding_words_are_dropped(self):
        got = topics.tokenize("We propose a novel method that shows results")
        self.assertEqual([t for t in got if " " not in t], [])

    def test_two_word_phrases_are_produced(self):
        got = topics.tokenize("world action models")
        self.assertIn("world action", got)

    def test_a_word_is_not_paired_with_itself(self):
        self.assertNotIn("world world", topics.tokenize("world world models"))


class Grouping(unittest.TestCase):
    def setUp(self):
        self.conn, self.path = fixtures.temp_db()

    def tearDown(self):
        self.conn.close()
        for s in ("", "-wal", "-shm"):
            try: os.unlink(self.path + s)
            except OSError: pass

    def _corpus(self):
        """Three obviously different subjects, with academic padding on every
        paper so the naming has something to resist."""
        padding = ("We propose a novel approach. Experiments show our method "
                   "achieves significant improvements over strong baselines by "
                   "several percentage points on standard datasets. ")
        subjects = {
            "robot": "robot manipulation grasping gripper trajectory robot manipulation",
            "trans": "machine translation multilingual sentence alignment corpus translation",
            "prot":  "protein folding residue amino acids sequence protein folding",
        }
        extras = ["simulation", "benchmark suite", "latency", "annotation",
                  "throughput", "calibration"]
        paperpusher.upsert_paper(self.conn, fixtures.paper("s", "Seed", 2020, "2020-01-01", 99))
        paperpusher.record_seed(self.conn, "s", "complete", "complete", "all")
        for tag, words in subjects.items():
            for i in range(12):
                pid = f"{tag}{i}"
                tail = extras[i % len(extras)]
                paperpusher.upsert_paper(self.conn, fixtures.paper(
                    pid, title=f"{words} {tail}", cites=5 + i,
                    abstract=f"{padding}{words} {tail}"))
                paperpusher.add_edge(self.conn, pid, "s")
        self.conn.commit()

    def test_it_finds_the_subjects_that_are_there(self):
        self._corpus()
        out = topics.build_clusters(self.conn, k=3)
        self.assertEqual(out["assigned"], 36)   # the seed itself has too little text
        self.assertEqual(len(out["clusters"]), 3)
        joined = " ".join(c["label"] for c in out["clusters"])
        for word in ("robot", "translation", "protein"):
            self.assertIn(word, joined, joined)

    def test_group_sizes_add_up_to_the_papers_on_the_plot(self):
        self._corpus()
        out = topics.build_clusters(self.conn, k=3)
        self.assertEqual(sum(c["size"] for c in out["clusters"]), out["assigned"])

    def test_topic_counts_track_the_filtered_papers(self):
        self._corpus()
        topics.build_clusters(self.conn, k=3)
        self.assertFalse(paperpusher.graph_payload(self.conn)["topics_stale"])
        graph = paperpusher.graph_payload(self.conn, 14)
        self.assertTrue(graph["topics_stale"])
        self.assertEqual(sum(c["size"] for c in graph["clusters"]), 9)

    def test_academic_padding_does_not_become_a_name(self):
        self._corpus()
        joined = " ".join(c["label"] for c in topics.build_clusters(self.conn, k=3)["clusters"])
        for filler in ("baselines", "percentage", "novel", "significant", "datasets"):
            self.assertNotIn(filler, joined, joined)

    def test_a_name_is_not_reused_for_a_second_group(self):
        self._corpus()
        names = [w for c in topics.build_clusters(self.conn, k=3)["clusters"]
                 for w in c["label"].split(", ")]
        self.assertEqual(len(names), len(set(names)), names)

    def test_the_same_papers_always_group_the_same_way(self):
        self._corpus()
        first = topics.build_clusters(self.conn, k=3)["clusters"]
        second = topics.build_clusters(self.conn, k=3)["clusters"]
        self.assertEqual([c["label"] for c in first], [c["label"] for c in second])

    def test_too_few_papers_says_so_instead_of_inventing_groups(self):
        paperpusher.upsert_paper(self.conn, fixtures.paper("s", cites=5))
        paperpusher.record_seed(self.conn, "s", "complete", "complete", "all")
        out = topics.build_clusters(self.conn)
        self.assertEqual(out["clusters"], [])
        self.assertIn("note", out)

    def test_papers_left_over_from_a_removed_seed_are_not_grouped(self):
        self._corpus()
        before = topics.build_clusters(self.conn, k=3)["assigned"]
        paperpusher.remove_seed(self.conn, "s")
        after = topics.build_clusters(self.conn, k=3)
        self.assertLess(after["assigned"], before)


if __name__ == "__main__":
    unittest.main()
