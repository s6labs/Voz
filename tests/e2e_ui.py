"""Drive the real page in Chrome: drop a PDF, play, jump, change a voice, resume.

Usage (server must be running):  python3 tests/e2e_ui.py http://127.0.0.1:7392 path/to/book.pdf out_dir
Uses the system Python's Playwright and Google Chrome (AAC playback, like the
app's own WebKit window).
"""

from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

URL, PDF, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""), flush=True)


def wait_playing(page, timeout=60.0) -> float | None:
    t = time.time()
    while time.time() - t < timeout:
        ok = page.evaluate("""() => [...document.querySelectorAll('audio')].some(a => !a.paused && a.currentTime > 0.3)""")
        if ok:
            return time.time() - t
        time.sleep(0.1)
    return None


with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(URL)
    # Every launch opens on the splash: Launch app, or How it works.
    page.wait_for_selector("#splash", state="visible")
    check("the app opens on the splash", page.is_visible("#launch-app") and page.is_visible("#splash-how"), "")
    page.screenshot(path=str(OUT / "0-splash.png"))
    page.click("#splash-how")
    page.wait_for_selector("#how[open]")
    check("How it works lists every part", page.locator("#how h5").count() == 8, f"{page.locator('#how h5').count()} sections")
    page.screenshot(path=str(OUT / "0-how-it-works.png"))
    page.click("#how-launch")
    page.wait_for_selector("#drop-zone", state="visible")
    page.screenshot(path=str(OUT / "1-library.png"))

    # Drop the PDF on the window, as Finder would.
    b64 = base64.b64encode(PDF.read_bytes()).decode()
    t0 = time.time()
    page.evaluate(
        """([b64, name]) => {
            const bin = atob(b64); const bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            const file = new File([bytes], name, { type: 'application/pdf' });
            const dt = new DataTransfer(); dt.items.add(file);
            const zone = document.getElementById('drop-zone');
            for (const type of ['dragenter', 'dragover', 'drop'])
                zone.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
        }""",
        [b64, PDF.name],
    )
    page.wait_for_selector("#reader:not([hidden])", timeout=60000)
    page.wait_for_selector("#page h1")
    check("drop opens the book", True, f"{time.time() - t0:.1f}s from drop to reader")
    n_ch = page.locator("#chapters button").count()
    check("chapter list", n_ch > 1, f"{n_ch} chapters")
    page.screenshot(path=str(OUT / "2-reader.png"))

    # Play from the start.
    page.click("#play")
    took = wait_playing(page)
    check("press play → audio", took is not None and took < 8, f"{took:.1f}s" if took else "never played")
    time.sleep(2)
    check("text follows the voice", page.locator("#page span.now").count() > 0)

    # Jump to chapter 20 (or the last one).
    target = min(19, n_ch - 1)
    page.locator("#chapters button").nth(target).click()
    page.wait_for_function(f"() => document.querySelector('#chapters button.on')?.dataset.ch === '{target}'")
    t = time.time()
    page.wait_for_function(
        """() => { const a = [...document.querySelectorAll('audio')].find(a => !a.paused);
                   return a && a.src.includes('/audio/TARGET/0') && a.currentTime > 0.3; }""".replace("TARGET", str(target)),
        timeout=60000,
    )
    check("jump to a chapter → audio", True, f"{time.time() - t:.1f}s")
    page.screenshot(path=str(OUT / "3-playing.png"))

    # Change the voice of the busiest character.
    rows = page.locator("#cast-list .cast-row")
    if rows.count():
        name = rows.first.get_attribute("data-name")
        sel = rows.first.locator("select[data-voice]")
        before = sel.input_value()
        options = sel.locator("option").evaluate_all("os => os.map(o => o.value)")
        new = next(o for o in options if o != before and not o.startswith("blend:"))
        sel.select_option(new)
        page.wait_for_function("() => document.querySelector('#toast') && !document.querySelector('#toast').hidden")
        cast = page.evaluate("() => fetch(location.origin + '/api/books/' + S.book.id + '/cast').then(r => r.json())")
        got = next(c for c in cast["characters"] if c["name"] == name)
        check("change a character's voice", got["voice"] == new and got["locked"], f"{name}: {before} → {new}")
    else:
        check("change a character's voice", False, "no characters listed")

    # Voice sample button.
    page.locator("#cast .play-sample").first.click()
    t = time.time()
    sample_ok = False
    while time.time() - t < 15 and not sample_ok:
        sample_ok = page.evaluate("() => typeof sample !== 'undefined' && sample.currentTime > 0")
        time.sleep(0.2)
    check("voice sample plays", sample_ok, f"{time.time() - t:.1f}s")

    # Let it play a while, pause, and reopen: it resumes in the same place.
    time.sleep(4)
    page.click("#play")
    time.sleep(2.5)
    pos = page.evaluate("() => ({ci: S.pos.ci, bi: S.pos.bi})")
    page.reload()
    page.click("#launch-app")
    page.wait_for_selector(".book [data-open]")
    page.locator(".book button[data-open]").first.click()
    page.wait_for_selector("#page h1")
    resumed = page.evaluate("() => ({ci: S.pos.ci, bi: S.pos.bi})")
    check("reopen resumes at the same place", resumed == pos, f"{pos} → {resumed}")

    check("no page errors", not errors, "; ".join(errors[:3]))
    browser.close()

failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
