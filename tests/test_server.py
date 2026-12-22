"""The local server: who may talk to it, what it accepts, and live streaming.

Each test here guards a finding of the browser walkthrough
(tools/walk/walk.mjs): other websites refused, bad input refused with a
reason instead of a crash, settings that cannot be broken, and a passage
that plays while it is still being made.
"""

from __future__ import annotations

import json
import os
import threading
import time

import numpy as np
import pytest

from tests.fixtures import make_book

BASE = "http://127.0.0.1:7321"
OWN = {"origin": BASE}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    from reader import library as L

    saved = (L.HOME, L.BOOKS)
    L.HOME, L.BOOKS = home, home / "books"
    L.ensure_dirs()
    old_key = os.environ.pop("OLLAMA_API_KEY", None)
    os.environ["VOZ_NO_WARMUP"] = "1"
    from fastapi.testclient import TestClient

    import server

    client = TestClient(server.app, base_url=BASE)
    pdf = tmp_path_factory.mktemp("pdf") / "small.pdf"
    make_book(str(pdf), chapters=3, pages_per=2, seed=11)
    r = client.post("/api/books", files={"file": ("small.pdf", pdf.read_bytes(), "application/pdf")}, headers=OWN)
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    for _ in range(200):
        if client.get(f"/api/books/{bid}/import").json()["stage"] == "Ready":
            break
        time.sleep(0.05)
    yield {"client": client, "server": server, "L": L, "id": bid, "pdf": pdf, "home": home}
    L.HOME, L.BOOKS = saved
    if old_key is not None:
        os.environ["OLLAMA_API_KEY"] = old_key


# ----------------------------------------------------------- other websites
def test_other_websites_are_refused(env):
    c, bid = env["client"], env["id"]
    assert c.post("/api/open-path", json={"path": str(env["pdf"])}, headers={"origin": "https://evil.example"}).status_code == 403
    assert c.get("/api/settings", headers={"host": "evil.example:7321"}).status_code == 403  # DNS rebinding
    assert c.get("/api/books", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    # a "simple" cross-site write: a body with no JSON content type
    r = c.post(f"/api/books/{bid}/export", content=b"{}", headers={"content-type": "text/plain"})
    assert r.status_code == 415


def test_own_window_and_desktop_icon_are_allowed(env):
    c, bid = env["client"], env["id"]
    assert c.put(f"/api/books/{bid}/progress", json={"chapter": 0, "block": 0}, headers=OWN).status_code == 200
    # the Desktop icon's hand-off: no browser, no Origin
    assert c.post("/api/open-path", json={"path": str(env["pdf"])}).json()["id"] == bid
    assert c.get("/api/books", headers={"host": "localhost:7321"}).status_code == 200


def test_size_is_refused_from_the_header(env):
    from starlette.requests import Request

    server = env["server"]

    def req(headers):
        return Request({"type": "http", "method": "POST", "path": "/api/books", "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})

    big = req({"host": "127.0.0.1:7321", "content-length": str(3 * 1024 ** 3), "content-type": "multipart/form-data; boundary=x"})
    assert server._refusal(big)[0] == 413
    chunked = req({"host": "127.0.0.1:7321", "transfer-encoding": "chunked", "content-type": "application/json"})
    assert server._refusal(chunked)[0] == 411
    fine = req({"host": "127.0.0.1:7321", "content-length": "100", "content-type": "multipart/form-data; boundary=x"})
    assert server._refusal(fine) is None


def test_security_headers(env):
    for path in ("/", "/api/books", "/api/nope"):
        h = env["client"].get(path).headers
        assert "frame-ancestors 'none'" in h["content-security-policy"]
        assert "script-src 'self'" in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"


# ---------------------------------------------------------------- bad input
@pytest.mark.parametrize("method,path,body", [
    ("post", "/focus", {"chapter": "x"}),
    ("post", "/focus", {"chapter": 0, "block": 9999}),
    ("post", "/export", {"chapters": [999]}),
    ("post", "/export", {"chapters": [-1]}),
    ("post", "/export", {"chapters": "all"}),
    ("put", "/cast", {"characters": "x"}),
    ("put", "/cast", {"characters": {"Anna": {"voice": "nobody"}}}),
    ("put", "/cast", {"narrator": 5}),
    ("post", "/cast/ai", {"chapter": "x"}),
    ("put", "/progress", {"chapter": "abc", "block": 0}),
    ("put", "/progress", {"chapter": 0, "block": 0, "rate": 9}),
])
def test_bad_input_is_a_400_with_a_reason(env, method, path, body):
    r = getattr(env["client"], method)(f"/api/books/{env['id']}{path}", json=body, headers=OWN)
    assert r.status_code == 400, r.text
    assert isinstance(r.json()["detail"], str)


def test_cast_ai_needs_an_engine_first(env):
    r = env["client"].post(f"/api/books/{env['id']}/cast/ai", json={"scope": "chapter", "chapter": 0}, headers=OWN)
    assert r.status_code == 400 and "Settings" in r.json()["detail"]


def test_a_bad_progress_file_cannot_break_the_library(env):
    L, bid = env["L"], env["id"]
    (L.book_dir(bid) / "progress.json").write_text(json.dumps({"chapter": "abc", "block": None, "rate": "x"}))
    r = env["client"].get("/api/books")
    assert r.status_code == 200
    assert r.json()["books"][0]["percent"] == 0
    assert L.progress(bid) == {"chapter": 0, "block": 0}


# ----------------------------------------------------------------- settings
def _cloud(view: dict) -> dict:
    return next(e for e in view["engines"] if e["id"] == "ollama-cloud")


def test_settings_refuse_unusable_values_and_can_remove_the_key(env):
    c = env["client"]
    assert c.put("/api/settings", json={"ai_model": ""}, headers=OWN).status_code == 400
    assert c.put("/api/settings", json={"auto_ai": "yes"}, headers=OWN).status_code == 400
    assert c.put("/api/settings", json={"ollama_key": "has spaces in it"}, headers=OWN).status_code == 400
    s = c.put("/api/settings", json={"ollama_key": "k-1234567890abcd"}, headers=OWN).json()
    assert _cloud(s)["has_key"] and "1234567890" not in json.dumps(s)
    assert oct(os.stat(env["home"] / "settings.json").st_mode & 0o777) == "0o600"
    assert _cloud(c.put("/api/settings", json={"ai": {"ollama-cloud": {"key": ""}}}, headers=OWN).json())["has_key"] is False
    assert _cloud(c.get("/api/settings").json())["model"] == "glm-5.3"


@pytest.mark.parametrize("body", [
    {"ai_engine": "gpt-in-the-sky"},
    {"ai": {"off": {}}},
    {"ai": {"ollama-local": {"base_url": "file:///etc/passwd"}}},
    {"ai": {"ollama-local": {"base_url": "javascript:alert(1)"}}},
    {"ai": {"ollama-local": {"model": "qwen3; rm -rf /"}}},
    {"ai": {"ollama-local": {"num_ctx": 10}}},
    {"ai": {"ollama-local": {"num_ctx": "16384"}}},
    {"ai": {"ollama-local": {"path": "/bin/sh"}}},       # not a setting of a server engine
    {"ai": {"codex-cli": {"path": "/bin/sh"}}},          # only the codex program itself
    {"ai": {"claude-cli": {"path": "claude"}}},          # must be a full path
    {"ai": {"claude-cli": {"key": "x"}}},                # the CLIs keep their own sign-in
    {"ai": "ollama"},
])
def test_engine_settings_refuse_unusable_values(env, body):
    r = env["client"].put("/api/settings", json=body, headers=OWN)
    assert r.status_code == 400 and isinstance(r.json()["detail"], str)


def test_choosing_an_engine_and_its_settings(env):
    c = env["client"]
    s = c.put("/api/settings", json={"ai_engine": "ollama-local", "ai": {"ollama-local": {
        "base_url": "http://127.0.0.1:11434", "model": "qwen3:8b", "num_ctx": 32768}}}, headers=OWN).json()
    local = next(e for e in s["engines"] if e["id"] == "ollama-local")
    assert s["ai_engine"] == "ollama-local" and s["ready"] is True
    assert local["model"] == "qwen3:8b" and local["num_ctx"] == 32768
    assert local["where"] == "The text stays on this computer."
    lan = c.put("/api/settings", json={"ai": {"openai-compatible": {"base_url": "https://llm.example.org/v1"}}},
                headers=OWN).json()
    assert next(e for e in lan["engines"] if e["id"] == "openai-compatible")["where"].endswith("llm.example.org.")
    s = c.put("/api/settings", json={"ai_engine": "off"}, headers=OWN).json()
    assert s["ready"] is False and "off" in s["problem"]


def test_testing_a_typed_key_does_not_save_it_and_says_why(env, monkeypatch):
    from reader import ai as A

    def fake(self, system, prompt, timeout=None):
        if self.cfg["key"] == "bad":
            raise PermissionError("Ollama Cloud refused the key (401). Check it in Settings.")
        return '{"ok": true}'

    monkeypatch.setattr(A.Engine, "complete", fake)
    c = env["client"]
    r = c.post("/api/settings/test", json={"key": "bad"}, headers=OWN)
    assert r.status_code == 400 and "401" in r.json()["detail"]
    assert _cloud(c.get("/api/settings").json())["has_key"] is False
    assert c.post("/api/settings/test", json={"key": "good"}, headers=OWN).json()["ok"] is True
    r = c.post("/api/settings/test", json={"ai_engine": "ollama-cloud", "ai": {"ollama-cloud": {"key": "good"}}}, headers=OWN)
    assert r.json()["ok"] is True
    assert _cloud(c.get("/api/settings").json())["has_key"] is False


def test_detect_and_model_list_answer_only_our_own_window(env, monkeypatch):
    from reader import ai as A

    monkeypatch.setattr(A, "detect", lambda saved=None: {"servers": [], "clis": []})
    c = env["client"]
    assert c.get("/api/ai/detect").json() == {"servers": [], "clis": []}
    assert c.get("/api/ai/detect", headers={"origin": "https://evil.example"}).status_code == 403
    r = c.post("/api/ai/models", json={"ai_engine": "ollama-local"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    r = c.post("/api/ai/models", json={"ai_engine": "claude-cli"}, headers=OWN)
    assert r.status_code == 400


def test_reveal_opens_only_finished_exports(env, monkeypatch):
    import subprocess

    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a))
    env["client"].post("/api/reveal", json={"path": "/etc/hosts"}, headers=OWN)
    env["client"].post("/api/reveal", json={"path": str(env["home"] / "x.m4b")}, headers=OWN)
    assert calls == []


# ------------------------------------------------------------ live streaming
class SlowEngine:
    """Stands in for the voice: a few pieces, a little apart, like the real one."""

    def __init__(self, fail_after=None):
        self.fail_after = fail_after
        self.backend = "fake"

    def synth(self, text, voice, speed=1.0, stop=None, on_part=None):
        parts = []
        for i in range(3):
            if stop is not None and stop():
                from reader import tts

                raise tts.Interrupted()
            if self.fail_after is not None and i >= self.fail_after:
                raise RuntimeError("voice failed")
            time.sleep(0.15)
            piece = (0.1 * np.sin(np.arange(12000) / 10)).astype(np.float32)
            parts.append(piece)
            if on_part:
                on_part(piece)
        return np.concatenate(parts)


def _fresh_book_audio(env):
    env["L"].delete_audio(env["id"])


def test_a_passage_streams_while_it_is_made(env, monkeypatch):
    from reader import render as R
    from reader import tts

    monkeypatch.setattr(tts, "_engine", SlowEngine())
    _fresh_book_audio(env)
    r = R.Renderer()
    kind, live = r.stream(env["id"], 0, 3, timeout=20)
    assert kind == "live" and live.state == "rendering"
    t0 = time.time()
    first = None
    data = b""
    for chunk in R.stream_adts(live):
        if first is None:
            first = time.time() - t0
        data += chunk
    assert data[:2] in (b"\xff\xf1", b"\xff\xf9")  # ADTS AAC frames
    assert first is not None and first < 1.5
    # when the render is done the file is cached and served as a file
    for _ in range(100):
        if r.ready(env["id"], 0, 3):
            break
        time.sleep(0.05)
    assert r.stream(env["id"], 0, 3, timeout=1)[0] == "file"


def test_a_failed_render_fails_the_stream_instead_of_ending_it(env, monkeypatch):
    from reader import render as R
    from reader import tts

    monkeypatch.setattr(tts, "_engine", SlowEngine(fail_after=1))
    _fresh_book_audio(env)
    r = R.Renderer()
    kind, live = r.stream(env["id"], 0, 4, timeout=20)
    assert kind == "live"
    with pytest.raises(RuntimeError):
        for _ in R.stream_adts(live):
            pass


def test_a_voice_sample_does_not_cut_a_passage_someone_is_hearing(env, monkeypatch):
    from reader import render as R
    from reader import tts

    monkeypatch.setattr(tts, "_engine", SlowEngine())
    _fresh_book_audio(env)
    r = R.Renderer()
    kind, live = r.stream(env["id"], 0, 5, timeout=20)
    got = []
    t = threading.Thread(target=lambda: got.extend(R.stream_adts(live)))
    t.start()
    for _ in range(50):
        if live.listeners:
            break
        time.sleep(0.02)
    r.preempt()  # what a voice sample does
    t.join(20)
    assert live.state == "done" and got


def test_page_and_script_always_revalidate(env):
    """New HTML with an old cached app.js would break the window after an update."""
    client = env["client"]
    for path in ("/", "/web/app.js", "/web/styles.css"):
        r = client.get(path, headers=OWN)
        assert r.status_code == 200 and r.headers["cache-control"] in ("no-cache", "no-store"), path
        etag = r.headers.get("etag")
        if etag and path.startswith("/web/"):   # static files: an unchanged file is a cheap 304
            assert client.get(path, headers={**OWN, "if-none-match": etag}).status_code == 304


def test_page_opens_on_the_splash_with_both_choices(env):
    html = env["client"].get("/", headers=OWN).text
    assert 'id="splash"' in html and 'id="launch-app"' in html and 'id="splash-how"' in html
    assert '<header class="top" id="top" hidden>' in html          # no top bar over the splash
    assert '<main id="library" class="view" hidden>' in html        # nor the library behind it
    assert html.count("<h5>") == 8                                   # the guide covers every area


def test_page_names_its_files_by_their_contents(env):
    """A window holding an old stylesheet or script must never be served the new page with it
    (seen once: the real window showed the new splash with pre-splash styles and code)."""
    import hashlib
    import re as _re

    server = env["server"]
    html = env["client"].get("/", headers=OWN).text
    for name in ("styles.css", "app.js", "favicon.svg"):
        v = hashlib.sha1((server.WEB / name).read_bytes()).hexdigest()[:12]
        assert f'"/web/{name}?v={v}"' in html, name
        r = env["client"].get(f"/web/{name}?v={v}", headers=OWN)
        assert r.status_code == 200 and r.content == (server.WEB / name).read_bytes()
    assert not _re.search(r'"/web/(styles\.css|app\.js|favicon\.svg)"', html)   # no bare address left
