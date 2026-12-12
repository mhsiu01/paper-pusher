"""Settings, read once from the environment."""
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


if sys.platform == "darwin":
    DATA_DIR = Path.home() / "Library" / "Application Support" / "paper-pusher"
    CACHE_DIR = Path.home() / "Library" / "Caches" / "paper-pusher"
else:
    DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "paper-pusher"
    CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "paper-pusher"

DB_PATH = os.environ.get("PAPER_PUSHER_DB") or os.environ.get("PAPERPUSHER_DB") or str(DATA_DIR / "map.sqlite3")
VERSION = "0.1.0"

S2_BASE = "https://api.semanticscholar.org/graph/v1"

OA_BASE = "https://api.openalex.org"

S2_KEY = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")

OA_KEY = os.environ.get("OPENALEX_API_KEY")

OA_MAIL = os.environ.get("OPENALEX_MAILTO", "paper-pusher@example.invalid")

# tldr is rejected by the references/citations endpoints, so it is fetched
# separately from /paper/{id} or /paper/batch when a paper is opened.
PAPER_FIELDS = ("paperId,title,abstract,year,publicationDate,citationCount,"
                "venue,fieldsOfStudy,externalIds,openAccessPdf")

EDGE_FIELDS = PAPER_FIELDS + ",isInfluential"

RECENT_N = int(os.environ.get("PAPERPUSHER_RECENT_N", "1000"))   # newest citing papers per seed

TOP_N = int(os.environ.get("PAPERPUSHER_TOP_N", "200"))          # top-cited citing papers per seed
