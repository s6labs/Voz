"""Text to speech with Kokoro-82M, fully on this computer.

Two back ends share one front end (kokoro-onnx's espeak phonemizer, chunker
and silence trim):

- ``mlx``: the Kokoro network on the Apple GPU through mlx-audio, with the
  full-precision v1.0 weights. This is the default.
- ``onnx``: the int8 ONNX export on the CPU, used if MLX cannot load.

Both run several times faster than real time once warm on Apple silicon, so
playback never waits after the first block, but rendering a whole 500-page
book ahead takes hours.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

import numpy as np

from . import env
from . import voices as V

log = logging.getLogger("voz.tts")
# espeak's word-count check warns on every call; it is harmless here
logging.getLogger("phonemizer").setLevel(logging.ERROR)

SAMPLE_RATE = 24000
ROOT = Path(__file__).resolve().parent.parent
MODELS = Path(env("MODELS", ROOT / "models"))
VOICES_BIN = MODELS / "voices-v1.0.bin"
MLX_DIR = MODELS / "mlx"
ONNX_MODEL = MODELS / "kokoro-v1.0.int8.onnx"
MAX_PHONEMES = 180  # about one sentence per model call: quick to interrupt

# Bumped whenever a change would make the same text sound different, so
# cached audio from an older engine is never reused.
ENGINE_VERSION = "kokoro-v1.0/4"


class ModelsMissing(RuntimeError):
    pass


class Interrupted(Exception):
    """Synthesis stopped because more urgent audio was asked for."""


class Engine:
    def __init__(self, backend: str | None = None):
        if not VOICES_BIN.exists():
            raise ModelsMissing(
                f"Voice file missing: {VOICES_BIN}. Run scripts/fetch_models.sh first."
            )
        from kokoro_onnx.tokenizer import Tokenizer

        self._lock = threading.Lock()
        self.voices = np.load(VOICES_BIN)
        self._blend_cache: dict[str, np.ndarray] = {}
        self.backend = None
        wanted = backend or env("BACKEND") or "mlx"
        if wanted == "mlx":
            try:
                self._load_mlx()
            except Exception as e:  # pragma: no cover - depends on hardware
                log.warning("MLX back end unavailable (%s); using ONNX on the CPU", e)
        if self.backend is None:
            self._load_onnx()
        self.tokenizer = Tokenizer(vocab=self._vocab)

    # ---------------------------------------------------------------- loading
    def _load_mlx(self) -> None:
        import mlx.core as mx
        from mlx_audio.tts.models.kokoro.kokoro import Model, ModelConfig

        cfg_path = MLX_DIR / "config.json"
        weights = MLX_DIR / "kokoro-v1_0.safetensors"
        if not weights.exists():
            raise ModelsMissing(f"{weights} missing")
        cfg = json.loads(cfg_path.read_text())
        conf = ModelConfig.from_dict(cfg) if hasattr(ModelConfig, "from_dict") else ModelConfig(**cfg)
        model = Model(conf)
        w = mx.load(str(weights))
        model.load_weights(list(model.sanitize(w).items()))
        mx.eval(model.parameters())
        # The decoder allocates GBs of short-lived buffers; do not let MLX
        # keep them all cached between calls.
        mx.set_cache_limit(1 << 30)
        self._mx = mx
        self._mlx = model
        self._vocab = cfg["vocab"]
        self.backend = "mlx"

    def _load_onnx(self) -> None:
        import onnxruntime as ort
        from kokoro_onnx.config import DEFAULT_VOCAB  # type: ignore[attr-defined]

        if not ONNX_MODEL.exists():
            raise ModelsMissing(f"{ONNX_MODEL} missing. Run scripts/fetch_models.sh first.")
        so = ort.SessionOptions()
        so.intra_op_num_threads = 4
        self._sess = ort.InferenceSession(str(ONNX_MODEL), so, providers=["CPUExecutionProvider"])
        self._vocab = DEFAULT_VOCAB
        names = {i.name: i for i in self._sess.get_inputs()}
        self._tok_name = "input_ids" if "input_ids" in names else "tokens"
        self.backend = "onnx"

    # ------------------------------------------------------------------ voice
    def style(self, voice: str) -> np.ndarray:
        if V.is_blend(voice):
            if voice not in self._blend_cache:
                a, b = V.blend_parts(voice)
                self._blend_cache[voice] = (self.voices[a] + self.voices[b]) / 2.0
            return self._blend_cache[voice]
        if voice not in self.voices:
            voice = V.DEFAULT_NARRATOR
        return self.voices[voice]

    # -------------------------------------------------------------- synthesis
    def _infer(self, phonemes: str, style: np.ndarray, speed: float) -> np.ndarray:
        tokens = self.tokenizer.tokenize(phonemes)
        if not tokens:
            return np.zeros(0, dtype=np.float32)
        ref = style[min(len(tokens), len(style)) - 1]
        if self.backend == "mlx":
            out = self._mlx(phonemes, self._mx.array(ref), speed)
            audio = np.array(out, dtype=np.float32).ravel()
        else:
            inputs = {
                self._tok_name: np.array([[0, *tokens, 0]], dtype=np.int64),
                "style": np.asarray(ref, dtype=np.float32),
                "speed": np.array([speed], dtype=np.float32),
            }
            audio = np.asarray(self._sess.run(None, inputs)[0], dtype=np.float32).ravel()
        return audio

    def synth(self, text: str, voice: str, speed: float = 1.0, stop=None, on_part=None) -> np.ndarray:
        """Speak ``text`` in ``voice``. Returns mono float32 at 24 kHz.

        ``on_part(audio)`` is called with each piece as soon as it is made, so a
        listener can hear the start of a passage while the rest is rendered."""
        from kokoro_onnx.chunker import pause_after, split_phonemes
        from kokoro_onnx.trim import trim as trim_audio

        text = text.strip()
        if not text:
            return np.zeros(0, dtype=np.float32)
        speed = min(max(speed, 0.5), 2.0)
        style = self.style(voice)
        with self._lock:
            phonemes = " ".join(self.tokenizer.phonemize(text, "en-us").split())
            batches = split_phonemes(phonemes, MAX_PHONEMES) if phonemes else []
            parts = []
            for i, b in enumerate(batches):
                if stop is not None and stop():
                    raise Interrupted()
                audio = self._infer(b, style, speed)
                if audio.size:
                    audio, _ = trim_audio(audio)
                audio = audio.astype(np.float32)
                parts.append(audio)
                if on_part:
                    on_part(audio)
                if i < len(batches) - 1:
                    parts.append(silence(pause_after(b, 0.25, 0.1)))
                    if on_part:
                        on_part(parts[-1])
        if not parts:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(parts).astype(np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


_engine: Engine | None = None
_engine_lock = threading.Lock()


def engine() -> Engine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = Engine()
            log.info("TTS engine ready (%s)", _engine.backend)
        return _engine
