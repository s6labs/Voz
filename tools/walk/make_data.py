"""Test books for the walk (test-only; needs requirements-dev.txt).

    python tools/walk/make_data.py OUT_DIR

Writes small.pdf (3 chapters), outline.pdf (bookmarks), big.pdf (500 pages),
markup.pdf (markup in the title and text), cross-site.pdf (for
the cross-site probe; never imported on purpose), not-a-pdf.pdf (text named .pdf)
and notes.txt. Existing files are kept, so ids stay the same between runs.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fpdf import FPDF  # noqa: E402

from tests.fixtures import make_book  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)


def once(name: str, make) -> None:
    p = out / name
    if not p.exists():
        make(str(p))


once("small.pdf", lambda p: make_book(p, chapters=3, pages_per=2, seed=11))
once("outline.pdf", lambda p: make_book(p, chapters=5, pages_per=3, outline=True, seed=12))
once("cross-site.pdf", lambda p: make_book(p, chapters=2, pages_per=2, seed=99))
once("big.pdf", lambda p: make_book(p, chapters=25, pages_per=20, seed=7))


def markup(p: str) -> None:
    pdf = FPDF(format=(432, 648))
    pdf.add_font("Serif", "", "/System/Library/Fonts/Supplemental/Times New Roman.ttf")
    pdf.set_title('<img src=x onerror="window.__xss=1"> Tales & <b>Things</b>')
    for ci in range(2):
        pdf.add_page()
        pdf.set_font("Serif", "", 16)
        pdf.set_xy(40, 120)
        pdf.cell(352, 20, f"Chapter {ci + 1}", align="C")
        pdf.set_font("Serif", "", 11)
        pdf.set_xy(40, 180)
        body = (
            "The sign over the door read <script>window.__xss=2</script> in painted letters, and nobody "
            "knew who had put it there. Anna looked at it for a long time before she went inside.\n"
            "“<img src=x onerror=window.__xss=3> is not a name,” said Anna.\n"
            "“It is mine,” Tom answered, and he smiled at the <b>bold</b> joke.\n"
        ) * 3
        pdf.multi_cell(352, 15, body)
    pdf.output(p)


once("markup.pdf", markup)
once("not-a-pdf.pdf", lambda p: Path(p).write_text("This is a plain text file with a .pdf name.\n"))
once("notes.txt", lambda p: Path(p).write_text("Not a book.\n"))
print("ok")
