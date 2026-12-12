"""Exercise the downloaded archive from a fresh home with no tools on PATH."""
import hashlib
import json
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

import pymupdf


def check(archive):
    with tempfile.TemporaryDirectory(prefix="paper pusher smoke ") as folder:
        base = Path(folder)
        with tarfile.open(archive) as tar:
            tar.extractall(base, filter="data")
        exe, = base.glob("*/paper-pusher")
        home = base / "home"
        home.mkdir()
        env = {"HOME": str(home), "PATH": "/nonexistent", "LANG": "en_US.UTF-8",
               "XDG_DATA_HOME": str(home / "data"), "XDG_CACHE_HOME": str(home / "cache")}

        def run(*args, **kwargs):
            return subprocess.run([exe, *args], env=env, cwd=home, text=True,
                                  capture_output=True, timeout=30, **kwargs)

        assert "paper-pusher" in run("--version", check=True).stdout
        assert "usage:" in run("--help", check=True).stdout
        process = subprocess.Popen([exe, "example", "0"], cwd=home, env=env, text=True,
                                   stdout=subprocess.PIPE)
        try:
            line = process.stdout.readline()
            url = re.search(r"http://127\.0\.0\.1:\d+", line).group()
            assert b"paper-pusher" in urlopen(url, timeout=5).read()
            graph = json.load(urlopen(url + "/api/graph", timeout=5))
            assert graph["n"] == 4
            for asset in ("core.js", "plot.js", "figures.js", "style.css"):
                assert urlopen(url + "/" + asset, timeout=5).read()
            projection = json.load(urlopen(url + "/api/projection", timeout=60))
            assert len(projection["points"]) == 4
            assert b"title,year" in urlopen(url + "/api/export", timeout=5).read()
            source = re.search(r"\(database: (.+)\)", line).group(1)
            run("import", source, check=True)
            assert "papers 4" in run("stats", check=True).stdout
            port = url.rsplit(":", 1)[1]
            busy = run("serve", port)
            assert busy.returncode and "serve 0" in busy.stderr
            # Put a synthetic source page and crop record into the package's normal cache.
            cache = (home / "Library/Caches" if sys.platform == "darwin" else home / "cache")
            figures = cache / "paper-pusher/figures"
            figures.mkdir(parents=True, exist_ok=True)
            with pymupdf.open() as doc:
                page = doc.new_page(width=100, height=100)
                page.insert_text((5, 30), "Figure 1")
                pdf = doc.tobytes()
            digest = hashlib.sha256(pdf).hexdigest()
            (figures / (digest + ".pdf")).write_bytes(pdf)
            (figures / (digest + ".json")).write_text(json.dumps([digest, 0, [0, 0, 100, 50]]))
            assert b"<svg" in urlopen(url + "/figure-detail/" + digest + ".svg", timeout=15).read()
            assert urlopen(url + "/figure-detail/" + digest + ".png", timeout=15).read(8) == b"\x89PNG\r\n\x1a\n"
            target = home / "imported map.db"
            run("import", source, "--to", target, check=True)
            env["PAPER_PUSHER_DB"] = str(target)
            assert "papers 4" in run("stats", check=True).stdout
            assert run("import", source, "--to", target).returncode != 0
            with sqlite3.connect(target) as db:
                assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
            assert process.wait(timeout=15) == 0
        # Replace the program folder, then reopen the default map from the new location.
        del env["PAPER_PUSHER_DB"]
        updated = base / "updated download"
        updated.mkdir()
        with tarfile.open(archive) as tar:
            tar.extractall(updated, filter="data")
        exe, = updated.glob("*/paper-pusher")
        assert "papers 4" in run("stats", check=True).stdout
        print(f"Passed standalone archive checks: {archive}")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
