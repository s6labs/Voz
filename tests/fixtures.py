"""Make a novel-like PDF to test against (test-only; uses fpdf2).

It has what real book PDFs have: running heads that alternate between the
book title and the chapter title, page numbers in the footer, words
hyphenated at line ends, paragraphs that cross page breaks, and dialogue
with "said Anna" tags, pronouns and back-and-forth turns.
"""

from __future__ import annotations

import random

from fpdf import FPDF

BOOK_TITLE = "The Lantern Keeper"

NARRATION = [
    "The wind came off the water in long cold breaths, and the old lighthouse groaned against it like a ship at anchor.",
    "Anna climbed the spiral stairs two at a time, counting them under her breath the way her grandmother had taught her.",
    "Below the cliffs the harbour lights trembled, small and uncertain, as though the whole town were holding its breath.",
    "Tom had left the lantern burning in the kitchen window, a habit he never explained and never broke.",
    "Rain drummed on the iron roof, steady as a heartbeat, and somewhere a shutter knocked loose in the dark.",
    "Mrs. Hale kept the ledgers in a tin box beneath the counter, and nobody but she knew the combination.",
    "The extraordinary circumstances of that winter would be talked about in the village for generations afterwards.",
]
DIALOGUE = [
    ('“We should have left before the storm,” said Anna.', "Anna"),
    ('Tom shook his head. “The boats won’t sail in this weather.”', "Tom"),
    ('“Then we wait,” she said quietly.', "Anna"),
    ('“Wait for what?” asked Tom.', "Tom"),
    ('“For the light to turn,” Mr. Grey answered, stepping out of the shadows.', "Mr. Grey"),
    ('Mrs. Hale set down her cup. “You always did talk in riddles, Elias.”', "Mrs. Hale"),
    ('“Riddles keep people listening,” he replied.', "Mr. Grey"),
    ('“Are you coming or not?” Anna asked.', "Anna"),
    ('“I’m coming,” Tom muttered.', "Tom"),
]


def chapter_paragraphs(ci: int, n: int, rng: random.Random) -> list[str]:
    paras = []
    for k in range(n):
        if k % 3 == 2:
            seq = DIALOGUE[(ci + k) % 5: (ci + k) % 5 + 4]
            paras.extend(t for t, _ in seq)
        else:
            sents = [NARRATION[(ci * 3 + k + j) % len(NARRATION)] for j in range(rng.randint(3, 5))]
            paras.append(" ".join(sents))
    return paras


class Book(FPDF):
    def __init__(self):
        super().__init__(format=(432, 648))  # 6 x 9 in
        self.set_auto_page_break(False)
        self.chapter_title = ""
        self.show_head = True
        fonts = "/System/Library/Fonts/Supplemental/"
        self.add_font("Serif", "", fonts + "Times New Roman.ttf")
        self.add_font("Serif", "B", fonts + "Times New Roman Bold.ttf")

    def furniture(self):
        self.set_font("Serif", "", 9)
        if self.show_head:
            head = BOOK_TITLE.upper() if self.page_no() % 2 == 0 else self.chapter_title
            self.set_xy(40, 24)
            self.cell(352, 10, head, align="C")
        self.set_xy(40, 618)
        self.cell(352, 10, str(self.page_no()), align="C")


def make_book(path: str, chapters: int = 25, pages_per: int = 20, outline: bool = False, seed: int = 7) -> dict:
    """Write the PDF; return what a perfect reader should find."""
    rng = random.Random(seed)
    pdf = Book()
    pdf.set_margins(40, 50, 40)
    line_h = 14.5
    top, bottom = 56, 596
    width_chars = 62
    expected = {"chapters": [], "hyphen_words": ["extraordinary", "circumstances", "generations"]}
    for ci in range(chapters):
        title = f"The {['Storm', 'Harbour', 'Ledger', 'Lantern', 'Tide'][ci % 5]} {ci + 1}"
        pdf.chapter_title = title
        pdf.add_page()
        if outline:
            pdf.start_section(f"Chapter {ci + 1}: {title}")
        pdf.show_head = False
        pdf.furniture()
        pdf.set_font("Serif", "B", 16)
        pdf.set_xy(40, 120)
        pdf.cell(352, 20, f"Chapter {ci + 1}", align="C")
        pdf.set_xy(40, 145)
        pdf.cell(352, 20, title, align="C")
        y = 200
        pdf.set_font("Serif", "", 11)
        start_page = pdf.page_no()
        expected["chapters"].append(f"Chapter {ci + 1}: {title}")
        k = 0
        while pdf.page_no() - start_page < pages_per - 1 or y < bottom - 100:
            para = chapter_paragraphs(ci, 40, rng)[k % 40]
            k += 1
            lines = wrap_hyphenated(para, width_chars)
            for li, line in enumerate(lines):
                if y > bottom:
                    if pdf.page_no() - start_page >= pages_per - 1:
                        break
                    pdf.add_page()
                    pdf.show_head = True
                    pdf.furniture()
                    pdf.set_font("Serif", "", 11)
                    y = top
                x = 40 + (14 if li == 0 else 0)
                pdf.set_xy(x, y)
                pdf.cell(352, line_h, line)
                y += line_h
            else:
                continue
            break
    pdf.output(path)
    expected["pages"] = pdf.page_no()
    return expected


def wrap_hyphenated(text: str, width: int) -> list[str]:
    """Wrap text, splitting long words across lines with a hyphen."""
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + 1 + len(w) <= width:
            cur = f"{cur} {w}".strip()
            continue
        room = width - len(cur) - 2
        if len(w) >= 10 and room >= 4:
            cut = min(room, len(w) - 4)
            lines.append(f"{cur} {w[:cut]}-".strip())
            cur = w[cut:]
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


if __name__ == "__main__":
    import sys

    print(make_book(sys.argv[1], outline="--outline" in sys.argv))
