"""Voz's local web server (127.0.0.1 only)."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from reader import __version__, env, tts
from reader import ai as A
from reader import cast as C
from reader import export as X
from reader import library as L
from reader import voices as V
from reader.casting import CastWorker
from reader.render import Renderer, preview, stream_adts

log = logging.getLogger("voz.server")
WEB = Path(__file__).resolve().parent / "web"
MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GB

app = FastAPI(title="Voz", docs_url=None, redoc_url=None, openapi_url=None)

# ------------------------------------------------------------------ gate
# The server listens on 127.0.0.1 only, but any web page open on this Mac can
# still send it requests, and a DNS-rebinding page can even read the answers.
# So: only our own host names, only our own page (or no browser at all, like
# the Desktop icon's hand-off), and writes only as JSON or a PDF upload.
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


def _refusal(request: Request) -> tuple[int, str] | None:
    h = request.headers
    host = h.get("host", "")
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    if name.lower() not in LOCAL_HOSTS:
        return 403, "Voz only answers its own window"
    origin = h.get("origin")
    if origin is not None and origin != f"http://{host}":
        return 403, "Requests from other websites are refused"
    if h.get("sec-fetch-site") in ("cross-site", "same-site"):
        return 403, "Requests from other websites are refused"
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        length = h.get("content-length")
        try:
            size = int(length) if length is not None else (None if "transfer-encoding" in h else 0)
        except ValueError:
            return 400, "Bad Content-Length"
        if size is None:
            return 411, "Length required"
        if size > MAX_UPLOAD + (1 << 20):
            return 413, "That PDF is over 1 GB"
        ctype = h.get("content-type", "").split(";")[0].strip().lower()
        if size and ctype not in ("application/json", "multipart/form-data"):
            return 415, "Send JSON"
    return None


@app.middleware("http")
async def gate(request: Request, call_next):
    bad = _refusal(request)
    resp = JSONResponse({"detail": bad[1]}, status_code=bad[0]) if bad else await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    # The page and its script must always match: revalidate (a cheap 304) rather
    # than let the window guess, or after an update it can pair new HTML with old JS.
    if request.url.path == "/" or request.url.path.startswith("/web/"):
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


@app.exception_handler(Exception)
async def crashed(request: Request, exc: Exception):  # pragma: no cover - last resort
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "Something went wrong. Details are in the log."}, status_code=500,
                        headers=SECURITY_HEADERS)


def _whole(v, what: str, lo: int, hi: int) -> int:
    """A whole number lo <= v < hi, or a 400 that says what was wrong."""
    if isinstance(v, bool) or not isinstance(v, int):
        raise HTTPException(400, f"{what} must be a whole number")
    if not lo <= v < hi:
        raise HTTPException(400, f"No such {what}")
    return v


def _obj(v, what: str) -> dict:
    if not isinstance(v, dict):
        raise HTTPException(400, f"{what} must be an object")
    return v
L.ensure_dirs()
renderer = Renderer()
caster = CastWorker()
inbox: list[str] = []          # book ids to open (from a drop on the app icon)
window_hooks: dict = {}        # set by app.py: {"show": callable}


def _warm_engine() -> None:
    try:
        tts.engine().synth("Ready.", V.DEFAULT_NARRATOR)
    except Exception as e:  # pragma: no cover
        log.error("engine failed to load: %s", e)


if not env("NO_WARMUP"):  # tests skip loading the voice model
    threading.Thread(target=_warm_engine, daemon=True, name="warmup").start()


def _book_or_404(book_id: str) -> dict:
    try:
        return L.book(book_id)
    except KeyError:
        raise HTTPException(404, "No such book") from None


# ------------------------------------------------------------------ app
@app.get("/api/ping")
def ping():
    return {"app": "voz", "version": __version__, "pid": os.getpid()}


@app.get("/api/status")
def status():
    return {"engine": renderer.status(), "engine_ready": tts._engine is not None, "inbox": len(inbox)}


@app.get("/api/inbox")
def take_inbox():
    out = list(inbox)
    inbox.clear()
    return {"open": out}


@app.post("/api/show")
def show_window():
    show = window_hooks.get("show")
    if show:
        show()
    return {"ok": bool(show)}


@app.post("/api/open-path")
def open_path(body: dict = Body(...)):
    """Open a PDF from disk (the Desktop icon passes dropped files here)."""
    path = Path(str(body.get("path", ""))).expanduser()
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise HTTPException(400, "Not a PDF file")
    bid = L.import_pdf(str(path), path.name)
    inbox.append(bid)
    show = window_hooks.get("show")
    if show:
        try:
            show()
        except Exception:
            pass
    return {"id": bid}


# ---------------------------------------------------------------- books
@app.get("/api/books")
def books():
    pending = [
        {"id": k, "name": j.get("name"), "stage": j["stage"], "done": j["done"], "total": j["total"], "error": j["error"]}
        for k, j in L.jobs.items() if j["stage"] not in ("Ready",)
    ]
    return {"books": L.list_books(), "importing": pending}


@app.post("/api/books")
async def upload(file: UploadFile = File(...)):
    name = os.path.basename(file.filename or "book.pdf")
    if not name.lower().endswith(".pdf"):
        raise HTTPException(400, "Please drop a PDF file")
    tmpdir = Path(tempfile.mkdtemp(prefix="voz-"))
    dest = tmpdir / "upload.pdf"
    size = 0
    with open(dest, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                shutil.rmtree(tmpdir, ignore_errors=True)
                raise HTTPException(413, "That PDF is over 1 GB")
            f.write(chunk)
    with open(dest, "rb") as f:
        if f.read(5) != b"%PDF-":
            shutil.rmtree(tmpdir, ignore_errors=True)
            raise HTTPException(400, "That file is not a PDF")
    bid = L.import_pdf(str(dest), name)

    def cleanup():
        # the import thread reads the file; remove it once the import ends
        for _ in range(3600):
            j = L.jobs.get(bid)
            if not j or j["stage"] in ("Ready", "Failed"):
                break
            time.sleep(1)
        shutil.rmtree(tmpdir, ignore_errors=True)

    threading.Thread(target=cleanup, daemon=True).start()
    return {"id": bid}


@app.get("/api/books/{book_id}/import")
def import_status(book_id: str):
    j = L.jobs.get(book_id)
    if j:
        return j
    _book_or_404(book_id)
    return {"stage": "Ready", "done": 0, "total": 0, "error": ""}


@app.get("/api/books/{book_id}")
def get_book(book_id: str):
    meta = _book_or_404(book_id)
    return {**meta, "progress": L.progress(book_id), "audio_mb": round(L.audio_bytes(book_id) / 1e6, 1)}


@app.get("/api/books/{book_id}/chapters/{ci}")
def get_chapter(book_id: str, ci: int):
    _book_or_404(book_id)
    try:
        ch = L.chapter(book_id, ci)
    except KeyError:
        raise HTTPException(404, "No such chapter") from None
    cast = L.load_cast(book_id)
    speakers = {q["id"]: C.speaker_for(cast, ci, q["id"]) for q in ch["quotes"]}
    return {"index": ci, "title": ch["title"], "paragraphs": ch["paragraphs"], "nblocks": ch["nblocks"],
            "speakers": speakers}


@app.delete("/api/books/{book_id}/audio")
def delete_audio(book_id: str):
    _book_or_404(book_id)
    X.cancel(book_id, renderer)
    L.delete_audio(book_id)
    return {"ok": True}


@app.delete("/api/books/{book_id}")
def remove_book(book_id: str):
    _book_or_404(book_id)
    X.cancel(book_id, renderer)
    if renderer.focus and renderer.focus[0] == book_id:
        renderer.focus = None
    L.remove_book(book_id)
    return {"ok": True}


@app.put("/api/books/{book_id}/progress")
def put_progress(book_id: str, body: dict = Body(...)):
    meta = _book_or_404(book_id)
    ci = _whole(body.get("chapter", 0), "chapter", 0, len(meta["chapters"]))
    _whole(body.get("block", 0), "passage", 0, max(1, meta["chapters"][ci]["nblocks"]))
    for k, lo, hi in (("offset", 0, 24 * 3600), ("rate", 0.5, 2.0)):
        v = body.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi):
            raise HTTPException(400, f"{k} is out of range")
    L.save_progress(book_id, body)
    return {"ok": True}


# ---------------------------------------------------------------- audio
@app.post("/api/books/{book_id}/focus")
def focus(book_id: str, body: dict = Body(...)):
    meta = _book_or_404(book_id)
    ci = _whole(body.get("chapter", 0), "chapter", 0, len(meta["chapters"]))
    bi = _whole(body.get("block", 0), "passage", 0, max(1, meta["chapters"][ci]["nblocks"]))
    renderer.set_focus(book_id, ci, bi)
    caster.auto(book_id, ci)
    return {"ahead": renderer.ahead(book_id, ci, bi)}


@app.get("/api/books/{book_id}/audio/{ci}/{bi}")
def block_audio(book_id: str, ci: int, bi: int):
    meta = _book_or_404(book_id)
    if not (0 <= ci < len(meta["chapters"])) or not (0 <= bi < meta["chapters"][ci]["nblocks"]):
        raise HTTPException(404, "No such block")
    got = renderer.stream(book_id, ci, bi, timeout=150)
    if not got:
        raise HTTPException(503, renderer.last_error or "Still rendering, try again")
    kind, found = got
    if kind == "file":
        return FileResponse(found, media_type="audio/mp4", headers={"Cache-Control": "no-store"})
    # Not made yet: play it while it is made (AAC as it comes out of the voice).
    return StreamingResponse(stream_adts(found), media_type="audio/aac", headers={"Cache-Control": "no-store"})


@app.get("/api/books/{book_id}/ahead/{ci}/{bi}")
def ahead(book_id: str, ci: int, bi: int):
    _book_or_404(book_id)
    return {"ahead": renderer.ahead(book_id, ci, bi), "engine": renderer.status()}


# ----------------------------------------------------------------- cast
def _cast_view(book_id: str) -> dict:
    cast = L.load_cast(book_id)
    chars = [
        {"name": n, **d, "voice_label": V.label(d.get("voice") or "")}
        for n, d in sorted(cast["characters"].items(), key=lambda kv: -kv[1]["lines"])
    ]
    meta = L.book(book_id)
    ai_chapters = sum(1 for v in cast["chapters"].values() if v == "ai")
    with_quotes = sum(1 for c in meta["chapters"] if c["quotes"])
    return {"narrator": cast["narrator"], "characters": chars, "ai_chapters": ai_chapters,
            "chapters_with_dialogue": with_quotes, "chapter_modes": cast["chapters"],
            "ai": caster.status(book_id)}


@app.get("/api/books/{book_id}/cast")
def get_cast(book_id: str):
    _book_or_404(book_id)
    return _cast_view(book_id)


@app.put("/api/books/{book_id}/cast")
def put_cast(book_id: str, body: dict = Body(...)):
    _book_or_404(book_id)

    nar = body.get("narrator")
    if nar is not None and not (isinstance(nar, str) and V.valid(nar)):
        raise HTTPException(400, "Unknown voice")
    chars = _obj(body.get("characters") or {}, "characters")
    for upd in chars.values():
        _obj(upd, "a character's change")
        if "voice" in upd and not (isinstance(upd["voice"], str) and V.valid(upd["voice"])):
            raise HTTPException(400, "Unknown voice")
        if "gender" in upd and upd["gender"] not in ("male", "female", "unknown"):
            raise HTTPException(400, "gender must be male, female or unknown")
    speakers = _obj(body.get("speakers") or {}, "speakers")
    if not all(isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in speakers.items()):
        raise HTTPException(400, "speakers must map quote ids to names")

    def change(cast: dict) -> None:
        if nar:
            cast["narrator"] = nar
        for name, upd in chars.items():
            if name not in cast["characters"]:
                continue
            ch = cast["characters"][name]
            if "voice" in upd:
                ch["voice"] = upd["voice"]
                ch["locked"] = True
            if upd.get("gender") in ("male", "female", "unknown"):
                ch["gender"] = upd["gender"]
        # a quote moved to another speaker by hand
        for key, name in speakers.items():
            if name == C.NARRATOR or not name:
                cast["speakers"].pop(key, None)
            elif name in cast["characters"]:
                cast["speakers"][key] = name
        C.recount(cast)
        C.assign_voices(cast)

    L.update_cast(book_id, change)
    return _cast_view(book_id)


@app.post("/api/books/{book_id}/cast/ai")
def cast_ai(book_id: str, body: dict = Body(default={})):
    meta = _book_or_404(book_id)
    problem = L.engine().problem()
    if problem:
        raise HTTPException(400, problem)
    scope = body.get("scope", "chapter")
    if scope not in ("chapter", "book"):
        raise HTTPException(400, "scope must be chapter or book")
    ci = _whole(body.get("chapter", L.progress(book_id).get("chapter", 0)), "chapter", 0, len(meta["chapters"]))
    if scope == "book":
        order = list(range(ci, len(meta["chapters"]))) + list(range(0, ci))
        n = caster.enqueue(book_id, order, force=bool(body.get("force")))
    else:
        n = caster.enqueue(book_id, [ci], front=True, force=True)
    return {"queued": n, "ai": caster.status(book_id)}


# --------------------------------------------------------------- export
@app.post("/api/books/{book_id}/export")
def start_export(book_id: str, body: dict = Body(default={})):
    meta = _book_or_404(book_id)
    chapters = body.get("chapters")
    if chapters is not None:
        if not isinstance(chapters, list) or not chapters:
            raise HTTPException(400, "chapters must be a list of chapter numbers")
        chapters = sorted({_whole(c, "chapter", 0, len(meta["chapters"])) for c in chapters})
    job = X.start(book_id, renderer, chapters=chapters)
    return {k: v for k, v in job.items() if k != "cancel"}


@app.get("/api/books/{book_id}/export")
def export_status(book_id: str):
    job = X.jobs.get(book_id)
    return {k: v for k, v in job.items() if k != "cancel"} if job else {"state": "none"}


@app.delete("/api/books/{book_id}/export")
def cancel_export(book_id: str):
    X.cancel(book_id, renderer)
    return {"ok": True}


@app.post("/api/reveal")
def reveal(body: dict = Body(...)):
    p = Path(str(body.get("path", "")))
    done = {j.get("path") for j in X.jobs.values() if j.get("state") == "done"}
    if str(p) in done and p.exists() and p.suffix == ".m4b":
        import subprocess

        subprocess.run(["open", "-R", str(p)])
    return {"ok": True}


# --------------------------------------------------------------- voices
@app.get("/api/voices")
def voices():
    return {"voices": V.catalog(), "default_narrator": V.DEFAULT_NARRATOR}


@app.get("/api/voices/{voice}/preview")
def voice_preview(voice: str):
    if not V.valid(voice):
        raise HTTPException(404, "Unknown voice")
    renderer.preempt()  # someone is waiting to hear it: go before rendering ahead
    return FileResponse(preview(voice), media_type="audio/mp4")


# ------------------------------------------------------------- settings
MODEL_RE = re.compile(r"[\w.:/@+-]{1,120}")
INT_FIELDS = {"num_ctx": (2048, 262145), "chunk_chars": (2000, 200001), "timeout": (30, 3601)}


def _hint(key: str) -> str:
    return (key[:4] + "…" + key[-4:]) if len(key) > 12 else ""


def _engine_view(eid: str, s: dict) -> dict:
    meta = A.ENGINES[eid]
    cfg = L.engine_config(eid, s)
    view = {"id": eid, "label": meta["label"], "kind": meta["kind"], "local": bool(meta.get("local")),
            "where": A.where_text_goes(eid, cfg)}
    for k, v in cfg.items():
        if k == "key":
            view["has_key"] = bool(v)
            view["key_hint"] = _hint(v)
            view["key_from_env"] = eid == "ollama-cloud" and bool(os.environ.get("OLLAMA_API_KEY", "").strip())
        else:
            view[k] = v
    return view


@app.get("/api/settings")
def get_settings():
    s = L.settings()
    eng = L.engine(s)
    return {"ai_engine": s["ai_engine"], "auto_ai": s["auto_ai"], "ready": eng.ready(), "problem": eng.problem(),
            "engines": [_engine_view(e, s) for e in A.ENGINES]}


def _checked_fields(eid: str, fields) -> dict:
    """One engine's typed settings, checked: every value usable, or a 400 that says why."""
    if not isinstance(fields, dict):
        raise HTTPException(400, "Engine settings must be an object")
    allowed = A.ENGINES[eid].get("defaults", {})
    out = {}
    for k, v in fields.items():
        if k not in allowed:
            raise HTTPException(400, f"{A.ENGINES[eid]['label']} has no setting called {k}")
        if k in INT_FIELDS:
            lo, hi = INT_FIELDS[k]
            out[k] = _whole(v, k, lo, hi)
            continue
        if not isinstance(v, str):
            raise HTTPException(400, f"{k} must be text")
        v = v.strip()
        if k == "key" and (len(v) > 500 or any(c.isspace() for c in v)):
            raise HTTPException(400, "That does not look like a key")
        if k == "model" and v and not MODEL_RE.fullmatch(v):
            raise HTTPException(400, "Give a model name, such as qwen3:8b or glm-5.3")
        if k == "base_url" and v:
            u = urlparse(v)
            if u.scheme not in ("http", "https") or not u.hostname or len(v) > 300:
                raise HTTPException(400, "The server address must start with http:// or https://")
        if k == "path" and v and not A.valid_cli_path(eid, v):
            raise HTTPException(400, f"Give the full path to the {A.ENGINES[eid]['binary']} program")
        out[k] = v
    return out


def _checked_update(body: dict) -> dict:
    upd: dict = {"ai": {}}
    eid = body.get("ai_engine")
    if eid is not None:
        if eid not in A.ENGINES:
            raise HTTPException(400, "Unknown AI engine")
        upd["ai_engine"] = eid
    auto = body.get("auto_ai")
    if auto is not None:
        if not isinstance(auto, bool):
            raise HTTPException(400, "auto_ai must be true or false")
        upd["auto_ai"] = auto
    ai = body.get("ai")
    if ai is not None:
        for e, fields in _obj(ai, "ai").items():
            if e not in A.ENGINES or e == "off":
                raise HTTPException(400, "Unknown AI engine")
            upd["ai"][e] = _checked_fields(e, fields)
    # the names used before there were engines: the Ollama Cloud key and model
    legacy = {k: body[k] for k, f in (("ollama_key", "key"), ("ai_model", "model")) if body.get(k) is not None}
    if legacy:
        fields = {("key" if k == "ollama_key" else "model"): v for k, v in legacy.items()}
        if fields.get("model") == "":
            raise HTTPException(400, "Give a model name, such as glm-5.3")
        upd["ai"].setdefault("ollama-cloud", {}).update(_checked_fields("ollama-cloud", fields))
    return upd


@app.put("/api/settings")
def put_settings(body: dict = Body(...)):
    L.save_settings(_checked_update(_obj(body, "Settings")))
    return get_settings()


def _typed_engine(body: dict) -> A.Engine:
    """The engine as typed in Settings (not saved): saved values with the typed ones over them."""
    upd = _checked_update(body)
    s = L.settings()
    eid = upd.get("ai_engine") or s["ai_engine"]
    if body.get("key") is not None:  # the old Test-key body
        if not isinstance(body["key"], str):
            raise HTTPException(400, "That does not look like a key")
        if body["key"].strip():
            upd["ai"].setdefault("ollama-cloud", {}).update(_checked_fields("ollama-cloud", {"key": body["key"]}))
        eid = upd.get("ai_engine") or "ollama-cloud"
    cfg = L.engine_config(eid, s)
    cfg.update({k: v for k, v in upd["ai"].get(eid, {}).items() if v != ""})
    return A.Engine(eid, cfg)


@app.post("/api/settings/test")
def test_engine(body: dict = Body(default={})):
    """Ask the engine typed in Settings (not saved), or else the saved one, a tiny question."""
    eng = _typed_engine(_obj(body, "Settings"))
    problem = eng.problem()
    if problem:
        raise HTTPException(400, problem)
    try:
        reply = eng.complete("Answer with JSON only.", 'Reply with exactly: {"ok": true}',
                             timeout=min(float(eng.cfg.get("timeout") or 180), 180))
    except Exception as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True, "engine": eng.label, "reply": reply[:80]}


@app.get("/api/ai/detect")
def detect_ai():
    """Local model servers that are running and the CLIs that are installed. Starts nothing."""
    return A.detect(L.settings()["ai"])


@app.post("/api/ai/models")
def ai_models(body: dict = Body(default={})):
    eng = _typed_engine(_obj(body, "Settings"))
    if eng.id not in ("ollama-local", "openai-compatible"):
        raise HTTPException(400, "Only local and OpenAI-compatible servers list their models")
    try:
        return {"models": A.list_models(eng.id, eng.cfg)}
    except Exception as e:
        raise HTTPException(400, str(e)) from None


# ---------------------------------------------------------------- pages
# Files the page loads, addressed by a fingerprint of their contents. A window that
# cached an older copy (WebKit keeps them across launches, and copies saved before
# we sent Cache-Control are reused without asking) can then never pair this page
# with an old stylesheet or script: any change is a new address.
VERSIONED = ("styles.css", "app.js", "favicon.svg")


def _page() -> str:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for name in VERSIONED:
        v = hashlib.sha1((WEB / name).read_bytes()).hexdigest()[:12]
        html = html.replace(f'"/web/{name}"', f'"/web/{name}?v={v}"')
    return html


@app.get("/")
def index():
    return HTMLResponse(_page(), headers={"Cache-Control": "no-store"})


app.mount("/web", StaticFiles(directory=WEB), name="web")
