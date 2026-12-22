"""The voices a book can be read in.

Every voice is a Kokoro v1.0 English voice. The pools are ordered by the
quality grade Kokoro publishes for each voice (VOICES.md), so the best voices
go to the narrator and to the characters with the most lines.

A book with more characters than voices gets blends: two voices of the same
gender mixed half and half, which sound like a new person.
"""

from __future__ import annotations

VOICES: dict[str, dict] = {
    # id: label, gender, accent, note
    "af_heart": {"label": "Heart", "gender": "female", "accent": "American", "note": "warm, clear storyteller"},
    "af_bella": {"label": "Bella", "gender": "female", "accent": "American", "note": "bright, expressive"},
    "bf_emma": {"label": "Emma", "gender": "female", "accent": "British", "note": "calm, refined"},
    "af_nicole": {"label": "Nicole", "gender": "female", "accent": "American", "note": "soft, close, breathy"},
    "af_aoede": {"label": "Aoede", "gender": "female", "accent": "American", "note": "smooth, mature"},
    "af_kore": {"label": "Kore", "gender": "female", "accent": "American", "note": "steady, confident"},
    "af_sarah": {"label": "Sarah", "gender": "female", "accent": "American", "note": "light, friendly"},
    "bf_isabella": {"label": "Isabella", "gender": "female", "accent": "British", "note": "crisp, lively"},
    "af_nova": {"label": "Nova", "gender": "female", "accent": "American", "note": "young, quick"},
    "af_alloy": {"label": "Alloy", "gender": "female", "accent": "American", "note": "even, neutral"},
    "af_sky": {"label": "Sky", "gender": "female", "accent": "American", "note": "airy, youthful"},
    "bf_alice": {"label": "Alice", "gender": "female", "accent": "British", "note": "plain, matter-of-fact"},
    "bf_lily": {"label": "Lily", "gender": "female", "accent": "British", "note": "gentle, low"},
    "af_jessica": {"label": "Jessica", "gender": "female", "accent": "American", "note": "casual"},
    "af_river": {"label": "River", "gender": "female", "accent": "American", "note": "relaxed"},
    "am_michael": {"label": "Michael", "gender": "male", "accent": "American", "note": "warm, steady narrator"},
    "am_fenrir": {"label": "Fenrir", "gender": "male", "accent": "American", "note": "deep, strong"},
    "am_puck": {"label": "Puck", "gender": "male", "accent": "American", "note": "playful, quick"},
    "bm_george": {"label": "George", "gender": "male", "accent": "British", "note": "older, distinguished"},
    "bm_fable": {"label": "Fable", "gender": "male", "accent": "British", "note": "storybook, gentle"},
    "bm_lewis": {"label": "Lewis", "gender": "male", "accent": "British", "note": "low, gravelly"},
    "am_echo": {"label": "Echo", "gender": "male", "accent": "American", "note": "clear, younger"},
    "am_eric": {"label": "Eric", "gender": "male", "accent": "American", "note": "brisk"},
    "am_liam": {"label": "Liam", "gender": "male", "accent": "American", "note": "young, light"},
    "am_onyx": {"label": "Onyx", "gender": "male", "accent": "American", "note": "dark, slow"},
    "bm_daniel": {"label": "Daniel", "gender": "male", "accent": "British", "note": "measured"},
    "am_adam": {"label": "Adam", "gender": "male", "accent": "American", "note": "plain"},
    "am_santa": {"label": "Santa", "gender": "male", "accent": "American", "note": "jolly, older"},
}

DEFAULT_NARRATOR = "af_heart"

FEMALE = [v for v, d in VOICES.items() if d["gender"] == "female"]
MALE = [v for v, d in VOICES.items() if d["gender"] == "male"]

# Speakers nobody could name still get a voice that is not the narrator's,
# so the listener hears that someone else is talking.
UNKNOWN_VOICES = {"female": "af_kore", "male": "bm_daniel"}


def is_blend(voice: str) -> bool:
    return voice.startswith("blend:")


def blend_parts(voice: str) -> list[str]:
    return voice[len("blend:"):].split("+")


def make_blend(a: str, b: str) -> str:
    return f"blend:{a}+{b}"


def gender_of(voice: str) -> str:
    if is_blend(voice):
        return gender_of(blend_parts(voice)[0])
    return VOICES.get(voice, {}).get("gender", "female")


def label(voice: str) -> str:
    if is_blend(voice):
        return " + ".join(VOICES.get(p, {}).get("label", p) for p in blend_parts(voice))
    return VOICES.get(voice, {}).get("label", voice)


def valid(voice: str) -> bool:
    if is_blend(voice):
        parts = blend_parts(voice)
        return len(parts) == 2 and all(p in VOICES for p in parts)
    return voice in VOICES


def catalog() -> list[dict]:
    out = [{"id": v, **d} for v, d in VOICES.items()]
    return out


def pool(gender: str) -> list[str]:
    """Voices to hand out for a gender, best first, then blends of them."""
    base = FEMALE if gender == "female" else MALE
    top = base[:10]
    blends = [make_blend(a, b) for i, a in enumerate(top) for b in top[i + 1:]]
    return base + blends
