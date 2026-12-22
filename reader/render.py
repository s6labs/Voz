"""Render blocks of a book to audio, ahead of the listener.

One worker thread renders, in this order:
1. blocks the player asked for and is waiting on,
2. the blocks after where the listener is (to the end of the chapter, at
   most AHEAD blocks, plus the start of the next chapter),
3. every block of a book being exported.

Each block's audio file is named by a hash of exactly what is spoken and by
which voice, so a change of voice re-renders only the blocks it touches and
everything else stays cached.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from . import cast as C
from . import library as L
from . import segment, tts

log = logging.getLogger("voz.render")

AHEAD = 30           # blocks rendered past the listening point (about 20 min)
NEXT_CHAPTER = 2     # blocks of the next chapter rendered in advance
FFMPEG = "ffmpeg"


def block_plan(book_id: str, ci: int, bi: int, cast: dict | None = None) -> tuple[str, list]:
    """(cache key, runs) for one block. A run is [voice, text, starts_paragraph]."""
    ch = L.chapter(book_id, ci)
    cast = cast if cast is not None else L.load_cast(book_id)
    runs: list[list] = []
    heading = segment.block_is_heading(ch, bi)
    for q, text, para_start in segment.block_runs(ch, bi):
        voice = C.voice_for(cast, ci, q)
        t = segment.speakable(text)
        if not re.search(r"[A-Za-z0-9]", t):
            continue
        if runs and runs[-1][0] == voice and not para_start:
            runs[-1][1] += " " + t
        else:
            runs.append([voice, t, bool(para_start)])
    payload = json.dumps([tts.ENGINE_VERSION, heading, runs], ensure_ascii=False)
    key = hashlib.sha1(payload.encode()).hexdigest()[:20]
    return key, runs


def synth_runs(runs: list, heading: bool = False, stop=None, on_part=None) -> np.ndarray:
    eng = tts.engine()
    parts: list[np.ndarray] = []

    def pause(seconds: float) -> None:
        parts.append(tts.silence(seconds))
        if on_part:
            on_part(parts[-1])

    for i, (voice, text, para_start) in enumerate(runs):
        if i:
            pause(0.55 if para_start else 0.18)
        parts.append(eng.synth(text, voice, stop=stop, on_part=on_part))
        if heading and i == 0:
            pause(0.5)  # a beat after "Chapter Twenty"
    pause(0.35)
    return np.concatenate(parts) if parts else tts.silence(0.5)


class Live:
    """A passage being rendered right now, piece by piece, for anyone streaming it.

    Pieces are never taken back: if the render is interrupted the stream fails
    (the player then asks again), so a listener never hears half a passage
    and moves on as if it had ended."""

    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.parts: list[np.ndarray] = []
        self.state = "rendering"      # rendering | done | failed
        self.listeners = 0

    def push(self, audio: np.ndarray) -> None:
        with self.cv:
            self.parts.append(audio)
            self.cv.notify_all()

    def end(self, state: str) -> None:
        with self.cv:
            self.state = state
            self.cv.notify_all()

    def pieces(self, idle: float = 60.0):
        """Every piece, waiting for new ones until the render ends."""
        i = 0
        while True:
            with self.cv:
                while i >= len(self.parts) and self.state == "rendering":
                    if not self.cv.wait(timeout=idle):
                        self.state = "failed"
                if i >= len(self.parts):
                    return
                piece = self.parts[i]
            i += 1
            yield piece


def stream_adts(live: Live):
    """AAC (ADTS) bytes of a passage as it is rendered. Raises if the render fails."""
    cmd = [FFMPEG, "-loglevel", "error", "-f", "f32le", "-ar", str(tts.SAMPLE_RATE), "-ac", "1", "-i", "pipe:0",
           "-c:a", "aac", "-b:a", "48k", "-f", "adts", "pipe:1"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def feed() -> None:
        try:
            for piece in live.pieces():
                proc.stdin.write(np.ascontiguousarray(piece, dtype=np.float32).tobytes())
                proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    with live.cv:
        live.listeners += 1
    threading.Thread(target=feed, daemon=True, name="stream-feed").start()
    try:
        while chunk := proc.stdout.read1(16384):
            yield chunk
        if live.state != "done":
            raise RuntimeError("the passage was interrupted")
    finally:
        with live.cv:
            live.listeners -= 1
        proc.kill()
        proc.wait()


def encode(audio: np.ndarray, out: Path) -> None:
    """Float32 mono 24 kHz -> AAC 48 kb/s in an .m4a, written atomically."""
    tmp = out.with_name(out.stem + ".part.m4a")
    cmd = [FFMPEG, "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(tts.SAMPLE_RATE), "-ac", "1",
           "-i", "pipe:0", "-c:a", "aac", "-b:a", "48k", "-movflags", "+faststart", str(tmp)]
    p = subprocess.run(cmd, input=np.ascontiguousarray(audio, dtype=np.float32).tobytes(), capture_output=True)
    if p.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("ffmpeg failed: " + p.stderr.decode(errors="ignore")[:300])
    tmp.replace(out)


def durations(book_id: str) -> dict[str, float]:
    f = L.audio_dir(book_id) / "durations.tsv"
    out: dict[str, float] = {}
    if f.exists():
        for line in f.read_text().splitlines():
            k, _, v = line.partition("\t")
            try:
                out[k] = float(v)
            except ValueError:
                pass
    return out


class Renderer:
    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.focus: tuple[str, int, int] | None = None
        self.demand: list[tuple[str, int, int]] = []
        self.exports: dict[str, dict] = {}
        self.busy: tuple[str, int, int] | None = None
        self.last_error = ""
        self.rendered = 0
        self.audio_seconds = 0.0
        self.compute_seconds = 0.0
        self.live: dict[tuple[str, int, int], Live] = {}
        self._preempt = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="renderer")
        self._thread.start()

    # ------------------------------------------------------------- public
    def set_focus(self, book_id: str, ci: int, bi: int) -> None:
        with self.cv:
            self.focus = (book_id, int(ci), int(bi))
            self.cv.notify_all()

    def preempt(self) -> None:
        """Stop the render in progress at its next sentence (it resumes later),
        unless someone is listening to it as it is made."""
        with self.cv:
            live = self.live.get(self.busy) if self.busy else None
            if self.busy and not (live and live.listeners):
                self._preempt.set()

    def path(self, book_id: str, key: str) -> Path:
        return L.audio_dir(book_id) / f"{key}.m4a"

    def ready(self, book_id: str, ci: int, bi: int, cast: dict | None = None) -> Path | None:
        key, _ = block_plan(book_id, ci, bi, cast)
        p = self.path(book_id, key)
        return p if p.exists() else None

    def _ask(self, item: tuple[str, int, int]) -> None:
        """Put a passage someone is waiting for at the front (call with self.cv held)."""
        if item not in self.demand:
            self.demand.append(item)
        # Interrupt the render in progress only for something more urgent:
        # the passage the listener is on beats the one preloaded after it.
        if self.busy and self.busy != item and self._rank(item) < self._rank(self.busy):
            self._preempt.set()
        self.cv.notify_all()

    def ensure(self, book_id: str, ci: int, bi: int, timeout: float = 120.0) -> Path | None:
        """The block's audio file, rendering it first if needed (waits)."""
        p = self.ready(book_id, ci, bi)
        if p:
            return p
        item = (book_id, int(ci), int(bi))
        deadline = time.time() + timeout
        with self.cv:
            self._ask(item)
            while time.time() < deadline:
                self.cv.wait(timeout=0.5)
                p = self.ready(book_id, ci, bi)
                if p:
                    return p
        return None

    def stream(self, book_id: str, ci: int, bi: int, timeout: float = 120.0) -> tuple[str, object] | None:
        """("file", path) when the passage is rendered, or ("live", Live) as soon
        as its render starts, so playback can begin with the first sentence."""
        p = self.ready(book_id, ci, bi)
        if p:
            return "file", p
        item = (book_id, int(ci), int(bi))
        deadline = time.time() + timeout
        with self.cv:
            self._ask(item)
            while time.time() < deadline:
                p = self.ready(book_id, ci, bi)
                if p:
                    return "file", p
                live = self.live.get(item)
                if live and live.state == "rendering":
                    return "live", live
                self.cv.wait(timeout=0.25)
        return None

    def ahead(self, book_id: str, ci: int, bi: int, limit: int = 12) -> int:
        """How many blocks from (ci, bi) on are already rendered, in a row."""
        cast = L.load_cast(book_id)
        meta = L.book(book_id)
        n = 0
        for c, b in self._walk(meta, ci, bi, limit):
            if not self.ready(book_id, c, b, cast):
                break
            n += 1
        return n

    def start_export(self, book_id: str) -> None:
        with self.cv:
            meta = L.book(book_id)
            total = sum(c["nblocks"] for c in meta["chapters"])
            self.exports[book_id] = {"total": total, "done": 0, "started": time.time(), "cancel": False}
            self.cv.notify_all()

    def cancel_export(self, book_id: str) -> None:
        with self.cv:
            self.exports.pop(book_id, None)

    def status(self) -> dict:
        rate = self.audio_seconds / self.compute_seconds if self.compute_seconds else 0
        return {
            "busy": list(self.busy) if self.busy else None,
            "rendered": self.rendered,
            "speed_x": round(rate, 2),
            "error": self.last_error,
            "backend": tts._engine.backend if tts._engine else None,
        }

    # ------------------------------------------------------------ worker
    @staticmethod
    def _walk(meta: dict, ci: int, bi: int, limit: int):
        chapters = meta["chapters"]
        c, b, n = ci, bi, 0
        while c < len(chapters) and n < limit:
            if b < chapters[c]["nblocks"]:
                yield c, b
                n += 1
                b += 1
            else:
                c, b = c + 1, 0

    def _rank(self, item: tuple[str, int, int]) -> int:
        """How urgent a passage is: 0 = where the listener is, 1 = the next one ..."""
        if not self.focus or item[0] != self.focus[0]:
            return 10 ** 6
        try:
            chapters = L.book(item[0])["chapters"]
        except KeyError:
            return 10 ** 6

        def linear(ci: int, bi: int) -> int:
            return sum(c["nblocks"] for c in chapters[:ci]) + bi

        d = linear(item[1], item[2]) - linear(self.focus[1], self.focus[2])
        return d if d >= 0 else 10 ** 5 - d

    def _next_job(self) -> tuple[str, int, int] | None:
        live = []
        for item in self.demand:
            try:
                if not self.ready(*item):
                    live.append(item)
            except KeyError:
                pass
        self.demand = sorted(live, key=self._rank)
        if self.demand:
            return self.demand[0]
        if self.focus:
            book_id, ci, bi = self.focus
            try:
                meta = L.book(book_id)
                cast = L.load_cast(book_id)
                in_chapter = max(0, meta["chapters"][ci]["nblocks"] - bi)
                limit = min(AHEAD, in_chapter) + NEXT_CHAPTER
                for c, b in self._walk(meta, ci, bi, limit):
                    if not self.ready(book_id, c, b, cast):
                        return (book_id, c, b)
            except (KeyError, IndexError):
                self.focus = None
        for book_id, ex in list(self.exports.items()):
            try:
                meta = L.book(book_id)
                cast = L.load_cast(book_id)
            except KeyError:
                self.exports.pop(book_id, None)
                continue
            done = 0
            job = None
            for c, chm in enumerate(meta["chapters"]):
                for b in range(chm["nblocks"]):
                    if self.ready(book_id, c, b, cast):
                        done += 1
                    elif job is None:
                        job = (book_id, c, b)
            ex["done"] = done
            if job:
                return job
        return None

    def _loop(self) -> None:
        while True:
            with self.cv:
                job = self._next_job()
                if job is None:
                    self.cv.wait(timeout=2.0)
                    continue
                self.busy = job
                self._preempt.clear()
            try:
                self.render(*job)
                self.last_error = ""
            except tts.Interrupted:
                log.info("render of %s interrupted for a more urgent passage", job)
            except Exception as e:  # keep the worker alive
                log.exception("render failed for %s", job)
                self.last_error = str(e)
                with self.cv:
                    if job in self.demand:
                        self.demand.remove(job)
                time.sleep(1)
            finally:
                with self.cv:
                    self.busy = None
                    self.cv.notify_all()

    def render(self, book_id: str, ci: int, bi: int) -> Path:
        key, runs = block_plan(book_id, ci, bi)
        out = self.path(book_id, key)
        if out.exists():
            return out
        heading = segment.block_is_heading(L.chapter(book_id, ci), bi)
        item = (book_id, ci, bi)
        live = Live()
        with self.cv:
            self.live[item] = live
            self.cv.notify_all()
        t0 = time.time()
        try:
            audio = synth_runs(runs, heading, stop=self._preempt.is_set, on_part=live.push)
            took = time.time() - t0
            encode(audio, out)
            live.end("done")
        except BaseException:
            live.end("failed")
            raise
        finally:
            with self.cv:
                if self.live.get(item) is live:
                    del self.live[item]
        secs = len(audio) / tts.SAMPLE_RATE
        with open(L.audio_dir(book_id) / "durations.tsv", "a") as f:
            f.write(f"{key}\t{secs:.3f}\n")
        self.rendered += 1
        self.audio_seconds += secs
        self.compute_seconds += took
        log.info("rendered %s c%d b%d: %.1fs audio in %.1fs", book_id, ci, bi, secs, took)
        return out


def preview(voice: str, text: str | None = None) -> Path:
    from . import voices as V

    d = L.HOME / "previews"
    d.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-z0-9_+:-]", "", voice.lower()).replace(":", "-").replace("+", "-")
    out = d / f"{safe}.m4a"
    if out.exists() and not text:
        return out
    line = text or f"Hello, I'm {V.label(voice)}. I can read this part of the story for you."
    audio = np.concatenate([tts.engine().synth(line, voice), tts.silence(0.2)])
    encode(audio, out)
    return out
