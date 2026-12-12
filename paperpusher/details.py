"""Paper-specific metadata, fetched when the detail panel opens."""
import json
import re
import sqlite3
import time
from contextlib import closing
from .config import CACHE_DIR
from functools import lru_cache, wraps
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import urlopen
from urllib.error import HTTPError

from .net import oa


def openalex_abstract(work):
    words = sorted((position, word)
                   for word, positions in (work.get("abstract_inverted_index") or {}).items()
                   for position in positions)
    return " ".join(word for _, word in words) or None


class AbstractMeta(HTMLParser):
    text = None

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            values = dict(attrs)
            if values.get("property") == "og:description":
                self.text = " ".join((values.get("content") or "").split())


def lookup_abstract(record):
    if record["abstract"]:
        return record["abstract"]
    # arXiv abstracts are available even for many works with no OpenAlex abstract.
    aid = record["arxiv_id"]
    if aid and re.fullmatch(r"(?:[a-zA-Z.-]+/)?[0-9.]+(?:v[0-9]+)?", aid):
        try:
            with urlopen("https://arxiv.org/abs/" + aid, timeout=8) as response:
                parser = AbstractMeta()
                parser.feed(response.read(2000000).decode("utf-8", errors="replace"))
                if parser.text:
                    return parser.text
        except HTTPError as exc:
            if exc.code != 404:
                raise
    key = record["paper_id"].rsplit("/", 1)[-1]
    if not re.fullmatch(r"W\d+", key):
        if not record["doi"]:
            return None
        key = "https://doi.org/" + record["doi"]
    return openalex_abstract(oa("/works/" + quote(key, safe="/:"), {"select":"abstract_inverted_index"}))


def cached_metadata(fetch):
    """Share successful provider responses across sessions for one week."""
    @wraps(fetch)
    @lru_cache(maxsize=256)
    def lookup(key):
        if not key:
            return []
        path = CACHE_DIR / "paper-metadata.sqlite3"
        cache_key = fetch.__name__ + ":" + key
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path, timeout=0.1)) as db:
                db.execute("CREATE TABLE IF NOT EXISTS metadata "
                           "(key TEXT PRIMARY KEY, expires INTEGER, payload TEXT)")
                row = db.execute("SELECT payload FROM metadata WHERE key=? AND expires>?",
                                 (cache_key, time.time())).fetchone()
                if row:
                    return json.loads(row[0])
        except (OSError, sqlite3.Error, ValueError):
            pass
        value = fetch(key)
        if value:
            try:
                with closing(sqlite3.connect(path, timeout=0.1)) as db, db:
                    db.execute("DELETE FROM metadata WHERE expires<=?", (time.time(),))
                    db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?, ?)",
                               (cache_key, time.time() + 7 * 86400, json.dumps(value)))
            except sqlite3.Error:
                pass
        return value
    return lookup


@cached_metadata
def affiliations(key):
    if not key:
        return []
    work = oa("/works/" + quote(key, safe="/:"), {"select": "authorships"})
    return [{"name": entry["author"]["display_name"],
             "institutions": [inst["display_name"] for inst in entry["institutions"]]}
            for entry in work.get("authorships", []) if entry.get("institutions")]


class Figures(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.stack = []
        self.items = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base" and attrs.get("href"):
            self.base = urljoin(self.base, attrs["href"])
        if tag == "figure":
            self.stack.append({"images": [], "caption": [], "reading": False, "children": []})
        elif self.stack:
            frame = self.stack[-1]
            if tag == "figcaption":
                frame["reading"] = True
            elif tag == "img" and not frame["reading"]:
                src = attrs.get("data-src") or attrs.get("src")
                if src:
                    url = urljoin(self.base, src)
                    if urlsplit(url).scheme == "https":
                        frame["images"].append(url)

    def handle_data(self, data):
        if self.stack and self.stack[-1]["reading"]:
            self.stack[-1]["caption"].append(data)

    def handle_endtag(self, tag):
        if not self.stack:
            return
        if tag == "figcaption":
            self.stack[-1]["reading"] = False
        elif tag == "figure":
            frame = self.stack.pop()
            caption = " ".join("".join(frame["caption"]).split())
            items = [{"url": url, "caption": caption} for url in frame["images"]]
            for item in frame["children"]:
                if caption:
                    item["caption"] = " ".join(filter(None, (item["caption"], caption)))
                items.append(item)
            if self.stack:
                self.stack[-1]["children"].extend(items)
            else:
                self.items.extend(items)


@cached_metadata
def figures(arxiv_id):
    if not re.fullmatch(r"(?:[a-zA-Z.-]+/)?[0-9.]+(?:v[0-9]+)?", arxiv_id or ""):
        return []
    try:
        with urlopen("https://arxiv.org/html/" + arxiv_id, timeout=10) as response:
            parser = Figures(response.url)
            parser.feed(response.read(12000000).decode("utf-8", errors="replace"))
            parser.close()
            return parser.items
    except HTTPError as error:
        if error.code == 404:
            return []
        raise
