"""Print every api endpoint as JSON, read from the server's own router.

    VOZ_HOME=<scratch> python tools/walk/endpoints.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import server  # noqa: E402

MODULES = [
    ("/api/books/{book_id}/cast", "casting"),
    ("/api/books/{book_id}/export", "export"),
    ("/api/reveal", "export"),
    ("/api/books/{book_id}/chapters", "listening"),
    ("/api/books/{book_id}/focus", "listening"),
    ("/api/books/{book_id}/audio/", "listening"),
    ("/api/books/{book_id}/ahead", "listening"),
    ("/api/books/{book_id}/progress", "listening"),
    ("/api/books", "library"),
    ("/api/voices", "voices"),
    ("/api/settings", "settings"),
    ("/api/ai/", "settings"),
    ("/api/", "app"),
]

out = []
for r in server.app.routes:
    methods = getattr(r, "methods", None)
    if not methods or not r.path.startswith("/api/"):
        continue
    mod = next(m for prefix, m in MODULES if r.path.startswith(prefix))
    for m in sorted(methods - {"HEAD", "OPTIONS"}):
        url = r.path.replace("{", ":").replace("}", "")
        url = url.replace(":book_id", ":book").replace(":ci", ":chapter").replace(":bi", ":block")
        out.append({"id": f"{m} {url}", "module": mod, "method": m, "url": url, "auth": "local", "permission": ""})
print(json.dumps(out))
sys.stdout.flush()
os._exit(0)
