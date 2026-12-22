"""Voz tests. Run: .venv/bin/python -m pytest -q"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from reader import cast as C
from reader import segment
from reader import voices as V
from reader.pdf_extract import extract, is_heading
from tests.fixtures import DIALOGUE, make_book

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def book_pdf(tmp_path_factory) -> tuple[str, dict]:
    p = tmp_path_factory.mktemp("pdf") / "book.pdf"
    return str(p), make_book(str(p))


@pytest.fixture(scope="session")
def outline_pdf(tmp_path_factory) -> tuple[str, dict]:
    p = tmp_path_factory.mktemp("pdf") / "outline.pdf"
    return str(p), make_book(str(p), chapters=6, pages_per=8, outline=True)


# ------------------------------------------------------------- extraction
def test_500_pages_fast_and_clean(book_pdf):
    path, expected = book_pdf
    assert expected["pages"] == 500
    t = time.time()
    book = extract(path)
    assert time.time() - t < 10
    assert book.pages == 500
    assert [c.title for c in book.chapters] == expected["chapters"]
    paras = [p for c in book.chapters for p in c.paragraphs]
    text = " ".join(paras)
    assert "LANTERN KEEPER" not in text                     # running heads gone
    assert not re.search(r"(?<![\w,])\b\d{1,3}\b(?![\w:])", text)  # page numbers gone
    assert not re.search(r"\w- \w", text)                    # hyphenation joined
    for w in expected["hyphen_words"]:
        assert w in text
    # every paragraph is whole: none starts mid-sentence or stops mid-sentence
    assert not [p for p in paras if p[:1].islower()]
    # (the fixture cuts each chapter's last paragraph off when its pages run out)
    inner = [p for c in book.chapters for p in c.paragraphs[:-1]]
    assert not [p for p in inner if not re.search(r"[.!?”]$", p)]


def test_bookmarks_give_chapters(outline_pdf):
    path, expected = outline_pdf
    book = extract(path)
    assert book.chapter_source == "bookmarks"
    assert [c.title for c in book.chapters] == expected["chapters"]
    # the heading lines are not read twice
    assert not book.chapters[0].paragraphs[0].startswith(("Chapter", "The Storm"))


@pytest.mark.parametrize("line,ok", [
    ("Chapter 1", True), ("CHAPTER ONE", True), ("Chapter Twenty-One", True), ("Chapter 3: The Storm", True),
    ("Prologue", True), ("IV", True), ("Part of the problem was him", False),
    ("Chapter 1 was the hardest to write.", False), ("The end.", False),
])
def test_headings(line, ok):
    assert is_heading(line) is ok


# ---------------------------------------------------------------- quotes
def test_double_quotes_and_tags():
    ch = segment.build_chapter("One", ['“Are you coming?” she asked, laughing. “It’s late.”', "He nodded."], "double")
    qs = ch["quotes"]
    assert [q["text"] for q in qs] == ["“Are you coming?”", "“It’s late.”"]
    assert qs[0]["after"].startswith(" she asked")


def test_single_quotes_keep_apostrophes():
    para = "‘Don’t keep coughing so, Kitty,’ said Mrs. Bennet. ‘Have a little compassion on my nerves.’"
    pieces, open_end = segment.split_quotes(para, "single")
    quotes = [t for t, q in pieces if q]
    assert quotes == ["‘Don’t keep coughing so, Kitty,’", "‘Have a little compassion on my nerves.’"]
    assert not open_end


def test_multi_paragraph_speech_continues():
    paras = ["“It began long ago,” said Mr. Grey. “Before the lighthouse,", "“before the town, before any of us.”"]
    ch = segment.build_chapter("One", paras, "double")
    assert ch["quotes"][-1]["cont"] == ch["quotes"][-2]["id"]
    sp = C.rules_speakers(ch, {})
    assert sp[ch["quotes"][-1]["id"]] == "Mr. Grey"


def test_blocks_ramp_and_cover_everything():
    paras = [f"Sentence number {i} is here and it is long enough to count." for i in range(200)]
    ch = segment.build_chapter("Chapter 9", paras, "double")
    idx = segment.index_blocks(ch)
    sizes = [sum(len(t) for _, t, _, _ in b) for b in idx]
    assert idx[0][0][3] is True                            # the heading opens the first passage
    assert sizes[0] - len("Chapter 9") <= segment.RAMP[0] + 80   # short first passage
    assert sizes[1] <= segment.RAMP[1] + 80
    assert max(sizes) <= segment.BLOCK_CHARS + 80
    spoken = "".join(t for b in idx for _, t, _, _ in b)
    assert spoken.count("Sentence number") == 200


def test_long_opening_sentence_is_cut_at_a_clause():
    long = ("It is a truth universally acknowledged, that a single man in possession of a good fortune, "
            "must be in want of a wife, and however little known the feelings or views of such a man may be "
            "on his first entering a neighbourhood, this truth is so well fixed in the minds of the "
            "surrounding families, that he is considered the rightful property of some one or other of their daughters.")
    ch = segment.build_chapter("Chapter 1", [long, "Next."], "double")
    idx = segment.index_blocks(ch)
    first = sum(len(t) for _, t, _, h in idx[0] if not h)
    assert first <= segment.RAMP[0] * 1.3
    assert "".join(t for b in idx for _, t, _, h in b if not h).replace(" ", "") == (long + "Next.").replace(" ", "")


def test_speakable_strips_marks():
    assert segment.speakable("“Wait—what?” she said…") == "Wait, what? she said..."


# --------------------------------------------------------------- speakers
def test_rules_on_fixture(book_pdf):
    path, _ = book_pdf
    book = extract(path)
    chs = [segment.build_chapter(c.title, c.paragraphs, "double") for c in book.chapters[:5]]
    truth = {re.sub(r"\s+", "", t): n for t, n in DIALOGUE}
    right = total = 0
    g: dict = {}
    for ch in chs:
        sp = C.rules_speakers(ch, g)
        for para in ch["paragraphs"]:
            k = re.sub(r"\s+", "", "".join(s["t"] for s in para))
            if k in truth:
                for q in {s["q"] for s in para if s["q"] is not None}:
                    total += 1
                    right += sp.get(q) == truth[k]
    assert total > 100 and right / total > 0.9


def test_parse_ai_reply_tolerant():
    raw = 'Sure!\n```json\n{"characters":[{"name":"Anna","gender":"female","aliases":["Annie"]},],\n "speakers":{"Q3":"Anna","4":"Tom",}}\n```'
    d = C.parse_reply(raw)
    assert d["speakers"] == {"3": "Anna", "4": "Tom"}
    assert d["characters"][0]["aliases"] == ["Annie"]
    d = C.parse_reply('{"speakers":[{"id":"Q7","speaker":"Elizabeth"}]}')
    assert d["speakers"] == {"7": "Elizabeth"}
    assert C.parse_reply("no json here")["speakers"] == {}


def test_ai_cast_path(monkeypatch):
    """The AI path end to end, with the model's reply stood in."""
    paras = ["“Hello,” said someone.", "“Hi,” came the answer.", "“Bye.”"]
    ch = segment.build_chapter("One", paras, "double")
    reply = '{"characters":[{"name":"Elizabeth Bennet","gender":"female","aliases":["Lizzy"]},{"name":"Mr. Darcy","gender":"male"}],' \
            '"speakers":{"0":"Elizabeth Bennet","1":"Mr. Darcy","2":"Narrator"}}'

    class Stand:
        chunk_chars = 28000

        def complete(self, system, prompt, timeout=None):
            assert "[Q0]" in prompt and "casting director" in system
            return "<think>Who says {this}?</think>" + reply

    speakers, chars = C.ai_speakers(ch, [], Stand())
    cast = C.new_cast()
    genders = {c["name"]: c["gender"] for c in chars}
    C.apply_speakers(cast, 0, speakers, genders, "ai", {c["name"]: c.get("aliases", []) for c in chars})
    C.assign_voices(cast)
    assert cast["speakers"] == {"0:0": "Elizabeth Bennet", "0:1": "Mr. Darcy"}
    assert V.gender_of(cast["characters"]["Elizabeth Bennet"]["voice"]) == "female"
    assert V.gender_of(cast["characters"]["Mr. Darcy"]["voice"]) == "male"
    assert C.canonical(cast, "Lizzy") == "Elizabeth Bennet"
    assert C.canonical(cast, "Darcy") == "Mr. Darcy"
    assert C.voice_for(cast, 0, 2) == cast["narrator"]


def test_voice_assignment_distinct_and_gendered():
    cast = C.new_cast()
    for i in range(30):
        cast["characters"][f"W{i}"] = {"gender": "female", "voice": None, "aliases": [], "lines": 100 - i, "locked": False}
        cast["characters"][f"M{i}"] = {"gender": "male", "voice": None, "aliases": [], "lines": 100 - i, "locked": False}
    C.assign_voices(cast)
    voices = [d["voice"] for d in cast["characters"].values()]
    assert len(set(voices)) == len(voices)
    assert cast["narrator"] not in voices
    for n, d in cast["characters"].items():
        assert V.gender_of(d["voice"]) == ("female" if n.startswith("W") else "male")
    # the busiest characters get the best plain voices
    assert cast["characters"]["W0"]["voice"] == V.FEMALE[1]


# ------------------------------------------------------------- cache keys
def test_cache_keys_change_only_where_voice_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("VOZ_HOME", str(tmp_path))
    import importlib

    from reader import library as L
    importlib.reload(L)
    from reader import render as R
    importlib.reload(R)
    bid = "0123456789abcdef"
    d = tmp_path / "books" / bid / "chapters"
    d.mkdir(parents=True)
    paras = ["The night was long. " * 10, "“Hello,” said Anna.", "The sea was calm. " * 10, "“Bye,” said Tom."]
    ch = segment.build_chapter("Chapter 1", paras, "double")
    import json
    (d / "0000.json").write_text(json.dumps(ch))
    cast = C.new_cast()
    C.apply_speakers(cast, 0, C.rules_speakers(ch, {}), {"Anna": "female", "Tom": "male"}, "rules")
    C.assign_voices(cast)
    keys1 = [R.block_plan(bid, 0, b, cast)[0] for b in range(ch["nblocks"])]
    assert keys1 == [R.block_plan(bid, 0, b, cast)[0] for b in range(ch["nblocks"])]  # stable
    cast["characters"]["Anna"]["voice"] = "af_sky"
    keys2 = [R.block_plan(bid, 0, b, cast)[0] for b in range(ch["nblocks"])]
    changed = [i for i, (a, b) in enumerate(zip(keys1, keys2)) if a != b]
    anna_blocks = {s["b"] for p in ch["paragraphs"] for s in p if s["q"] is not None and "Hello" in s["t"]}
    assert set(changed) == anna_blocks


# ------------------------------------------------------------------ voice
@pytest.mark.skipif(not (ROOT / "models" / "voices-v1.0.bin").exists(), reason="models not fetched")
def test_every_listed_voice_speaks():
    from reader import tts

    eng = tts.engine()
    for v in list(V.VOICES)[:4] + ["blend:af_heart+af_bella"]:
        a = eng.synth("Hello there.", v)
        assert a.size > tts.SAMPLE_RATE * 0.3, v


def test_the_old_story_reader_library_moves_to_voz_once(tmp_path):
    from reader import library as L

    old, new = tmp_path / "Story Reader", tmp_path / "Voz"
    (old / "books" / "0123456789abcdef").mkdir(parents=True)
    (old / "settings.json").write_text('{"ollama_key": "k"}')
    assert L.move_old_home(old, new) is True
    assert (new / "books" / "0123456789abcdef").is_dir() and (new / "settings.json").exists() and not old.exists()
    old.mkdir()
    assert L.move_old_home(old, new) is False  # Voz already has a library: nothing is overwritten
    assert old.exists() and (new / "settings.json").exists()


def test_old_environment_names_still_work(monkeypatch):
    from reader import env

    monkeypatch.delenv("VOZ_EXPORT_DIR", raising=False)
    monkeypatch.setenv("STORY_READER_EXPORT_DIR", "/old")
    assert env("EXPORT_DIR") == "/old"
    monkeypatch.setenv("VOZ_EXPORT_DIR", "/new")
    assert env("EXPORT_DIR") == "/new"
