"""Split a chapter into narration and quotes, then into playable blocks.

A chapter becomes paragraphs of spans. A span is narration (``q`` is None)
or one quote (``q`` is the quote's number in the chapter). Every span also
names the block it is played in (``b``). A block is about 20-45 seconds of
speech, so playback can start after the first one is rendered.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

BLOCK_CHARS = 380  # about 25 s of speech: renders in about 5 s on an M4
# The first passages of a chapter are shorter, so playback starts fast and
# the renderer gets ahead before a full-size passage is needed.
RAMP = (110, 220, 320)
SENT_SPLIT = re.compile(r"(?<=[.!?…])([\"”’')\]]*)\s+(?=[\"“‘'(\[]?[A-Z0-9])")
ABBREV = re.compile(
    r"\b(Mr|Mrs|Ms|Dr|St|Sr|Jr|Prof|Capt|Col|Gen|Lt|Sgt|Rev|Mt|vs|etc|No|Vol|Fig|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.$"
)


@dataclass
class Quote:
    id: int
    text: str
    para: int
    before: str
    after: str
    cont: int | None  # the quote this one continues (multi-paragraph speech)


def detect_style(paragraphs: list[str]) -> str:
    """'double' or 'single' quotes for this book."""
    joined = "\n".join(paragraphs[:400])
    double = joined.count("“") + joined.count('"')
    single_open = len(re.findall(r"(?:^|[\s(\[—–-])[‘'](?=[A-Za-z])", joined))
    return "single" if single_open > double * 2 and single_open > 5 else "double"


def split_quotes(para: str, style: str) -> tuple[list[tuple[str, bool]], bool]:
    """Split one paragraph into (text, is_quote) pieces.

    Returns the pieces and whether a quote was still open at the end (the
    speaker carries on in the next paragraph).
    """
    pieces: list[tuple[str, bool]] = []
    buf = ""
    inside = False
    n = len(para)
    i = 0
    while i < n:
        ch = para[i]
        prev = para[i - 1] if i else " "
        nxt = para[i + 1] if i + 1 < n else " "
        opening = closing = False
        if style == "double":
            if ch == "“":
                opening = True
            elif ch == "”":
                closing = True
            elif ch == '"':
                opening, closing = (not inside), inside
        else:
            if ch in "‘'" and not inside and (prev.isspace() or prev in "([—–-" or i == 0) and nxt.isalnum():
                opening = True
            elif ch in "’'" and inside and not nxt.isalpha() and not (prev.isspace()):
                # an apostrophe inside a word (don’t) is not a close
                closing = True
        if opening and not inside:
            if buf.strip():
                pieces.append((buf, False))
            buf = ch
            inside = True
        elif closing and inside:
            buf += ch
            pieces.append((buf, True))
            buf = ""
            inside = False
        else:
            buf += ch
        i += 1
    open_at_end = inside
    if buf.strip():
        pieces.append((buf, inside))
    # A quote mark with no words in it is not a quote.
    pieces = [(t, q and bool(re.search(r"[A-Za-z0-9]", t))) for t, q in pieces]
    return _merge(pieces), open_at_end


def _merge(pieces: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for t, q in pieces:
        if out and not q and not out[-1][1]:
            out[-1] = (out[-1][0] + t, False)
        else:
            out.append((t, q))
    return out


def sentences(text: str) -> list[str]:
    """Split text into sentences, keeping closing quotes with their sentence."""
    parts: list[str] = []
    last = 0
    for m in SENT_SPLIT.finditer(text):
        end = m.end(1)
        chunk = text[last:end]
        if ABBREV.search(chunk.rstrip("\"”’')] ")):
            continue
        parts.append(chunk)
        last = m.end()
    tail = text[last:]
    if tail.strip():
        parts.append(tail)
    out: list[str] = []
    for p in parts:
        # very long run-on sentences are cut at a comma or dash
        while len(p) > BLOCK_CHARS:
            cut = max(p.rfind(", ", 0, BLOCK_CHARS), p.rfind("; ", 0, BLOCK_CHARS), p.rfind(" — ", 0, BLOCK_CHARS))
            if cut < 100:
                cut = p.rfind(" ", 0, BLOCK_CHARS)
            if cut < 50:
                cut = BLOCK_CHARS
            out.append(p[: cut + 1])
            p = p[cut + 1:]
        if p.strip():
            out.append(p)
    return out


def _clause_split(text: str, limit: int) -> tuple[str, str]:
    """Cut text at the clause break nearest to ``limit`` characters."""
    best = -1
    for m in re.finditer(r"[,;:—–]\s", text):
        if m.end() <= limit * 1.2:
            best = m.end()
    if best < 40 or len(text) - best < 40:
        return text, ""
    return text[:best], text[best:]


def build_chapter(title: str, paragraphs: list[str], style: str) -> dict:
    """Return the chapter structure stored on disk and sent to the reader view."""
    paras_out: list[list[dict]] = []
    quotes: list[Quote] = []
    carry_open: int | None = None  # quote id left open by the previous paragraph

    # The chapter title is read first, by the narrator.
    all_paras = [title] + paragraphs
    for pi, para in enumerate(all_paras):
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        if pi == 0:
            paras_out.append([{"t": para, "q": None, "h": True}])
            continue
        pieces, open_at_end = split_quotes(para, style)
        spans: list[dict] = []
        first_quote_here = True
        for k, (text, is_q) in enumerate(pieces):
            if is_q:
                qid = len(quotes)
                before = pieces[k - 1][0] if k and not pieces[k - 1][1] else ""
                after = pieces[k + 1][0] if k + 1 < len(pieces) and not pieces[k + 1][1] else ""
                cont = carry_open if (first_quote_here and k == 0 and carry_open is not None) else None
                quotes.append(Quote(qid, text, len(paras_out), before[-160:], after[:160], cont))
                spans.append({"t": text, "q": qid})
                first_quote_here = False
            else:
                spans.append({"t": text, "q": None})
        carry_open = quotes[-1].id if open_at_end and quotes and spans and spans[-1]["q"] is not None else None
        paras_out.append(spans)

    # Split spans into sentences, then pack sentences into blocks.
    block = 0
    size = 0
    final: list[list[dict]] = []
    for spans in paras_out:
        new_spans: list[dict] = []
        for sp in spans:
            if sp.get("h"):
                # the heading opens the first passage; it is short, so it
                # does not count against that passage's size
                new_spans.append({"t": sp["t"], "q": None, "b": block, "h": True})
                continue
            pieces = sentences(sp["t"])
            while pieces:
                sent = pieces.pop(0)
                limit = RAMP[block] if block < len(RAMP) else BLOCK_CHARS
                if block < len(RAMP) and len(sent) > limit * 1.4:
                    # a long opening sentence: cut it at a clause so the
                    # first passages stay short and playback starts fast
                    head, tail = _clause_split(sent, limit)
                    if tail:
                        sent = head
                        pieces.insert(0, tail)
                if size and size + len(sent) > limit:
                    block += 1
                    size = 0
                new_spans.append({"t": sent, "q": sp["q"], "b": block})
                size += len(sent)
        final.append(new_spans)
    nblocks = (max((s["b"] for p in final for s in p), default=-1) + 1) if final else 0
    return {
        "title": title,
        "paragraphs": final,
        "quotes": [q.__dict__ for q in quotes],
        "nblocks": nblocks,
    }


def speakable(text: str) -> str:
    """The words to send to the voice: no quote marks, dashes read as pauses."""
    t = re.sub(r"[“”\"‘’](?=\s|$|[.,;:!?…])|(?<=\s)[“”\"‘’]|^[“”\"‘’]", "", text)
    t = t.replace("—", ", ").replace("–", ", ").replace("…", "...")
    t = re.sub(r"[*_#|<>{}\[\]]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^[,;:\s]+", "", t)
    return t


def index_blocks(chapter: dict) -> list[list[tuple]]:
    """For each block: [(quote id or None, text, starts a paragraph, is heading)]."""
    blocks: list[list[tuple]] = [[] for _ in range(chapter.get("nblocks", 0))]
    for para in chapter["paragraphs"]:
        for k, sp in enumerate(para):
            b = sp["b"]
            while b >= len(blocks):
                blocks.append([])
            blocks[b].append((sp["q"], sp["t"], k == 0, bool(sp.get("h"))))
    return blocks


def block_runs(chapter: dict, block: int) -> list[tuple[int | None, str, bool]]:
    """(quote id or None, text, starts a new paragraph) for one block."""
    idx = chapter.get("_blocks")
    if idx is None:
        idx = index_blocks(chapter)
    if block >= len(idx):
        return []
    return [(q, t, first) for q, t, first, _ in idx[block]]


def block_is_heading(chapter: dict, block: int) -> bool:
    idx = chapter.get("_blocks") or index_blocks(chapter)
    return block < len(idx) and any(h for *_, h in idx[block])
