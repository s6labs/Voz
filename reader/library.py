"""Books on disk.

~/Library/Application Support/Voz/   (VOZ_HOME; moved from "Story Reader/" on first run)
  settings.json                 AI engine and its settings (0600), auto-cast
  previews/<voice>.m4a          voice samples
  books/<id>/book.json          title, pages, chapter list
  books/<id>/chapters/0007.json paragraphs, spans, quotes, block count
  books/<id>/cast.json          narrator, characters, speaker per quote
  books/<id>/progress.json      where the listener stopped
  books/<id>/audio/<key>.m4a    rendered blocks (cache, safe to delete)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from functools import lru_cache
from pathlib import Path

from . import ai as A
from . import cast as C
from . import env, segment
from .pdf_extract import extract

log = logging.getLogger("voz.library")

SUPPORT = Path.home() / "Library" / "Application Support"


def move_old_home(old: Path, new: Path) -> bool:
    """Voz was called Story Reader: carry its library over, once."""
    if new.exists() or not old.is_dir():
        return False
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        os.rename(old, new)
        return True
    except OSError as e:
        logging.getLogger("voz.library").warning("could not move %s to %s: %s", old, new, e)
        return False


if env("HOME"):
    HOME = Path(env("HOME"))
else:
    HOME = SUPPORT / "Voz"
    move_old_home(SUPPORT / "Story Reader", HOME)
BOOKS = HOME / "books"
_lock = threading.RLock()
_cast_lock = threading.RLock()

# import jobs: book id -> {stage, done, total, error, name}
jobs: dict[str, dict] = {}


def ensure_dirs() -> None:
    BOOKS.mkdir(parents=True, exist_ok=True)
    (HOME / "previews").mkdir(parents=True, exist_ok=True)


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    os.replace(tmp, path)


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


# --------------------------------------------------------------- settings
# settings.json:
#   ai_engine   which engine finds the speakers (see reader/ai.py), "off" for rules only
#   ai          per-engine settings: {"ollama-local": {"base_url": ..., "model": ...}, ...}
#   auto_ai     cast the chapter being read (and the next two) automatically
# Files from before engines existed hold only "ollama_key" and "ai_model": they
# are read as the Ollama Cloud engine.
def settings() -> dict:
    s = _read_json(HOME / "settings.json", {}) or {}
    if not isinstance(s, dict):
        s = {}
    if not isinstance(s.get("ai"), dict):
        s["ai"] = {}
    if s.get("ai_engine") not in A.ENGINES:
        legacy_key = s.get("ollama_key") or os.environ.get("OLLAMA_API_KEY", "").strip()
        s["ai_engine"] = "ollama-cloud" if legacy_key else "off"
        cloud = s["ai"].setdefault("ollama-cloud", {})
        if s.get("ollama_key"):
            cloud.setdefault("key", s["ollama_key"])
        if s.get("ai_model"):
            cloud.setdefault("model", s["ai_model"])
    s.pop("ollama_key", None)
    s.pop("ai_model", None)
    for k in list(s["ai"]):
        if k not in A.ENGINES or not isinstance(s["ai"][k], dict):
            del s["ai"][k]
    if not isinstance(s.get("auto_ai"), bool):
        s["auto_ai"] = True
    return s


def save_settings(update: dict) -> dict:
    """Merge a checked update: {"ai_engine", "auto_ai", "ai": {engine: {field: value}}}.
    An empty string clears a field back to its default."""
    with _lock:
        s = settings()
        if update.get("ai_engine") is not None:
            s["ai_engine"] = update["ai_engine"]
        if update.get("auto_ai") is not None:
            s["auto_ai"] = update["auto_ai"]
        for eid, fields in (update.get("ai") or {}).items():
            cur = s["ai"].setdefault(eid, {})
            for k, v in fields.items():
                if v is None:
                    continue
                v = v.strip() if isinstance(v, str) else v
                if v == "":
                    cur.pop(k, None)
                else:
                    cur[k] = v
        path = HOME / "settings.json"
        _write_json(path, s)
        os.chmod(path, 0o600)
        return s


def engine_config(eid: str, s: dict | None = None) -> dict:
    s = s or settings()
    cfg = A.config_for(eid, s["ai"].get(eid))
    env_key = os.environ.get("OLLAMA_API_KEY", "").strip()
    if eid == "ollama-cloud" and env_key:
        cfg["key"] = env_key
    return cfg


def engine(s: dict | None = None) -> A.Engine:
    """The engine chosen in Settings, configured."""
    s = s or settings()
    return A.Engine(s["ai_engine"], engine_config(s["ai_engine"], s))


# ------------------------------------------------------------------ books
def book_dir(book_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", book_id or ""):
        raise KeyError(book_id)
    return BOOKS / book_id


def file_id(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _nice_title(meta: str, filename: str) -> str:
    stem = re.sub(r"[_]+", " ", Path(filename).stem).strip()
    bad = (not meta) or len(meta) < 3 or re.search(r"\.(docx?|pdf|txt|indd)\b|microsoft|untitled|^document", meta, re.I)
    return stem if bad else meta


def import_pdf(path: str, filename: str) -> str:
    """Start importing a PDF; returns the book id at once (work runs in a thread)."""
    ensure_dirs()
    bid = file_id(path)
    d = BOOKS / bid
    if (d / "book.json").exists():
        return bid
    with _lock:
        if bid in jobs and not jobs[bid].get("error"):
            return bid
        jobs[bid] = {"stage": "Reading PDF", "done": 0, "total": 0, "error": "", "name": filename}
    t = threading.Thread(target=_import, args=(bid, path, filename), daemon=True, name=f"import-{bid}")
    t.start()
    return bid


def _import(bid: str, path: str, filename: str) -> None:
    job = jobs[bid]
    d = BOOKS / bid
    try:
        t0 = time.time()

        def prog(done, total):
            job.update(done=done, total=total, stage="Reading PDF")

        book = extract(path, prog, fallback_title=Path(filename).stem)
        if not book.chapters:
            if book.pages and len(book.empty_pages) >= 0.5 * book.pages:
                raise ValueError(
                    "This PDF has no text layer: its pages are pictures (a scan). "
                    "Scanned books need OCR, which this reader does not do yet."
                )
            raise ValueError("No readable text was found in this PDF.")
        job.update(stage="Finding dialogue")
        all_paras = [p for c in book.chapters for p in c.paragraphs]
        style = segment.detect_style(all_paras)
        chapters = []
        for i, ch in enumerate(book.chapters):
            data = segment.build_chapter(ch.title, ch.paragraphs, style)
            data["index"] = i
            data["start_page"] = ch.start_page
            chapters.append(data)
            _write_json(d / "chapters" / f"{i:04d}.json", data)

        job.update(stage="Casting voices")
        cast = C.new_cast()
        genders: dict[str, str] = {}
        per_chapter = [C.rules_speakers(ch, genders) for ch in chapters]
        names = {n for sp in per_chapter for n in sp.values()}
        votes = C.gender_votes(chapters, names)
        for n, g in votes.items():
            genders.setdefault(n, g)
        for i, sp in enumerate(per_chapter):
            C.apply_speakers(cast, i, sp, genders, "rules")
        C.assign_voices(cast)
        _write_json(d / "cast.json", cast)

        meta = {
            "id": bid,
            "title": _nice_title(book.title, filename),
            "file": filename,
            "pages": book.pages,
            "empty_pages": len(book.empty_pages),
            "chapter_source": book.chapter_source,
            "quote_style": style,
            "added": time.time(),
            "chapters": [
                {"title": c["title"], "nblocks": c["nblocks"], "quotes": len(c["quotes"]),
                 "start_page": c["start_page"],
                 "chars": sum(len(s["t"]) for p in c["paragraphs"] for s in p)}
                for c in chapters
            ],
            "import_seconds": round(time.time() - t0, 2),
        }
        _write_json(d / "book.json", meta)
        _write_json(d / "progress.json", {"chapter": 0, "block": 0, "updated": time.time()})
        job.update(stage="Ready", done=job.get("total", 0))
        log.info("imported %s (%s) in %.1fs: %d chapters", bid, filename, time.time() - t0, len(chapters))
    except Exception as e:
        log.exception("import failed")
        job.update(stage="Failed", error=str(e))
        shutil.rmtree(d, ignore_errors=True)


def book(book_id: str) -> dict:
    meta = _read_json(book_dir(book_id) / "book.json")
    if meta is None:
        raise KeyError(book_id)
    return meta


def list_books() -> list[dict]:
    ensure_dirs()
    out = []
    for d in BOOKS.iterdir():
        meta = _read_json(d / "book.json")
        if not meta:
            continue
        prog = progress(meta["id"])
        total = sum(c["nblocks"] for c in meta["chapters"]) or 1
        done = sum(c["nblocks"] for c in meta["chapters"][: prog.get("chapter", 0)]) + prog.get("block", 0)
        out.append({
            "id": meta["id"], "title": meta["title"], "pages": meta["pages"],
            "chapters": len(meta["chapters"]), "percent": min(100.0, round(100 * done / total, 1)),
            "chapter": prog.get("chapter", 0), "audio_mb": round(audio_bytes(meta["id"]) / 1e6, 1),
            "added": meta.get("added", 0), "opened": prog.get("updated", meta.get("added", 0)),
        })
    out.sort(key=lambda b: -b["opened"])
    return out


@lru_cache(maxsize=24)
def _chapter_cached(book_id: str, ci: int, mtime: float) -> dict:
    data = _read_json(book_dir(book_id) / "chapters" / f"{ci:04d}.json")
    data["_blocks"] = segment.index_blocks(data)
    return data


def chapter(book_id: str, ci: int) -> dict:
    p = book_dir(book_id) / "chapters" / f"{int(ci):04d}.json"
    if not p.exists():
        raise KeyError(f"{book_id}:{ci}")
    return _chapter_cached(book_id, int(ci), p.stat().st_mtime)


def load_cast(book_id: str) -> dict:
    with _cast_lock:
        return _read_json(book_dir(book_id) / "cast.json") or C.new_cast()


def save_cast(book_id: str, cast: dict) -> None:
    with _cast_lock:
        _write_json(book_dir(book_id) / "cast.json", cast)


def update_cast(book_id: str, fn) -> dict:
    """Read, change and write the cast under one lock."""
    with _cast_lock:
        cast = load_cast(book_id)
        fn(cast)
        save_cast(book_id, cast)
        return cast


def progress(book_id: str) -> dict:
    """Where the listener is. Values that are not sensible (an old or hand-edited
    file) read as the start, so one bad file can never break the library."""
    p = _read_json(book_dir(book_id) / "progress.json", {}) or {}
    if not isinstance(p, dict):
        p = {}
    for k in ("chapter", "block"):
        v = p.get(k)
        p[k] = v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0
    for k in ("offset", "rate", "updated"):
        if k in p and (isinstance(p[k], bool) or not isinstance(p[k], (int, float))):
            del p[k]
    return p


def save_progress(book_id: str, data: dict) -> None:
    p = {k: data[k] for k in ("chapter", "block", "offset", "rate") if data.get(k) is not None}
    p["updated"] = time.time()
    _write_json(book_dir(book_id) / "progress.json", p)


def audio_dir(book_id: str) -> Path:
    d = book_dir(book_id) / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def audio_bytes(book_id: str) -> int:
    d = book_dir(book_id) / "audio"
    if not d.exists():
        return 0
    return sum(f.stat().st_size for f in d.iterdir() if f.is_file())


def delete_audio(book_id: str) -> None:
    shutil.rmtree(book_dir(book_id) / "audio", ignore_errors=True)


def remove_book(book_id: str) -> None:
    shutil.rmtree(book_dir(book_id), ignore_errors=True)
    jobs.pop(book_id, None)
