"""Join a fully rendered book into one .m4b audiobook with chapter marks."""

from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path

from . import env
from . import library as L
from .render import Renderer, block_plan, durations

jobs: dict[str, dict] = {}


def _safe_name(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', " ", title).strip()[:120] or "Audiobook"


def _escape(s: str) -> str:
    return re.sub(r"([=;#\\\n])", r"\\\1", s)


def start(book_id: str, renderer: Renderer, out_dir: Path | None = None,
          chapters: list[int] | None = None) -> dict:
    meta = L.book(book_id)
    if book_id in jobs and jobs[book_id]["state"] in ("rendering", "joining"):
        return jobs[book_id]
    sel = chapters if chapters is not None else list(range(len(meta["chapters"])))
    job = {"state": "rendering", "done": 0, "total": sum(meta["chapters"][c]["nblocks"] for c in sel),
           "path": "", "error": "", "started": time.time(), "eta": None}
    jobs[book_id] = job
    if chapters is None:
        renderer.start_export(book_id)
    default_dir = Path(env("EXPORT_DIR", Path.home() / "Desktop"))
    threading.Thread(target=_run, args=(book_id, renderer, out_dir or default_dir, sel),
                     daemon=True, name=f"export-{book_id}").start()
    return job


def _run(book_id: str, renderer: Renderer, out_dir: Path, sel: list[int]) -> None:
    job = jobs[book_id]
    try:
        meta = L.book(book_id)
        blocks = [(c, b) for c in sel for b in range(meta["chapters"][c]["nblocks"])]
        # Render everything still missing. A chapter subset is rendered here
        # directly; a whole book goes through the renderer's export queue.
        while True:
            cast = L.load_cast(book_id)
            missing = [(c, b) for c, b in blocks if not renderer.ready(book_id, c, b, cast)]
            job["done"] = len(blocks) - len(missing)
            elapsed = time.time() - job["started"]
            if job["done"] and missing:
                job["eta"] = round(elapsed / max(job["done"], 1) * len(missing))
            if not missing:
                break
            if job.get("cancel"):
                job["state"] = "cancelled"
                return
            if len(sel) < len(meta["chapters"]):
                c, b = missing[0]
                renderer.ensure(book_id, c, b, timeout=600)
            else:
                time.sleep(2)
        renderer.cancel_export(book_id)
        job["state"] = "joining"
        cast = L.load_cast(book_id)
        dur = durations(book_id)
        adir = L.audio_dir(book_id)
        listing = adir / "export-list.txt"
        chapters_meta = []
        lines = []
        t = 0.0
        for c in sel:
            start_t = t
            for b in range(meta["chapters"][c]["nblocks"]):
                key, _ = block_plan(book_id, c, b, cast)
                p = adir / f"{key}.m4a"
                lines.append(f"file '{p.as_posix()}'")
                t += dur.get(key) or _probe(p)
            chapters_meta.append((start_t, t, meta["chapters"][c]["title"]))
        listing.write_text("\n".join(lines) + "\n")
        ffmeta = adir / "export-meta.txt"
        parts = [";FFMETADATA1", f"title={_escape(meta['title'])}", "genre=Audiobook"]
        for s, e, title in chapters_meta:
            parts += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(s * 1000)}", f"END={int(e * 1000)}",
                      f"title={_escape(title)}"]
        ffmeta.write_text("\n".join(parts) + "\n")
        out_dir.mkdir(parents=True, exist_ok=True)
        if len(sel) == len(meta["chapters"]):
            suffix = ""
        elif len(sel) == 1:
            suffix = f" ({meta['chapters'][sel[0]]['title']})"
        else:
            suffix = f" (chapters {sel[0] + 1}-{sel[-1] + 1})"
        out = out_dir / f"{_safe_name(meta['title'])}{suffix}.m4b"
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
               "-i", str(ffmeta), "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
               "-c", "copy", "-movflags", "+faststart", str(out)]
        p = subprocess.run(cmd, capture_output=True)
        if p.returncode != 0:
            raise RuntimeError(p.stderr.decode(errors="ignore")[-400:])
        job.update(state="done", path=str(out), eta=0)
    except Exception as e:
        job.update(state="failed", error=str(e))
        renderer.cancel_export(book_id)


def _probe(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def cancel(book_id: str, renderer: Renderer) -> None:
    if book_id in jobs:
        jobs[book_id]["cancel"] = True
    renderer.cancel_export(book_id)
