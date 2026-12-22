"""Turn a PDF into clean chapters of paragraphs.

Steps: read each page's text (pypdfium2), drop running headers, footers and
page numbers, rejoin hyphenated words, reflow lines into paragraphs, then cut
the book into chapters from the PDF's bookmarks, from chapter headings, or
failing both, into sections of ten pages.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

import pypdfium2 as pdfium

ProgressFn = Callable[[int, int], None]

# A heading that starts a chapter. Matched against a short line on its own.
_NUM_WORD = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen"
    r"|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
)
_NUMBER = rf"(?:\d{{1,3}}|[ivxlcdm]{{1,7}}|{_NUM_WORD}(?:[\s-]{_NUM_WORD})?)"
HEADING_RE = re.compile(
    rf"^(?:(?:chapter|chap\.|part|book)\s+{_NUMBER}\b\.?|(?:prologue|epilogue|interlude|afterword|introduction|preface|foreword)\b\.?)"
    r"(?P<rest>\s*[:.\-–—]?\s*.{0,60})$",
    re.IGNORECASE,
)
ROMAN_RE = re.compile(r"^(?=[IVXLC])M*(C[MD]|D?C{0,3})(X[CL]|L?X{0,3})(I[XV]|V?I{0,3})\.?$")
PAGE_NUM_RE = re.compile(r"^(page\s*)?[\divxlc]{1,6}(\s*(of|/)\s*\d+)?$", re.IGNORECASE)
TERMINAL = ('.', '!', '?', '"', '”', "’", "'", ':', ';', '…', ')', '—')


@dataclass
class Chapter:
    title: str
    paragraphs: list[str] = field(default_factory=list)
    start_page: int = 0


@dataclass
class Book:
    title: str
    pages: int
    chapters: list[Chapter]
    empty_pages: list[int]
    chapter_source: str  # "bookmarks" | "headings" | "pages"


def _norm(line: str) -> str:
    return re.sub(r"\d+", "#", line.strip().lower())


class Line(str):
    """A line of text that remembers where it sits on the page.

    x: left edge in points; y: top edge from the page top as a fraction of
    the page height (0 = top, 1 = bottom); h: character height in points.
    """

    x: float | None = None
    y: float | None = None
    h: float | None = None

    def __new__(cls, text: str, x=None, y=None, h=None):
        obj = super().__new__(cls, text)
        obj.x, obj.y, obj.h = x, y, h
        return obj


def _clean_chars(text: str) -> str:
    # pdfium marks a hyphen at a line end as \x02; also drop soft hyphens,
    # ligatures, form feeds and other control characters.
    text = text.replace("\x02", "-").replace("\xad", "")
    text = text.replace("\ufb01", "fi").replace("\ufb02", "fl").replace("\ufb00", "ff")
    text = text.replace("\ufb03", "ffi").replace("\ufb04", "ffl")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f\ufffe\uffff]", "", text)


def _page_lines(page) -> list[Line]:
    tp = page.get_textpage()
    try:
        raw = tp.get_text_range()
        height = page.get_height() or 1.0
        exact = len(raw) == tp.count_chars()
        lines: list[Line] = []
        for m in re.finditer(r"[^\r\n]+", raw):
            seg = m.group()
            text = _clean_chars(seg).rstrip()
            if not text.strip():
                continue
            x = y = h = None
            if exact:
                i = m.start() + (len(seg) - len(seg.lstrip()))
                try:
                    left, bottom, right, top = tp.get_charbox(i)
                    x, y, h = left, 1.0 - top / height, top - bottom
                except Exception:
                    pass
            lines.append(Line(text.strip(), x, y, h))
        return lines
    finally:
        tp.close()


def read_pages(path: str, progress: ProgressFn | None = None) -> tuple[list[list[Line]], list[tuple[int, str]], str]:
    """Return lines per page, the bookmark list (page, title) and the PDF title."""
    pdf = pdfium.PdfDocument(path)
    try:
        n = len(pdf)
        pages: list[list[Line]] = []
        for i in range(n):
            page = pdf[i]
            pages.append(_page_lines(page))
            page.close()
            if progress and (i % 10 == 0 or i == n - 1):
                progress(i + 1, n)
        toc = _bookmarks(pdf)
        meta_title = ""
        try:
            meta_title = (pdf.get_metadata_dict().get("Title") or "").strip()
        except Exception:
            pass
        return pages, toc, meta_title
    finally:
        pdf.close()


def _bookmarks(pdf) -> list[tuple[int, str]]:
    items = []
    try:
        for bm in pdf.get_toc():
            dest = bm.get_dest()
            idx = dest.get_index() if dest is not None else None
            title = (bm.get_title() or "").strip()
            if idx is None or not title:
                continue
            items.append((bm.level, idx, title))
    except Exception:
        return []
    if not items:
        return []
    # Pick the shallowest level that holds at least 3 bookmarks: a book whose
    # only top bookmark is its own title keeps its chapters one level down.
    by_level = Counter(lvl for lvl, _, _ in items)
    level = min((l for l, c in by_level.items() if c >= 3), default=None)
    if level is None:
        return []
    chosen = [(idx, title) for lvl, idx, title in items if lvl == level]
    chosen.sort(key=lambda x: x[0])
    return chosen


EDGE = 0.10  # top and bottom tenth of the page hold running heads and folios


def _edge_lines(lines: list[Line]) -> list[Line]:
    """Lines in the page margins, set apart from the text block.

    A running head sits near the top edge with extra space under it; a
    folio near the bottom with extra space above it. Body lines that merely
    start high on the page are not edge lines. Without positions: the
    first and last two lines.
    """
    if not lines or not all(l.y is not None for l in lines):
        return lines[:2] + lines[-2:]
    ys = sorted(l.y for l in lines)
    steps = [b - a for a, b in zip(ys, ys[1:]) if b - a > 0.002]
    # a page pdfium returns as a few long lines has no spacing to measure
    body = statistics.median(steps) if len(steps) >= 4 else 0.025
    by_y = sorted(lines, key=lambda l: l.y)

    def apart(l: Line) -> bool:
        others = [abs(o.y - l.y) for o in lines if o is not l and abs(o.y - l.y) > 0.002]
        return (min(others) if others else 1.0) > 1.3 * body

    out: list[Line] = []
    # the outermost line at the top and at the bottom, wherever the text
    # block sits on the page, plus anything set apart inside the margins
    for l in (by_y[0], by_y[-1]):
        if apart(l) and all(o is not l for o in out):
            out.append(l)
    for l in lines:
        if (l.y < EDGE or l.y > 1 - EDGE) and all(o is not l for o in out) and apart(l):
            out.append(l)
    return out


def find_furniture(pages: list[list[Line]]) -> set[str]:
    """Running headers/footers: edge lines that repeat across many pages.

    A running head sits at the same height on every page it is on, so when
    positions are known, repeats only count at a steady height. That keeps
    a short last line like "she said." at the foot of a page from being
    mistaken for a footer.
    """
    hits: dict[str, list[tuple[int, float | None]]] = {}
    text_pages = 0
    for pi, lines in enumerate(pages):
        if not lines:
            continue
        text_pages += 1
        seen = set()
        for l in _edge_lines(lines):
            k = _norm(l)
            if k and k not in seen and len(k) < 120:
                seen.add(k)
                hits.setdefault(k, []).append((pi, l.y))

    def steady(group: list[tuple[int, float | None]]) -> list[int]:
        ys = [y for _, y in group if y is not None]
        if len(ys) < len(group):
            return [p for p, _ in group]
        mid = statistics.median(ys)
        return [p for p, y in group if abs(y - mid) < 0.012]

    furniture = set()
    for k, group in hits.items():
        pages_at = steady(group)
        if len(pages_at) >= max(3, int(0.2 * text_pages)):
            furniture.add(k)
        elif len(pages_at) >= 3:
            # Chapter running heads repeat only inside their chapter: three
            # hits within 12 pages counts.
            if any(pages_at[i + 2] - pages_at[i] <= 12 for i in range(len(pages_at) - 2)):
                furniture.add(k)
    return furniture


def is_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 70:
        return False
    m = HEADING_RE.match(s)
    if m:
        rest = m.group("rest").strip(" :.-–—")
        # "Chapter 1 was the hardest to write." is a sentence, not a heading
        return not rest or not s.endswith((".", ",", ";", "!", "?")) and len(rest.split()) <= 9
    if ROMAN_RE.match(s) and len(s) <= 6:
        return True
    return False


def _in_zone(l: Line) -> bool:
    return l.y is not None and (l.y < EDGE or l.y > 1 - EDGE)


def strip_page(lines: list[Line], furniture: set[str], keep_heading: bool) -> list[Line]:
    """Drop running heads, folios and page numbers from the page margins."""
    edges = {id(l) for l in _edge_lines(lines)}
    ends = {id(lines[0]), id(lines[-1])} if lines else set()
    out = []
    for l in lines:
        if PAGE_NUM_RE.match(l.strip()) and (_in_zone(l) or id(l) in ends or id(l) in edges):
            continue
        if id(l) in edges and _norm(l) in furniture and not (keep_heading and is_heading(l)):
            continue
        out.append(l)
    return out


def reflow(lines: list[Line]) -> list[str]:
    """Join visual lines into paragraphs.

    A new paragraph starts at an indented first line, after a bigger than
    usual gap between lines, after a short line (the last line of a
    paragraph), and around headings.
    """
    if not lines:
        return []
    lengths = [len(l) for l in lines if len(l) > 20]
    full = statistics.median(lengths) if lengths else 60
    has_pos = all(l.x is not None and l.y is not None for l in lines)
    margin = gap = None
    if has_pos:
        xs = Counter(round(l.x) for l in lines if len(l) > 0.6 * full)
        margin = xs.most_common(1)[0][0] if xs else min(l.x for l in lines)
        steps = [b.y - a.y for a, b in zip(lines, lines[1:]) if 0 < b.y - a.y < 0.1]
        gap = statistics.median(steps) if steps else None
    paras: list[str] = []
    cur = ""
    prev: Line | None = None
    for line in lines:
        text = line.strip()
        heading = is_heading(text)
        new_para = not cur
        if not new_para and (heading or (prev is not None and is_heading(prev))):
            new_para = True
        if not new_para and has_pos and margin is not None:
            body_size = (line.h or 8)
            if (line.x - margin > 0.8 * body_size and len(text) < full * 1.05
                    and prev is not None and prev.strip().endswith(TERMINAL)):
                new_para = True  # indented first line (not lines beside a drop cap)
            elif gap and prev is not None:
                # pdfium joins a hyphenated word's two lines into one long
                # line, so that line spans two line heights
                spans = max(1, round(len(prev) / full)) if len(prev) > 1.25 * full else 1
                if line.y - prev.y > (spans + 0.45) * gap:
                    new_para = True  # blank space between paragraphs
        if not new_para and prev is not None:
            p = prev.strip()
            if len(p) < 0.75 * full and not p.endswith("-"):
                new_para = True  # the previous line was a paragraph's last
        # a drop cap: "I" on its own, then "t is a truth universally ..."
        if cur and re.fullmatch(r"[‘“'\"]?[A-Z]", cur) and text[:1].islower():
            cur = cur + text
            prev = line
            continue
        if new_para:
            if cur:
                paras.append(cur)
            cur = text
        else:
            cur = join_lines(cur, text)
        prev = line
    if cur:
        paras.append(cur)
    return paras


def join_lines(a: str, b: str) -> str:
    if re.search(r"[A-Za-z]-$", a) and b[:1].islower():
        return a[:-1] + b
    if a.endswith("-") and b[:1].islower():
        return a[:-1] + b
    return a + " " + b


def _join_across_pages(prev: list[str], nxt: list[str]) -> None:
    """A paragraph cut by a page break continues on the next page."""
    if not prev or not nxt:
        return
    last = prev[-1]
    first = nxt[0]
    if is_heading(first) or is_heading(last):
        return
    if not last.endswith(TERMINAL) or (first[:1].islower()):
        prev[-1] = join_lines(last, first)
        nxt.pop(0)


def extract(path: str, progress: ProgressFn | None = None, fallback_title: str = "") -> Book:
    pages, toc, meta_title = read_pages(path, progress)
    n = len(pages)
    empty = [i for i, lines in enumerate(pages) if sum(len(l.strip()) for l in lines) < 20]
    furniture = find_furniture(pages)

    page_paras: list[list[str]] = []
    for lines in pages:
        page_paras.append(reflow(strip_page(lines, furniture, keep_heading=True)))
    # Join paragraphs cut by page breaks. A page that is one long paragraph
    # empties into the page before, so the join carries on from there.
    last = None
    for j in range(n):
        if not page_paras[j]:
            continue
        if last is not None:
            _join_across_pages(page_paras[last], page_paras[j])
        if page_paras[j]:
            last = j

    # flat list of (page, paragraph)
    flat = [(pi, p) for pi, ps in enumerate(page_paras) for p in ps]
    title = meta_title or fallback_title or "Untitled book"

    chapters: list[Chapter] = []
    source = "pages"
    if len(toc) >= 2:
        chapters = _split_by_bookmarks(flat, toc)
        source = "bookmarks"
    if len(chapters) < 2:
        chapters = _split_by_headings(flat)
        source = "headings"
    if len(chapters) < 2:
        chapters = _split_by_pages(flat, 10)
        source = "pages"
    chapters = [c for c in chapters if any(p.strip() for p in c.paragraphs)]
    return Book(title=title, pages=n, chapters=chapters, empty_pages=empty, chapter_source=source)


def _split_by_bookmarks(flat: list[tuple[int, str]], toc: list[tuple[int, str]]) -> list[Chapter]:
    chapters: list[Chapter] = []
    starts = []  # index into flat where each bookmark starts
    for page, title in toc:
        idx = next((i for i, (pi, _) in enumerate(flat) if pi >= page), len(flat))
        # move to the paragraph that is the title itself, if it is on that page
        key = re.sub(r"\W+", " ", title.lower()).strip()
        if idx < len(flat) and key:
            p0 = flat[idx][0]
            for j in range(idx, min(idx + 6, len(flat))):
                if flat[j][0] != p0:
                    break
                if key[:30] in re.sub(r"\W+", " ", flat[j][1].lower()):
                    idx = j
                    break
        starts.append((idx, title, page))
    if starts and starts[0][0] > 0:
        front = [p for _, p in flat[: starts[0][0]]]
        if sum(len(p) for p in front) > 300:
            chapters.append(Chapter("Opening pages", front, 0))
    for k, (idx, title, page) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(flat)
        paras = [p for _, p in flat[idx:end]]
        # drop the heading lines that repeat the bookmark ("Chapter 1", "The Storm")
        tkey = re.sub(r"\W+", "", title.lower())
        while paras and len(paras[0]) < 80 and (
            _same(paras[0], title) or (re.sub(r"\W+", "", paras[0].lower()) or "#") in tkey
        ):
            paras = paras[1:]
        chapters.append(Chapter(title, paras, page))
    return chapters


def _same(a: str, b: str) -> bool:
    na = re.sub(r"\W+", "", a.lower())
    nb = re.sub(r"\W+", "", b.lower())
    return bool(na) and (na == nb or (len(na) < 80 and nb.startswith(na)))


def _split_by_headings(flat: list[tuple[int, str]]) -> list[Chapter]:
    chapters: list[Chapter] = []
    cur: Chapter | None = None
    front: list[str] = []
    i = 0
    while i < len(flat):
        page, para = flat[i]
        if is_heading(para):
            title = para.strip()
            # "Chapter 1" followed by a short title line: "The Boy Who Lived"
            if i + 1 < len(flat):
                nxt = flat[i + 1][1].strip()
                if (
                    len(nxt) < 60
                    and not nxt.endswith((".", ",", ";"))
                    and not is_heading(nxt)
                    and nxt[:1] not in '"“‘\''
                    and len(nxt.split()) <= 8
                ):
                    title = f"{title}: {nxt}" if not title.endswith((":", ".")) else f"{title} {nxt}"
                    i += 1
            cur = Chapter(title, [], page)
            chapters.append(cur)
        elif cur is None:
            front.append(para)
        else:
            cur.paragraphs.append(para)
        i += 1
    if front and sum(len(p) for p in front) > 300 and chapters:
        chapters.insert(0, Chapter("Opening pages", front, 0))
    # A heading with nothing under it (a table of contents line) is dropped.
    return [c for c in chapters if sum(len(p) for p in c.paragraphs) > 0]


def _split_by_pages(flat: list[tuple[int, str]], per: int) -> list[Chapter]:
    chapters: dict[int, Chapter] = {}
    for page, para in flat:
        k = page // per
        if k not in chapters:
            chapters[k] = Chapter(f"Pages {k * per + 1}–{(k + 1) * per}", [], k * per)
        chapters[k].paragraphs.append(para)
    return [chapters[k] for k in sorted(chapters)]
