"""Every test run gets its own library and export folder, set before any Voz
module is imported: importing reader.library would otherwise use (and, for a
Story Reader library, move) the real one in ~/Library/Application Support."""

import os
import tempfile

_scratch = tempfile.mkdtemp(prefix="voz-tests-")
os.environ["VOZ_HOME"] = os.path.join(_scratch, "home")
os.environ["VOZ_EXPORT_DIR"] = os.path.join(_scratch, "export")
os.environ.setdefault("VOZ_NO_WARMUP", "1")
