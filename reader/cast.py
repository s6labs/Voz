"""Who says each quote, and which voice each character gets.

Two ways to find speakers:

- Rules (offline, instant): "said Anna", "Anna asked", "she whispered",
  turn-taking between two speakers, and multi-paragraph speeches.
- AI (any engine in ``reader/ai.py``: a local model, Ollama Cloud, or the
  Codex / Claude Code CLIs): reads the chapter with every quote marked and
  names the speaker of each.

The cast file keeps one record per character (gender, voice, line count)
and one speaker per quote, keyed "chapter:quote".
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter, defaultdict

from . import voices as V

log = logging.getLogger("voz.cast")

NARRATOR = "Narrator"
UNKNOWN_MAN = "Unknown man"
UNKNOWN_WOMAN = "Unknown woman"

VERBS = (
    r"said|says|say|asked|asks|replied|replies|answered|answers|whispered|whispers|shouted|shouts|cried|cries|"
    r"called|calls|muttered|mutters|murmured|murmurs|added|adds|continued|continues|exclaimed|exclaims|yelled|"
    r"yells|snapped|snaps|told|tells|began|begins|insisted|insists|demanded|demands|laughed|laughs|sighed|sighs|"
    r"growled|growls|hissed|hisses|repeated|repeats|agreed|agrees|admitted|admits|explained|explains|declared|"
    r"observed|remarked|returned|rejoined|interrupted|protested|pleaded|offered|suggested|warned|screamed|"
    r"breathed|stammered|retorted|responded|announced|groaned|grumbled|mumbled|chuckled|giggled|sobbed|"
    r"wondered|went on|spoke|speaks|roared|bellowed|barked|gasped|panted|sneered|teased|urged|argued|"
    r"confessed|corrected|conceded|assured|promised|stated|noted|mused|joked|scoffed|smiled|grinned|nodded"
)
HONORIFIC = (
    r"(?:Mr|Mrs|Ms|Miss|Dr|Lady|Lord|Sir|Aunt|Uncle|Captain|Capt|Professor|Prof|Madame|Mme|Monsieur|Mister|"
    r"King|Queen|Prince|Princess|Father|Mother|Sister|Brother|Colonel|General|Doctor|Master|Mistress|Count|Duke)\.?"
)
NAME = rf"(?:{HONORIFIC}\s+)?[A-Z][a-zA-Z'’\-]+(?:\s+[A-Z][a-zA-Z'’\-]+)?"
STOP = {
    "The", "Then", "But", "And", "I", "He", "She", "It", "They", "We", "You", "This", "That", "There", "Here",
    "When", "What", "Why", "How", "Yes", "No", "Oh", "Well", "So", "Now", "As", "At", "In", "On", "If", "His",
    "Her", "My", "Your", "Our", "Their", "One", "A", "An", "After", "Before", "Still", "Just", "Even", "God",
    "Not", "Do", "Did", "Don't", "Who", "Where", "All", "Some", "Each", "Every", "Nobody", "Someone", "Everyone",
    "Him", "Them", "Its", "Me", "Us", "Mine", "Yours", "Again", "Finally", "Suddenly", "Slowly", "Quickly",
}
FEMALE_HINT = re.compile(
    r"\b(Mrs|Ms|Miss|Lady|Aunt|Madame|Mme|Queen|Princess|Mother|Sister|Mistress|Duchess|Countess)\b\.?", re.I
)
MALE_HINT = re.compile(
    r"\b(Mr|Sir|Lord|Uncle|Monsieur|Mister|King|Prince|Father|Brother|Master|Duke|Count)\b\.?", re.I
)
FEMALE_NOUN = re.compile(r"\b(woman|girl|lady|queen|mother|wife|sister|aunt|grandmother|daughter|princess|witch|nurse|maid)\b", re.I)
MALE_NOUN = re.compile(r"\b(man|boy|gentleman|king|father|husband|brother|uncle|grandfather|son|prince|wizard|soldier|guard)\b", re.I)

# A short list of common first names, to guess gender before the text says.
_F_NAMES = """mary elizabeth anna anne jane emma sarah alice lucy lily rose grace sophie sophia olivia emily charlotte
kate katherine catherine margaret helen ellen eleanor jessica jennifer linda susan karen lisa nancy betty dorothy
sandra ashley kimberly donna michelle laura amanda melissa rebecca hannah ruth julia diana clara claire marie
amelia ava mia isabella harper evelyn abigail ella scarlett victoria madison luna chloe penelope layla riley zoey
nora hazel aurora violet stella maya leah natalie zoe audrey brooklyn bella savannah lydia kitty jo meg beth amy
hermione ginny luna molly petunia minerva dolores bellatrix wendy dorothy alice marilla diana jo mina lucy""".split()
_M_NAMES = """john james robert michael william david richard joseph thomas charles christopher daniel matthew
anthony mark donald steven paul andrew joshua kenneth kevin brian george timothy ronald edward jason jeffrey ryan
jacob gary nicholas eric jonathan stephen larry justin scott brandon benjamin samuel frank gregory raymond
alexander patrick jack dennis jerry tyler aaron henry adam peter nathan zachary douglas harold noah ethan liam
oliver lucas mason logan elijah owen leo sam tom tim ben max harry ron fred percy albus severus draco rubeus
arthur hagrid sirius remus neville vernon dudley darcy bingley wickham collins fitzwilliam heathcliff edgar
holmes watson huck tom jim pip oliver frodo bilbo gandalf aragorn sam merry pippin""".split()


# ------------------------------------------------------------------ rules
def _clean_name(raw: str) -> str | None:
    name = re.sub(r"\s+", " ", raw.strip().strip(".,;:!?")).replace("’", "'")
    words = name.split()
    if not words:
        return None
    if words[0] in STOP or (len(words) == 1 and len(name) < 2):
        return None
    if len(words) == 2 and words[1] in STOP:
        name = words[0]
    if name in STOP:
        return None
    return name


def _gender_from_name(name: str) -> str | None:
    if FEMALE_HINT.search(name):
        return "female"
    if MALE_HINT.search(name):
        return "male"
    first = re.sub(rf"^{HONORIFIC}\s+", "", name).split()[0].lower() if name else ""
    if first in _F_NAMES:
        return "female"
    if first in _M_NAMES:
        return "male"
    return None


_AFTER = [
    ("name", re.compile(rf"^\s*[,—–-]?\s*(?:{VERBS})\s+(?P<n>{NAME})")),
    ("name", re.compile(rf"^\s*[,—–-]?\s*(?P<n>{NAME})\s+(?:\w+ly\s+)?(?:{VERBS})\b")),
    ("pron", re.compile(rf"^\s*[,—–-]?\s*(?P<p>he|she|He|She)\s+(?:\w+ly\s+)?(?:{VERBS})\b")),
    ("pron", re.compile(rf"^\s*[,—–-]?\s*(?:{VERBS})\s+(?P<p>he|she)\b")),
    ("noun", re.compile(rf"^\s*[,—–-]?\s*(?:{VERBS})\s+(?P<d>(?:the|her|his|their|a|an)\s+(?:\w+\s+){{0,2}}?\w+)", re.I)),
    ("noun", re.compile(rf"^\s*[,—–-]?\s*(?P<d>(?:the|her|his|their|a|an)\s+(?:\w+\s+){{0,2}}?\w+)\s+(?:\w+ly\s+)?(?:{VERBS})\b", re.I)),
]
_BEFORE = [
    ("name", re.compile(rf"(?P<n>{NAME})\s+(?:\w+ly\s+)?(?:{VERBS})\b[^.!?\"“”]{{0,40}}[,:]\s*$")),
    ("pron", re.compile(rf"\b(?P<p>he|she|He|She)\s+(?:\w+ly\s+)?(?:{VERBS})\b[^.!?\"“”]{{0,40}}[,:]\s*$")),
    ("beat", re.compile(rf"(?:^|[.!?]\s+)(?P<n>{NAME})\s+[a-z][^.!?]{{0,100}}[.!?]\s*$")),
]


def _match(text: str, patterns) -> tuple[str, str] | None:
    for kind, rx in patterns:
        m = rx.search(text)
        if not m:
            continue
        if kind in ("name", "beat"):
            n = _clean_name(m.group("n"))
            if n:
                return (kind, n)
        elif kind == "pron":
            return ("pron", "female" if m.group("p").lower() == "she" else "male")
        elif kind == "noun":
            d = m.group("d")
            if FEMALE_NOUN.search(d):
                return ("pron", "female")
            if MALE_NOUN.search(d):
                return ("pron", "male")
    return None


def rules_speakers(chapter: dict, genders: dict[str, str]) -> dict[int, str]:
    """Speaker name for each quote id in the chapter (missing = narrator)."""
    quotes = chapter["quotes"]
    out: dict[int, str] = {}
    recent: list[str] = []  # most recent speakers, newest last

    def remember(n: str) -> None:
        if n in recent:
            recent.remove(n)
        recent.append(n)

    for q in quotes:
        hit = _match(q["after"], _AFTER) or _match(q["before"], _BEFORE)
        name = None
        if q.get("cont") is not None and q["cont"] in out:
            name = out[q["cont"]]
        elif hit:
            kind, val = hit
            if kind in ("name", "beat"):
                name = val
                g = _gender_from_name(val)
                if g and val not in genders:
                    genders[val] = g
            else:
                # a pronoun: the latest speaker of that gender, else unknown
                name = next((n for n in reversed(recent) if genders.get(n) == val), None)
                if name is None:
                    name = UNKNOWN_WOMAN if val == "female" else UNKNOWN_MAN
                    genders.setdefault(name, val)
        if name:
            out[q["id"]] = name
            if name not in (UNKNOWN_MAN, UNKNOWN_WOMAN):
                remember(name)

    # Turn-taking: an unattributed line in a back-and-forth goes to the
    # person who spoke two lines ago. Two passes let it chain.
    by_id = {q["id"]: q for q in quotes}
    for _ in range(2):
        for q in quotes:
            qid = q["id"]
            if qid in out:
                continue
            prev = by_id.get(qid - 1)
            prev2 = by_id.get(qid - 2)
            if q.get("cont") is not None and q["cont"] in out:
                out[qid] = out[q["cont"]]  # the same speech, carried over a paragraph break
            elif prev and prev["para"] == q["para"] and prev["id"] in out:
                out[qid] = out[prev["id"]]  # same paragraph, same speaker
            elif (
                prev and prev2 and prev["id"] in out and prev2["id"] in out
                and out[prev["id"]] != out[prev2["id"]]
                and q["para"] - prev["para"] == 1 and prev["para"] - prev2["para"] == 1
            ):
                out[qid] = out[prev2["id"]]
    return out


def gender_votes(chapters: list[dict], names: set[str]) -> dict[str, str]:
    """Guess genders from the narration: 'Anna turned. She ...'"""
    votes: dict[str, Counter] = defaultdict(Counter)
    if not names:
        return {}
    first_words = {n.split()[-1]: n for n in names}
    for ch in chapters:
        for para in ch["paragraphs"]:
            text = " ".join(s["t"] for s in para if s["q"] is None)
            for sent in re.split(r"(?<=[.!?])\s+", text):
                m = re.match(rf"({NAME})", sent)
                if not m:
                    continue
                n = _clean_name(m.group(1))
                if not n:
                    continue
                key = n if n in names else first_words.get(n.split()[-1])
                if not key:
                    continue
                rest = sent[m.end():]
                f = len(re.findall(r"\b(she|her|hers|herself)\b", rest, re.I))
                ml = len(re.findall(r"\b(he|him|his|himself)\b", rest, re.I))
                if f > ml:
                    votes[key]["female"] += 1
                elif ml > f:
                    votes[key]["male"] += 1
    out = {}
    for n, c in votes.items():
        (g, k), = c.most_common(1)
        if k >= 2:
            out[n] = g
    return out


# --------------------------------------------------------------------- AI
AI_MODEL = "glm-5.3"  # the Ollama Cloud default
CHUNK_CHARS = 28000

SYSTEM = (
    "You are an audiobook casting director. You read novels and decide which character speaks each line of "
    "dialogue, so each character can be voiced by a different actor."
)


def _marked_text(chapter: dict, lo: int, hi: int) -> str:
    out = []
    for para in chapter["paragraphs"][lo:hi]:
        parts = []
        last_q = None
        for s in para:
            if s.get("h"):
                parts.append(s["t"])
            elif s["q"] is None:
                parts.append(s["t"])
            elif s["q"] != last_q:
                parts.append(f"[Q{s['q']}]{s['t']}")
            else:
                parts.append(s["t"])
            last_q = s["q"]
        out.append(" ".join(parts))
    return "\n\n".join(out)


def _chunks(chapter: dict, limit: int = CHUNK_CHARS) -> list[tuple[int, int]]:
    """Paragraph ranges of at most ``limit`` characters, overlapping by 3 paragraphs."""
    paras = chapter["paragraphs"]
    ranges = []
    lo = 0
    while lo < len(paras):
        size = 0
        hi = lo
        while hi < len(paras) and (size < limit or hi == lo):
            size += sum(len(s["t"]) for s in paras[hi])
            hi += 1
        ranges.append((max(0, lo - 3), hi))
        lo = hi
    return ranges


def build_prompt(chapter: dict, lo: int, hi: int, known: list[dict]) -> tuple[str, list[int]]:
    ids = sorted({s["q"] for p in chapter["paragraphs"][lo:hi] for s in p if s["q"] is not None})
    known_txt = "\n".join(
        f"- {c['name']} ({c.get('gender', 'unknown')})" + (f", also called {', '.join(c['aliases'])}" if c.get("aliases") else "")
        for c in known[:80]
    ) or "(none yet)"
    prompt = f"""Below is part of a chapter titled "{chapter['title']}". Every quoted passage starts with a tag like [Q12].

Characters already known from earlier chapters (reuse these exact names for the same people):
{known_txt}

For EVERY tag from Q{ids[0] if ids else 0} to Q{ids[-1] if ids else 0} decide who says it.
- Use the character's most common short name (e.g. "Elizabeth", "Mr. Darcy"). Same person, same name, every time.
- If the quote is not spoken by a character (a sign, a book title, a word being discussed, a scare quote), use "Narrator".
- If the speaker cannot be worked out, use "Unknown man", "Unknown woman" or "Unknown".
- gender is "male", "female" or "unknown".

Reply with ONLY this JSON and nothing else:
{{"characters":[{{"name":"...","gender":"female","aliases":["..."]}}],"speakers":{{"12":"name","13":"name"}}}}

TEXT:
{_marked_text(chapter, lo, hi)}
"""
    return prompt, ids


def parse_reply(text: str) -> dict:
    """Read the model's JSON tolerantly (fences, prose around it, trailing commas)."""
    if not text:
        return {"characters": [], "speakers": {}}
    # Reasoning models served locally often think aloud first, braces and all.
    t = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    t = re.sub(r"```(?:json)?", "", t)
    start, end = t.find("{"), t.rfind("}")
    data = None
    if start != -1 and end > start:
        blob = t[start: end + 1]
        for attempt in (blob, re.sub(r",\s*([}\]])", r"\1", blob)):
            try:
                data = json.loads(attempt)
                break
            except Exception:
                continue
    if not isinstance(data, dict):
        data = {}
    speakers: dict[str, str] = {}
    raw = data.get("speakers") or {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            m = re.search(r"\d+", str(k))
            if m and isinstance(v, str) and v.strip():
                speakers[m.group()] = v.strip()
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                k = item.get("id") or item.get("q") or item.get("quote")
                v = item.get("speaker") or item.get("name")
                m = re.search(r"\d+", str(k))
                if m and isinstance(v, str):
                    speakers[m.group()] = v.strip()
    if not speakers:
        # last resort: "Q12": "Anna" pairs anywhere in the text
        for m in re.finditer(r'"?Q?(\d+)"?\s*[:=]\s*"([^"\n]{1,60})"', t):
            speakers[m.group(1)] = m.group(2).strip()
    chars = []
    for c in data.get("characters") or []:
        if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip():
            g = str(c.get("gender", "unknown")).lower()
            g = g if g in ("male", "female") else "unknown"
            aliases = [a for a in (c.get("aliases") or []) if isinstance(a, str) and a.strip()]
            chars.append({"name": c["name"].strip(), "gender": g, "aliases": aliases})
    return {"characters": chars, "speakers": speakers}


def ai_speakers(chapter: dict, known: list[dict], engine) -> tuple[dict[int, str], list[dict]]:
    """Ask the AI engine (``reader.ai.Engine``) for every quote's speaker in one chapter."""
    speakers: dict[int, str] = {}
    chars: list[dict] = []
    if not chapter["quotes"]:
        return speakers, chars
    for lo, hi in _chunks(chapter, engine.chunk_chars):
        prompt, ids = build_prompt(chapter, lo, hi, known + chars)
        if not ids:
            continue
        reply, last_error = None, None
        for attempt in range(2):
            try:
                reply = parse_reply(engine.complete(SYSTEM, prompt))
                if reply["speakers"]:
                    break
            except PermissionError:
                raise
            except Exception as e:
                last_error = e
                log.warning("AI cast attempt %d failed: %s", attempt + 1, e)
                time.sleep(2)
        if not reply or not reply["speakers"]:
            if last_error is not None:
                raise RuntimeError(str(last_error))
            raise RuntimeError("The AI gave no usable answer for this chapter")
        for k, v in reply["speakers"].items():
            qi = int(k)
            if qi in ids:
                speakers[qi] = v
        for c in reply["characters"]:
            if not any(c["name"].lower() == x["name"].lower() for x in chars):
                chars.append(c)
    return speakers, chars


# ---------------------------------------------------------------- casting
def new_cast() -> dict:
    return {"narrator": V.DEFAULT_NARRATOR, "characters": {}, "speakers": {}, "chapters": {}, "ai_error": ""}


def canonical(cast: dict, name: str) -> str:
    """Map a name onto an existing character (exact, alias, or honorific-free)."""
    n = re.sub(r"\s+", " ", name.strip()).replace("’", "'")
    low = n.lower()
    if low in ("narrator", "none", "n/a", "nobody"):
        return NARRATOR
    if low in ("unknown", "?", "unclear"):
        return NARRATOR
    if low.startswith("unknown man") or low.startswith("unknown male"):
        return UNKNOWN_MAN
    if low.startswith("unknown woman") or low.startswith("unknown female"):
        return UNKNOWN_WOMAN
    chars = cast["characters"]
    for c, d in chars.items():
        if c.lower() == low or low in (a.lower() for a in d.get("aliases", [])):
            return c
    bare = re.sub(rf"^{HONORIFIC}\s+", "", n)
    if bare != n:
        hits = [c for c in chars if c.lower() == bare.lower()]
        if len(hits) == 1:
            return hits[0]
    else:
        hits = [c for c in chars if re.sub(rf"^{HONORIFIC}\s+", "", c).lower() == low]
        if len(hits) == 1:
            return hits[0]
    return n


def apply_speakers(cast: dict, ci: int, speakers: dict[int, str], genders: dict[str, str], mode: str,
                   aliases: dict[str, list[str]] | None = None) -> None:
    prefix = f"{ci}:"
    cast["speakers"] = {k: v for k, v in cast["speakers"].items() if not k.startswith(prefix)}
    for qid, raw in speakers.items():
        name = canonical(cast, raw)
        if name == NARRATOR:
            continue
        if name not in cast["characters"]:
            g = genders.get(raw) or genders.get(name) or _gender_from_name(name) or (
                "male" if name == UNKNOWN_MAN else "female" if name == UNKNOWN_WOMAN else "unknown")
            cast["characters"][name] = {"gender": g, "voice": None, "aliases": [], "lines": 0, "locked": False}
        ch = cast["characters"][name]
        if ch["gender"] == "unknown" and genders.get(raw) in ("male", "female"):
            ch["gender"] = genders[raw]
        for a in (aliases or {}).get(raw, []):
            if a != name and a not in ch["aliases"]:
                ch["aliases"].append(a)
        cast["speakers"][f"{ci}:{qid}"] = name
    cast["chapters"][str(ci)] = mode
    recount(cast)


def recount(cast: dict) -> None:
    counts = Counter(cast["speakers"].values())
    for name, d in cast["characters"].items():
        d["lines"] = counts.get(name, 0)


def assign_voices(cast: dict) -> None:
    """Give every character without a voice the best unused one for its gender."""
    chars = cast["characters"]
    narrator = cast["narrator"]
    used = {d["voice"] for d in chars.values() if d.get("voice")} | {narrator}
    reserved = set(V.UNKNOWN_VOICES.values())
    for name, g in ((UNKNOWN_MAN, "male"), (UNKNOWN_WOMAN, "female")):
        if name in chars and not chars[name].get("voice"):
            v = V.UNKNOWN_VOICES[g]
            chars[name]["voice"] = v if v != narrator else V.pool(g)[1]
            used.add(chars[name]["voice"])
    order = sorted((n for n, d in chars.items() if not d.get("voice")), key=lambda n: -chars[n]["lines"])
    flip = 0
    for name in order:
        g = chars[name]["gender"]
        if g not in ("male", "female"):
            # unknown: whichever pool has more left, alternating on ties
            left_f = sum(1 for v in V.pool("female") if v not in used)
            left_m = sum(1 for v in V.pool("male") if v not in used)
            g = "female" if (left_f > left_m or (left_f == left_m and flip % 2 == 0)) else "male"
            flip += 1
        choice = next((v for v in V.pool(g) if v not in used and v not in reserved), None)
        if choice is None:
            choice = next((v for v in V.pool(g) if v not in used), V.pool(g)[0])
        chars[name]["voice"] = choice
        used.add(choice)


def voice_for(cast: dict, ci: int, qid: int | None) -> str:
    if qid is None:
        return cast["narrator"]
    name = cast["speakers"].get(f"{ci}:{qid}")
    if not name:
        return cast["narrator"]
    d = cast["characters"].get(name)
    return (d or {}).get("voice") or cast["narrator"]


def speaker_for(cast: dict, ci: int, qid: int | None) -> str | None:
    if qid is None:
        return None
    return cast["speakers"].get(f"{ci}:{qid}")
