"""Every route the page uses, and the entry point that starts it."""
import json
import http.client
import http.server
import os
import threading
import unittest
from unittest import mock

import fixtures
from fixtures import paperpusher


class EntryPoint(unittest.TestCase):
    """serve() is what `python3 -m paperpusher serve` actually calls. Testing the
    routes through make_handler() left its body unrun, and a name it used but
    never imported went unnoticed until it was started for real."""

    def test_starting_the_server_runs_without_error(self):
        started = []
        with mock.patch.object(http.server.ThreadingHTTPServer, "serve_forever",
                               lambda self: started.append(True)), \
             mock.patch("builtins.print"):
            paperpusher.serve(0)
        self.assertEqual(started, [True])


class NoUndefinedNames(unittest.TestCase):
    """Catches a whole class of mistake the split could introduce: a function
    using something its module never imported. Only shows up when that line
    runs, which may be rarely."""

    def test_every_module_only_uses_names_it_has(self):
        try:
            from pyflakes.api import check
            from pyflakes.reporter import Reporter
        except ImportError:
            self.skipTest("pyflakes is not installed")
        import io
        pkg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "paperpusher")
        out = io.StringIO()
        for name in sorted(os.listdir(pkg)):
            if name.endswith(".py"):
                path = os.path.join(pkg, name)
                check(open(path).read(), path, Reporter(out, out))
        bad = [l for l in out.getvalue().splitlines() if "undefined name" in l]
        self.assertEqual(bad, [], "\n".join(bad))


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn, cls.path = fixtures.temp_db()
        fixtures.small_graph(cls.conn)
        cls.conn.close()
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), paperpusher.make_handler(cls.path))
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        for s in ("", "-wal", "-shm"):
            try: os.unlink(cls.path + s)
            except OSError: pass

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("GET", path)
        r = c.getresponse()
        return r.status, r.read()

    def post(self, path, body):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
        r = c.getresponse()
        return r.status, r.read()

    def test_the_page_and_its_files_are_served(self):
        for path, kind in (("/", "text/html"), ("/style.css", "text/css"),
                           ("/figures.js", "application/javascript"),
                           ("/plot.js", "application/javascript")):
            status, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertGreater(len(body), 100, path)

    def test_the_graph_comes_back_as_aligned_columns(self):
        status, body = self.get("/api/graph?min=1")
        self.assertEqual(status, 200)
        out = json.loads(body)
        self.assertEqual(len({len(v) for v in out["cols"].values()}), 1)
        self.assertEqual(out["n"], len(out["cols"]["id"]))

    def test_opening_a_paper_does_not_wait_on_the_network(self):
        pid = json.loads(self.get("/api/graph?min=1")[1])["cols"]["id"][0]
        status, body = self.get("/api/paper?id=" + pid)
        self.assertEqual(status, 200)
        self.assertIn("abstract", json.loads(body))

    def test_exports_come_back_as_files(self):
        for fmt, marker in (("csv", "title,year"), ("bibtex", "@article{")):
            status, body = self.get("/api/export?format=" + fmt)
            self.assertEqual(status, 200, fmt)
            self.assertIn(marker, body.decode(), fmt)

    def test_unknown_things_give_404_rather_than_a_crash(self):
        self.assertEqual(self.get("/api/nothing-here")[0], 404)
        self.assertEqual(self.get("/api/paper?id=missing")[0], 404)

    def test_a_broken_request_body_is_refused_politely(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("POST", "/api/expand", "not json", {"Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 400)

    def test_removing_a_seed_over_http_keeps_the_papers(self):
        before = json.loads(self.get("/api/graph?min=0")[1])
        status, body = self.post("/api/seed/remove", {"paper_id": "seed0"})
        self.assertEqual(status, 200)
        after = json.loads(self.get("/api/graph?min=0")[1])
        self.assertEqual(after["seeds"], [])
        self.assertEqual(after["orphans"], before["n"])


if __name__ == "__main__":
    unittest.main()
