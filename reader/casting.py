"""Background AI casting: one chapter at a time, the one being read first."""

from __future__ import annotations

import logging
import threading
import time

from . import cast as C
from . import library as L

log = logging.getLogger("voz.casting")


class CastWorker:
    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.queue: list[tuple[str, int]] = []
        self.current: tuple[str, int] | None = None
        self.errors: dict[str, str] = {}
        self.updated: dict[str, float] = {}  # book -> last time a chapter was AI-cast
        threading.Thread(target=self._loop, daemon=True, name="ai-cast").start()

    def enqueue(self, book_id: str, chapters: list[int], front: bool = False, force: bool = False) -> int:
        cast = L.load_cast(book_id)
        meta = L.book(book_id)
        added = 0
        with self.cv:
            for ci in chapters:
                if ci < 0 or ci >= len(meta["chapters"]):
                    continue
                if meta["chapters"][ci]["quotes"] == 0:
                    continue
                if not force and cast["chapters"].get(str(ci)) == "ai":
                    continue
                item = (book_id, ci)
                if item == self.current:
                    continue
                if item in self.queue:
                    self.queue.remove(item)
                if front:
                    self.queue.insert(added, item)
                else:
                    self.queue.append(item)
                added += 1
            self.errors.pop(book_id, None)
            self.cv.notify_all()
        return added

    def auto(self, book_id: str, ci: int) -> None:
        """Cast the chapter being read and the next two, if an engine is ready."""
        s = L.settings()
        if not s.get("auto_ai", True) or not L.engine(s).ready():
            return
        self.enqueue(book_id, [ci, ci + 1, ci + 2], front=True)

    def status(self, book_id: str) -> dict:
        eng = L.engine()
        with self.cv:
            return {
                "running": self.current[1] if self.current and self.current[0] == book_id else None,
                "queued": [ci for b, ci in self.queue if b == book_id],
                "error": self.errors.get(book_id, ""),
                "updated": self.updated.get(book_id, 0),
                "ready": eng.ready(),
                "engine": eng.label if eng.id != "off" else "",
            }

    def _loop(self) -> None:
        while True:
            with self.cv:
                while not self.queue:
                    self.cv.wait()
                self.current = self.queue.pop(0)
            book_id, ci = self.current
            try:
                self._cast(book_id, ci)
            except PermissionError as e:
                self.errors[book_id] = str(e)
                with self.cv:  # a bad key fails every chapter: stop this book
                    self.queue = [x for x in self.queue if x[0] != book_id]
            except KeyError:
                pass
            except Exception as e:
                log.warning("AI cast failed for %s chapter %d: %s", book_id, ci, e)
                self.errors[book_id] = f"Chapter {ci + 1}: {e}"
                L.update_cast(book_id, lambda c, ci=ci: c["chapters"].__setitem__(str(ci), "rules"))
            finally:
                with self.cv:
                    self.current = None

    def _cast(self, book_id: str, ci: int) -> None:
        eng = L.engine()
        problem = eng.problem()
        if problem:
            raise PermissionError(problem)
        chapter = L.chapter(book_id, ci)
        cast = L.load_cast(book_id)
        known = [{"name": n, "gender": d["gender"], "aliases": d.get("aliases", [])}
                 for n, d in sorted(cast["characters"].items(), key=lambda kv: -kv[1]["lines"])
                 if n not in (C.UNKNOWN_MAN, C.UNKNOWN_WOMAN)]
        t0 = time.time()
        speakers, chars = C.ai_speakers(chapter, known, eng)
        genders = {c["name"]: c["gender"] for c in chars if c["gender"] in ("male", "female")}
        aliases = {c["name"]: c.get("aliases", []) for c in chars}
        # Every alias the AI gave also points at its character, so later
        # chapters that use the alias land on the same voice.
        for c in chars:
            if c["gender"] in ("male", "female"):
                for a in c.get("aliases", []):
                    genders.setdefault(a, c["gender"])

        def apply(cast: dict) -> None:
            C.apply_speakers(cast, ci, {int(k): v for k, v in speakers.items()}, genders, "ai", aliases)
            # drop characters the rules invented that no longer speak, unless the user set them
            for n in [n for n, d in cast["characters"].items() if d["lines"] == 0 and not d.get("locked")]:
                del cast["characters"][n]
            C.assign_voices(cast)
            cast["ai_error"] = ""

        L.update_cast(book_id, apply)
        self.updated[book_id] = time.time()
        log.info("AI cast (%s) %s chapter %d: %d quotes, %d characters in %.0fs",
                 eng.id, book_id, ci, len(speakers), len(chars), time.time() - t0)
