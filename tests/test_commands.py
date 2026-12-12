import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from paperpusher import config
from paperpusher.cli import main
from paperpusher.store import add_edge, connect, record_seed, upsert_paper


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "map.sqlite3")
        with contextlib.closing(connect(self.db)) as conn, conn:
            upsert_paper(conn, {"paperId": "seed-id", "title": "Seed paper", "year": 2020, "citationCount": 0})
            upsert_paper(conn, {"paperId": "citer-id", "title": "Citing paper", "year": 2021, "citationCount": 5})
            add_edge(conn, "citer-id", "seed-id")
            record_seed(conn, "seed-id", "complete", "complete", "all")

    def run_command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main(["--db", self.db, *args])
        return status, out.getvalue(), err.getvalue()

    def test_stats_lists_seed_id(self):
        status, out, _ = self.run_command("stats")
        self.assertEqual(status, 0)
        self.assertIn("seed-id", out)
        self.assertIn("[0]", out)

    def test_export_csv_and_bibtex(self):
        status, out, _ = self.run_command("export", "--format", "csv", "--min", "3")
        self.assertEqual(status, 0)
        self.assertIn("title,year,date,citations", out)
        self.assertIn("Citing paper", out)
        self.assertIn("Seed paper", out)
        status, out, _ = self.run_command("export", "--format", "bibtex")
        self.assertEqual(status, 0)
        self.assertIn("@article{", out)
        self.assertIn("Citing paper", out)

    def test_remove_by_index_and_exact_id(self):
        for selector in ("0", "seed-id"):
            with self.subTest(selector=selector):
                with contextlib.closing(connect(self.db)) as conn:
                    conn.execute("UPDATE seeds SET active=1")
                    conn.commit()
                status, _, _ = self.run_command("remove", selector)
                self.assertEqual(status, 0)
                with contextlib.closing(connect(self.db)) as conn:
                    self.assertEqual(conn.execute("SELECT active FROM seeds WHERE paper_id='seed-id'").fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 2)

    def test_remove_missing_fails(self):
        status, _, err = self.run_command("remove", "missing")
        self.assertEqual(status, 1)
        self.assertIn("missing", err)

    def test_add_limit_and_warning(self):
        with patch("paperpusher.cli.expand", return_value={"warning": "incomplete"}) as expand:
            status, _, err = self.run_command("add", "some-id", "--max-citing", "10")
        self.assertEqual(status, 1)
        self.assertIn("incomplete", err)
        self.assertEqual(expand.call_args.kwargs, {"recent_n": 10, "top_n": 0})

    def test_add_uses_provider_defaults_without_limit(self):
        with patch("paperpusher.cli.expand", return_value={}) as expand:
            status, _, _ = self.run_command("add", "some-id")
        self.assertEqual(status, 0)
        self.assertEqual(expand.call_args.kwargs, {})

    def test_positive_limit_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                main(["add", "some-id", "--max-citing", "0"])
        self.assertEqual(raised.exception.code, 2)

    def test_server_gets_its_own_map_without_changing_the_default(self):
        default = config.DB_PATH
        with patch("paperpusher.cli.serve", side_effect=lambda *a, **kw: self.assertEqual(config.DB_PATH, default)) as serve:
            self.assertEqual(self.run_command("serve", "0")[0], 0)
        serve.assert_called_once_with(0, db_path=self.db)

    def test_db_setting_is_restored(self):
        original = config.DB_PATH
        self.run_command("stats")
        self.assertEqual(config.DB_PATH, original)


if __name__ == "__main__":
    unittest.main()
