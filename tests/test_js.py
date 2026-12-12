"""The plot's arithmetic, run in a real JavaScript engine.

web/core.js holds the parts with no document or canvas in them, so they can be
exercised here. Skipped if the engine is not installed, since it is a
development tool and the application itself needs nothing.
"""
import json
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(os.path.dirname(HERE), "web", "core.js")

try:
    from py_mini_racer import MiniRacer
except ImportError:                                  # pragma: no cover
    MiniRacer = None


@unittest.skipIf(MiniRacer is None, "py-mini-racer is not installed")
class JsCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = MiniRacer()
        cls.js.eval(open(CORE).read())

    def call(self, expr):
        return json.loads(self.js.eval("JSON.stringify(%s)" % expr))


class Frontier(JsCase):
    def test_nothing_newer_is_also_more_cited(self):
        # (time, citations); the staircase is 2020/100, 2022/50, 2024/10
        pts = [{"t": 2020, "v": 100}, {"t": 2021, "v": 30}, {"t": 2022, "v": 50},
               {"t": 2023, "v": 5}, {"t": 2024, "v": 10}]
        got = self.call("PaperPusherCore.frontier(%s)" % json.dumps(pts))
        self.assertEqual(got, [4, 2, 0])          # newest first

    def test_the_newest_paper_is_always_on_it(self):
        pts = [{"t": 1, "v": 999}, {"t": 2, "v": 0}]
        self.assertIn(1, self.call("PaperPusherCore.frontier(%s)" % json.dumps(pts)))

    def test_the_most_cited_paper_is_always_on_it(self):
        pts = [{"t": 1, "v": 999}, {"t": 2, "v": 0}, {"t": 3, "v": 1}]
        self.assertIn(0, self.call("PaperPusherCore.frontier(%s)" % json.dumps(pts)))

    def test_a_paper_beaten_on_both_counts_is_left_off(self):
        pts = [{"t": 2, "v": 10}, {"t": 1, "v": 5}]
        self.assertEqual(self.call("PaperPusherCore.frontier(%s)" % json.dumps(pts)), [0])

    def test_ties_on_the_same_day_keep_only_the_more_cited(self):
        pts = [{"t": 5, "v": 3}, {"t": 5, "v": 9}]
        self.assertEqual(self.call("PaperPusherCore.frontier(%s)" % json.dumps(pts)), [1])

    def test_an_empty_collection_gives_an_empty_frontier(self):
        self.assertEqual(self.call("PaperPusherCore.frontier([])"), [])


class Labels(JsCase):
    BOX = {"x": 0, "y": 0, "w": 500, "h": 400}

    def place(self, items, **opts):
        return self.call("PaperPusherCore.placeLabels(%s, %s, %s)"
                         % (json.dumps(items), json.dumps(self.BOX), json.dumps(opts)))

    def item(self, ref, x, y, w=100, h=16, priority=0):
        return {"ref": ref, "x": x, "y": y, "w": w, "h": h, "priority": priority}

    def test_labels_never_end_up_on_top_of_each_other(self):
        items = [self.item(i, 50, 100 + i * 3, priority=-i) for i in range(10)]
        out = self.place(items)
        for a in range(len(out)):
            for b in range(a + 1, len(out)):
                dx = abs(out[a]["x"] - out[b]["x"])
                dy = abs(out[a]["y"] - out[b]["y"])
                self.assertTrue(dy >= 16 or dx >= 100,
                                f"{out[a]} and {out[b]} overlap")

    def test_crowded_labels_are_nudged_and_say_so(self):
        items = [self.item(0, 50, 100, priority=2), self.item(1, 50, 103, priority=1)]
        out = self.place(items)
        self.assertEqual(len(out), 2)
        self.assertFalse(out[0]["shifted"])
        self.assertTrue(out[1]["shifted"])
        self.assertEqual(out[1]["anchorY"], 103)   # still knows where its dot is

    def test_the_most_important_label_is_placed_where_it_wants_to_be(self):
        items = [self.item(0, 50, 100, priority=0), self.item(1, 50, 100, priority=9)]
        out = self.place(items)
        self.assertEqual(out[0]["ref"], 1)
        self.assertFalse(out[0]["shifted"])

    def test_a_label_with_no_room_on_the_right_goes_on_the_left(self):
        out = self.place([self.item(0, 480, 100, w=100)])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["side"], "left")
        self.assertLess(out[0]["x"], 480)

    def test_a_label_with_room_on_neither_side_is_dropped(self):
        out = self.place([self.item(0, 250, 100, w=600)])
        self.assertEqual(out, [])

    def test_the_right_is_preferred_when_there_is_room(self):
        out = self.place([self.item(0, 100, 100, w=50)])
        self.assertEqual(out[0]["side"], "right")

    def test_no_more_than_the_limit_are_drawn(self):
        items = [self.item(i, 50, 20 * i, priority=-i) for i in range(30)]
        self.assertLessEqual(len(self.place(items, limit=5)), 5)

    def test_labels_stay_inside_the_plot(self):
        items = [self.item(i, 50, 10 + i * 4, priority=-i) for i in range(12)]
        for out in self.place(items):
            self.assertGreaterEqual(out["y"] - 8, self.BOX["y"])
            self.assertLessEqual(out["y"] + 8, self.BOX["y"] + self.BOX["h"])


class Highlight(JsCase):
    COLS = {"id": ["s0", "a", "b", "c"], "seed": [1, 0, 0, 0],
            "up": [0, 1, 0, 0], "down": [0, 0, 1, 0], "cluster": [0, 1, 1, 2]}
    SEEDS = {"s0": 0}

    def set_for(self, kind, ident):
        return sorted(self.call(
            "Array.from(PaperPusherCore.highlightSet(%s, %s, %s, %s))"
            % (json.dumps(kind), json.dumps(ident),
               json.dumps(self.COLS), json.dumps(self.SEEDS))))

    def test_large_masks_do_not_wrap_to_seed_zero(self):
        self.COLS = dict(self.COLS, up=[0, hex(1 << 64), 0, 0])
        self.assertEqual(self.set_for("seed", 64), [1])
        self.assertEqual(self.set_for("seed", 0), [0, 2])

    def test_a_seed_lights_itself_and_both_directions(self):
        self.assertEqual(self.set_for("seed", 0), [0, 1, 2])

    def test_a_paper_attached_to_nothing_stays_dark(self):
        self.assertNotIn(3, self.set_for("seed", 0))

    def test_a_topic_lights_its_own_papers(self):
        self.assertEqual(self.set_for("cluster", 1), [1, 2])

    def test_no_selection_means_everything_is_lit(self):
        self.assertIsNone(self.call(
            "PaperPusherCore.highlightSet(null, null, %s, %s)"
            % (json.dumps(self.COLS), json.dumps(self.SEEDS))))


class FilterModes(JsCase):
    def narrow(self, mode, pool, ctx_js):
        return self.call("PaperPusherCore.MODES.%s(%s, %s)" % (mode, json.dumps(pool), ctx_js))

    def test_showing_everything_above_the_floor_changes_nothing(self):
        self.assertEqual(self.narrow("min", [0, 1, 2], "{}"), [0, 1, 2])

    def test_a_percentage_keeps_the_top_slice(self):
        ctx = "{pct: 50, value: (i) => i, isSeed: () => false}"
        self.assertEqual(sorted(self.narrow("pct", [0, 1, 2, 3], ctx)), [2, 3])

    def test_seeds_survive_every_mode(self):
        ctx = "{pct: 1, value: (i) => i, isSeed: (i) => i === 0}"
        self.assertIn(0, self.narrow("pct", [0, 1, 2, 3], ctx))

    def test_top_per_period_keeps_the_best_of_each(self):
        ctx = ("{topN: 1, value: (i) => i, isSeed: () => false, "
               " bucketOf: (i) => i < 2 ? 'a' : 'b'}")
        self.assertEqual(sorted(self.narrow("bucket", [0, 1, 2, 3], ctx)), [1, 3])

    def test_the_frontier_mode_keeps_the_staircase(self):
        ctx = "{time: (i) => i, value: (i) => [100, 30, 50, 5, 10][i], isSeed: () => false}"
        self.assertEqual(sorted(self.narrow("frontier", [0, 1, 2, 3, 4], ctx)), [0, 2, 4])


if __name__ == "__main__":
    unittest.main()
