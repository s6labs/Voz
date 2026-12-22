"""Voz: drop a PDF, hear the story.

  python app.py                 open the window
  python app.py --open a.pdf    open the window with a book (or hand the
                                book to the window that is already open)
  python app.py --server        no window: serve http://127.0.0.1:<port>
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from reader import __version__, env  # noqa: E402
from reader import library as L  # noqa: E402

PORT_FILE = L.HOME / "port"
LOG_DIR = Path.home() / "Library" / "Logs"


def _post(url: str, data: dict, timeout: float = 5) -> dict:
    req = urllib.request.Request(url, data=json.dumps(data).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def running_port() -> int | None:
    """The port of a Voz that is already running, if any."""
    try:
        port = int(PORT_FILE.read_text().strip())
    except (FileNotFoundError, ValueError):
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            if json.loads(r.read()).get("app") in ("voz", "story-reader"):
                return port
    except Exception:
        return None
    return None


def free_port(preferred: int = 7321) -> int:
    for p in (preferred, 0):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            port = s.getsockname()[1]
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def start_server(port: int):
    import uvicorn

    import server

    config = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(config)
    t = threading.Thread(target=srv.run, daemon=True, name="uvicorn")
    t.start()
    for _ in range(100):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=0.5):
                break
        except Exception:
            time.sleep(0.1)
    L.ensure_dirs()
    PORT_FILE.write_text(str(port))
    return srv, server


def _brand_process() -> None:
    """Show "Voz" and its icon in the Dock and menu bar, not "Python"."""
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle

        info = NSBundle.mainBundle().infoDictionary()
        info["CFBundleName"] = "Voz"
        icon = ROOT / "web" / "icon.png"
        if icon.exists():
            NSApplication.sharedApplication().setApplicationIconImage_(
                NSImage.alloc().initWithContentsOfFile_(str(icon)))
    except Exception:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Voz: drop a PDF, hear the story.")
    ap.add_argument("--open", nargs="*", default=[], help="PDF files to open")
    ap.add_argument("--server", action="store_true", help="serve without a window")
    ap.add_argument("--port", type=int, default=7321)
    ap.add_argument("--version", action="version", version=f"Voz {__version__}")
    args = ap.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_DIR / "Voz.log")]
        # The Desktop icon already sends output to this same file: echo to the
        # console only when run from a terminal, or every line is logged twice.
        + ([logging.StreamHandler()] if sys.stderr.isatty() else []),
    )
    files = [str(Path(f).expanduser().resolve()) for f in args.open]

    port = running_port()
    if port and not args.server:
        # Hand the books to the open window and leave.
        for f in files:
            try:
                _post(f"http://127.0.0.1:{port}/api/open-path", {"path": f})
            except Exception as e:
                logging.error("could not hand %s to the running reader: %s", f, e)
        try:
            _post(f"http://127.0.0.1:{port}/api/show", {})
        except Exception:
            pass
        return

    port = free_port(args.port)
    srv, server = start_server(port)
    for f in files:
        try:
            _post(f"http://127.0.0.1:{port}/api/open-path", {"path": f})
        except Exception as e:
            logging.error("could not open %s: %s", f, e)

    url = f"http://127.0.0.1:{port}/"
    if args.server:
        print(f"Voz at {url}", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        return

    import webview

    _brand_process()
    window = webview.create_window(
        "Voz", url, width=1320, height=860, min_size=(900, 600), background_color="#F6F1E7",
    )

    def show():
        try:
            window.restore()
            window.show()   # (evaluate_js would be refused: it uses eval, and the CSP forbids it)
        except Exception:
            pass

    server.window_hooks["show"] = show
    # Test only: photograph and measure the real window, then quit (tools/window_check.py).
    check_dir = env("WINDOW_CHECK")
    check = {}
    if check_dir:
        sys.path.insert(0, str(ROOT / "tools"))
        import window_check

        check = {"func": window_check.run, "args": (window, check_dir)}
    try:
        webview.start(private_mode=False, storage_path=str(L.HOME / "webview"), **check)
    finally:
        try:
            if PORT_FILE.read_text().strip() == str(port):
                PORT_FILE.unlink()
        except FileNotFoundError:
            pass
        srv.should_exit = True
        os._exit(0)


if __name__ == "__main__":
    main()
