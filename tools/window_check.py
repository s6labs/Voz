"""Check the real app window: what WebKit actually loaded and drew.

Test only. `app.py` runs this when VOZ_WINDOW_CHECK names an output folder:

    VOZ_WINDOW_CHECK=/tmp/out .venv/bin/python app.py

It uses the app's own window, cache and port, so it sees what a user sees
(a browser test or a fresh WebKit view cannot: they start with an empty cache).
For each screen it writes a PNG of the window and a line of measurements to
state.jsonl, then closes the app.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

# Measured on every screen: which files the page runs on, and the splash layout.
STATE_JS = r"""
(() => {
  const r = (s) => { const e = document.querySelector(s); if (!e) return null;
    const b = e.getBoundingClientRect(); return [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height)]; };
  const cs = (s, p) => { const e = document.querySelector(s); return e ? getComputedStyle(e)[p] : null; };
  const vis = (s) => { const e = document.querySelector(s); return !!e && !e.hidden && e.getClientRects().length > 0; };
  return JSON.stringify({
    css: [...document.styleSheets].map((x) => x.href),
    js: [...document.scripts].map((x) => x.src),
    cssHasSplash: [...document.styleSheets].some((x) => { try { return [...x.cssRules].some((r) => (r.selectorText || '').includes('.splash-inner')); } catch (e) { return false; } }),
    jsHasSplash: typeof showSplash === 'function',
    view: typeof S !== 'undefined' ? S.view : null,
    visible: { splash: vis('#splash'), top: vis('#top'), library: vis('#library'), reader: vis('#reader'), how: !!document.querySelector('#how[open]') },
    splashDisplay: cs('#splash', 'display'),
    h1Size: cs('#splash h1', 'fontSize'),
    h1Opacity: cs('#splash h1', 'opacity'),
    rects: { inner: r('.splash-inner'), h1: r('#splash h1'), cards: [...document.querySelectorAll('.splash-points li')].map((e) => { const b = e.getBoundingClientRect(); return [Math.round(b.x), Math.round(b.y), Math.round(b.width)]; }), launch: r('#launch-app'), how: r('#splash-how'), dialog: r('#how') },
    viewport: [innerWidth, innerHeight],
    focus: document.activeElement && document.activeElement.id,
  });
})()
"""


def _snapshot(window, path: Path) -> bool:
    """PNG of the window's WKWebView, taken on the main thread."""
    from AppKit import NSBitmapImageRep, NSPNGFileType
    from PyObjCTools import AppHelper
    from webview.platforms.cocoa import BrowserView

    done = threading.Event()
    ok = [False]

    def take():
        wk = BrowserView.instances[window.uid].webview

        def handler(image, error):
            if image is not None:
                rep = NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation())
                data = rep.representationUsingType_properties_(NSPNGFileType, None)
                ok[0] = bool(data.writeToFile_atomically_(str(path), True))
            done.set()

        wk.takeSnapshotWithConfiguration_completionHandler_(None, handler)

    AppHelper.callAfter(take)
    done.wait(10)
    return ok[0]


def _js(window, code: str):
    """Run script in the page through WebKit itself. pywebview's evaluate_js uses
    eval(), which the page's Content-Security-Policy (script-src 'self') refuses."""
    from PyObjCTools import AppHelper
    from webview.platforms.cocoa import BrowserView

    done = threading.Event()
    box = [None]

    def go():
        wk = BrowserView.instances[window.uid].webview

        def handler(result, error):
            box[0] = result if error is None else f"error: {error}"
            done.set()

        wk.evaluateJavaScript_completionHandler_(code, handler)

    AppHelper.callAfter(go)
    done.wait(10)
    return box[0]


READER_JS = r"""
(() => {
  const audios = [...document.querySelectorAll('audio')];
  const vis = (s) => { const e = document.querySelector(s); return !!e && !e.hidden && e.getClientRects().length > 0; };
  return JSON.stringify({
    view: typeof S !== 'undefined' ? S.view : null,
    title: (document.querySelector('#top-title') || {}).innerText,
    pos: typeof S !== 'undefined' ? S.pos : null,
    playing: audios.some((a) => !a.paused && a.currentTime > 0),
    audio: audios.map((a) => [a.paused, Math.round(a.currentTime * 10) / 10, (a.src || '').split('/').slice(-3).join('/')]),
    sample: typeof sample !== 'undefined' ? [sample.paused, Math.round(sample.currentTime * 10) / 10] : null,
    highlighted: document.querySelectorAll('#page span.now').length,
    chapters: document.querySelectorAll('#chapters button').length,
    castRows: document.querySelectorAll('#cast-list .cast-row').length,
    where: (document.querySelector('#where-sub') || {}).innerText,
    toast: vis('#toast') ? document.querySelector('#toast').innerText : '',
    visible: { splash: vis('#splash'), top: vis('#top'), library: vis('#library'), reader: vis('#reader'), player: vis('#player'),
               settings: !!document.querySelector('#settings[open]'), exportDialog: !!document.querySelector('#export-dialog[open]'), how: !!document.querySelector('#how[open]') },
    errors: window.__errors || [],
  });
})()
"""


def run_reader(window, out_dir: Path, log) -> None:
    """A book handed over at launch (as the Desktop icon does), then the reader's main flows."""
    def state():
        raw = _js(window, READER_JS)
        return json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {"error": str(raw)}

    def record(name: str, **extra) -> dict:
        st = state()
        st.update(extra, screen=name, shot=_snapshot(window, out_dir / f"{name}.png"))
        log.write(json.dumps(st) + "\n")
        log.flush()
        return st

    def wait(cond, timeout):
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = state()
            if cond(st):
                return round(time.time() - t0, 1)
            time.sleep(0.25)
        return None

    def click(sel):
        _js(window, f"(() => {{ const e = document.querySelector({json.dumps(sel)}); if (e) e.click(); return !!e; }})()")

    window.events.loaded.wait(30)
    _js(window, "window.__errors = []; window.addEventListener('error', (e) => window.__errors.push(String(e.message)));"
                "window.addEventListener('unhandledrejection', (e) => window.__errors.push(String(e.reason)));")
    t = wait(lambda s: s.get("view") == "reader" and s.get("chapters", 0) > 0, 60)
    time.sleep(1.0)
    record("reader-opened", waited=t)
    click("#play")
    t = wait(lambda s: s.get("playing"), 45)
    record("playing", first_audio_s=t)
    time.sleep(4)
    record("text-follows")
    before = (state().get("pos") or {}).get("ci")
    click("#next-chapter")
    def new_chapter_playing(s):
        ci = (s.get("pos") or {}).get("ci")
        return ci != before and any(not a[0] and a[1] > 0 and a[2].startswith(f"audio/{ci}/") for a in s.get("audio", []))
    t = wait(new_chapter_playing, 45)
    record("next-chapter-playing", audio_after_s=t)
    click("#play")                                  # pause
    time.sleep(6)                                   # nothing may start by itself
    record("paused")
    click("#cast .play-sample")
    t = wait(lambda s: s.get("sample") and s["sample"][1] > 0, 30)
    record("voice-sample", sample_after_s=t)
    click("#open-settings")
    time.sleep(0.8)
    record("settings")
    for engine in ("ollama-local", "openai-compatible", "ollama-cloud", "codex-cli", "claude-cli"):
        pick = json.dumps(engine)
        _js(window, "(() => { const s = document.getElementById('engine-select'); s.value = " + pick + ";"
                    " s.dispatchEvent(new Event('change')); return s.value; })()")
        time.sleep(0.8)
        record(f"settings-{engine}")
    _js(window, "document.getElementById('settings').close()")
    click("#export-btn")
    time.sleep(0.8)
    record("export-dialog")
    _js(window, "document.getElementById('export-dialog').close()")
    click("#open-how")
    time.sleep(0.6)
    record("how-in-reader")
    _js(window, "document.getElementById('how').close()")
    click("#go-library")
    time.sleep(1.2)
    record("library-after")


def run(window, out: str) -> None:
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = (out_dir / "state.jsonl").open("w")

    def record(name: str) -> dict:
        raw = _js(window, STATE_JS)
        state = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {"error": str(raw)}
        state["screen"] = name
        state["shot"] = _snapshot(window, out_dir / f"{name}.png")
        log.write(json.dumps(state) + "\n")
        log.flush()
        return state

    import os

    if os.environ.get("VOZ_WINDOW_CHECK_MODE", os.environ.get("STORY_READER_WINDOW_CHECK_MODE")) == "reader":
        run_reader(window, out_dir, log)
        log.close()
        window.destroy()
        return
    window.events.loaded.wait(30)
    time.sleep(2.0)                      # past the entrance motion
    record("splash")
    _js(window, "document.getElementById('splash-how') && document.getElementById('splash-how').click()")
    time.sleep(0.8)
    record("how-it-works")
    _js(window, "document.getElementById('how-launch') && document.getElementById('how-launch').click()")
    time.sleep(1.2)
    record("library")
    _js(window, "document.getElementById('open-how') && document.getElementById('open-how').click()")
    time.sleep(0.8)
    record("how-from-top-bar")
    log.close()
    window.destroy()
