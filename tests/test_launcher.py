"""The Desktop icon's launcher must hand off and quit at once.

If its `do shell script` keeps waiting on the app it started, the applet never
quits and every PDF dropped on the icon afterwards is queued behind it and lost.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS launcher")


def launcher(fake_py: Path) -> str:
    env = dict(os.environ, VOZ_PY=str(fake_py), VOZ_PRINT_LAUNCHER="1")
    return subprocess.run(["bash", str(ROOT / "scripts/make_app.sh")], env=env,
                          capture_output=True, text=True, check=True).stdout


def test_both_handlers_background_only_the_app(tmp_path):
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    text = launcher(fake)
    shells = [l for l in text.splitlines() if l.strip().startswith("do shell script")]
    assert len(shells) == 2                      # on run, on open
    for line in shells:
        assert '" && (nohup "' in line and '2>&1 < /dev/null &)"' in line


def test_run_handler_returns_while_the_app_keeps_running(tmp_path):
    marker = tmp_path / "started"
    fake = tmp_path / "python"   # stands in for the app: stays up 30 s
    fake.write_text(f"#!/bin/sh\necho $$ > '{marker}'\nexec sleep 30\n")
    fake.chmod(0o755)
    script = tmp_path / "launcher.applescript"
    script.write_text(launcher(fake))
    t = time.monotonic()
    subprocess.run(["osascript", str(script)], check=True, timeout=15)
    took = time.monotonic() - t
    try:
        for _ in range(50):
            if marker.exists() and marker.read_text().strip():
                break
            time.sleep(0.1)
        pid = int(marker.read_text())
        os.kill(pid, 0)                          # the "app" is still running
        assert took < 5, f"launcher waited {took:.1f}s for the app"
    finally:
        if marker.exists() and marker.read_text().strip():
            try:
                os.kill(int(marker.read_text()), 15)
            except ProcessLookupError:
                pass
