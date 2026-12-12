"""The local web server."""
import errno
import gzip
import http.server
import json
import os
import re
import urllib.parse

from . import config, details, paper_figures
from .config import HERE
from .net import FetchError
from .fetch import expand, fetch_tldr, search_papers
from .store import (connect, export_rows, graph_payload, paper_detail,
                    remove_seed, seed_rows, to_bibtex, to_csv)
from .topics import build_clusters
from .snapshot import map_provider


def make_handler(db_path=None):
    db_path = db_path or config.DB_PATH
    # Installed wheels use paperpusher_web; checkout and standalone builds use web.
    folder = "paperpusher_web" if os.path.isdir(os.path.join(HERE, "paperpusher_web")) else "web"
    assets = os.path.join(HERE, folder)

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "paper-pusher/0.1"

        def log_message(self, fmt, *args):
            if os.environ.get("PAPERPUSHER_VERBOSE"):
                super().log_message(fmt, *args)

        def _send(self, body, content_type="application/json", status=200):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, separators=(",", ":")).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(status)
            if len(body) >= 2048 and content_type != "image/png":
                self.send_header("Vary", "Accept-Encoding")
                encodings = self.headers.get("Accept-Encoding", "").lower().split(",")
                if "gzip" in [value.strip() for value in encodings]:
                    body = gzip.compress(body, compresslevel=1)
                    self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _static(self, name, content_type):
            path = os.path.join(assets, name)
            if not os.path.isfile(path):
                return self._send({"error": f"missing {name}"}, status=404)
            with open(path, "rb") as fh:
                self._send(fh.read(), content_type)

        def local_hosts(self):
            port = self.server.server_port
            return {f"127.0.0.1:{port}", f"localhost:{port}"}

        def do_GET(self):
            if self.headers.get("Host") not in self.local_hosts():
                return self._send({"error": "Open the printed loopback address"}, status=403)
            url = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(url.query)
            one = lambda k, d=None: (q.get(k) or [d])[0]
            if url.path in ("/", "/index.html"):
                return self._static("index.html", "text/html; charset=utf-8")
            if url.path in ("/plot.js", "/core.js", "/figures.js"):
                return self._static(url.path.lstrip("/"), "application/javascript")
            if url.path == "/style.css":
                return self._static("style.css", "text/css")
            detail = re.fullmatch(r"/figure-detail/([0-9a-f]{64})\.(svg|png)", url.path)
            if detail:
                try:
                    if detail[2] == "svg":
                        return self._send(paper_figures.vector_detail(detail[1]), "image/svg+xml")
                    return self._send(paper_figures.detail_image(detail[1]), "image/png")
                except FileNotFoundError:
                    return self._send({"error": "Figure source unavailable"}, status=404)
            image = re.fullmatch(r"/figure-image/([0-9a-f]{64}\.png)", url.path)
            if image:
                try:
                    data = (paper_figures.CACHE / image[1]).read_bytes()
                except FileNotFoundError:
                    return self._send({"error": "Figure image unavailable"}, status=404)
                return self._send(data, "image/png")
            conn = connect(db_path)
            try:
                if url.path == "/api/graph":
                    return self._send(graph_payload(conn, int(one("min", "1"))))
                if url.path == "/api/projection":
                    from .projection import project
                    try:
                        return self._send(project(conn, int(one("min", "1"))))
                    except ImportError:
                        return self._send({"error": "Install requirements-projection.txt to use t-SNE."}, status=503)
                    except ValueError as exc:
                        return self._send({"error": str(exc)}, status=422)
                if url.path == "/api/abstract":
                    row = conn.execute("SELECT paper_id, abstract, arxiv_id, doi FROM papers WHERE paper_id=?",
                                       (one("id", ""),)).fetchone()
                    if not row:
                        return self._send({"error": "Unknown paper"}, status=404)
                    abstract = details.lookup_abstract(row)
                    if abstract and not row["abstract"]:
                        with conn:
                            conn.execute("UPDATE papers SET abstract=? WHERE paper_id=? AND COALESCE(abstract,'')=''",
                                         (abstract, row["paper_id"]))
                    return self._send({"abstract": abstract})
                if url.path == "/api/paper":
                    rec = paper_detail(conn, one("id", ""))
                    return self._send(rec or {"error": "unknown paper"},
                                      status=200 if rec else 404)
                if url.path in ("/api/affiliations", "/api/figures"):
                    record = conn.execute(
                        "SELECT paper_id, doi, arxiv_id, pdf_url FROM papers WHERE paper_id=?",
                        (one("id", ""),)).fetchone()
                    if not record:
                        return self._send({"error": "unknown paper"}, status=404)
                    if url.path == "/api/figures":
                        return self._send(paper_figures.discover_v7(json.dumps(list(record))))
                    key = record["paper_id"].rsplit("/", 1)[-1]
                    if not (key.startswith("W") and key[1:].isdigit()):
                        doi = record["doi"]
                        if not doi and record["arxiv_id"]:
                            doi = "10.48550/arXiv." + record["arxiv_id"]
                        key = "https://doi.org/" + doi if doi else None
                    return self._send(details.affiliations(key))
                if url.path == "/api/tldr":
                    try:
                        return self._send(fetch_tldr(conn, one("id", "")))
                    except FetchError as exc:
                        return self._send({"tldr": None, "error": str(exc)})
                if url.path == "/api/topics":
                    # group with the same citation floor the plot is using, so
                    # the sizes in the sidebar add up to what is on screen
                    return self._send(build_clusters(
                        conn, min_citations=int(one("min", "1")),
                        k=int(one("k")) if one("k") else None))
                if url.path == "/api/search":
                    try:
                        return self._send({"results": search_papers(one("q", ""), provider=map_provider(conn))})
                    except FetchError as exc:
                        return self._send({"error": str(exc)}, status=502)
                if url.path == "/api/export":
                    rows = export_rows(conn, int(one("min", "1")))
                    if one("format", "csv") == "bibtex":
                        return self._send(to_bibtex(rows), "text/plain; charset=utf-8")
                    return self._send(to_csv(rows), "text/csv; charset=utf-8")
                return self._send({"error": "not found"}, status=404)
            except Exception as exc:  # keep the server up; show the problem
                return self._send({"error": f"{type(exc).__name__}: {exc}"}, status=500)
            finally:
                conn.close()

        def do_POST(self):
            url = urllib.parse.urlparse(self.path)
            local = self.local_hosts()
            origin = self.headers.get("Origin")
            if self.headers.get("Host") not in local or (origin and origin not in {"http://" + h for h in local}):
                return self._send({"error": "Request must come from the local map"}, status=403)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._send({"error": "Invalid content length"}, status=400)
            if length < 0 or length > 65536:
                return self._send({"error": "Invalid request size"}, status=413)
            if self.headers.get_content_type() != "application/json":
                return self._send({"error": "Expected JSON"}, status=415)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._send({"error": "bad json"}, status=400)
            if not isinstance(payload, dict):
                return self._send({"error": "Expected a JSON object"}, status=400)
            conn = connect(db_path)
            try:
                if url.path == "/api/expand":
                    steps = []
                    info = expand(conn, payload.get("ref", ""), log=steps.append)
                    info["steps"] = steps
                    return self._send(info)
                if url.path == "/api/seed/remove":
                    remove_seed(conn, payload.get("paper_id", ""))
                    return self._send({"ok": True, "seeds": seed_rows(conn)})
                return self._send({"error": "not found"}, status=404)
            except (FetchError, ValueError) as exc:
                return self._send({"error": str(exc)}, status=502)
            except Exception as exc:
                return self._send({"error": f"{type(exc).__name__}: {exc}"}, status=500)
            finally:
                conn.close()

    return Handler


def serve(port=8765, *, db_path=None):
    db_path = db_path or config.DB_PATH
    if not 0 <= port <= 65535:
        raise ValueError("Port must be between 0 and 65535.")
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(db_path))
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise ValueError(f"Port {port} is in use. Run ./paper-pusher serve 0 to use a free port.") from exc
        raise
    with server:
        print(f"Open http://127.0.0.1:{server.server_port}  (database: {db_path})", flush=True)
        print("Press Ctrl-C to stop.", flush=True)
        server.serve_forever()
