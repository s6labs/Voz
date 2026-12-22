# Voz

**Drop a PDF and hear the story.** Voz reads books aloud on your Mac with a different voice for the narrator and for each character. The voices are made on your computer, and an AI engine of your choice works out who says each line: a local model, Ollama Cloud, or the Codex or Claude Code command-line tools.

[![CI](https://github.com/s6labs/Voz/actions/workflows/ci.yml/badge.svg)](https://github.com/s6labs/Voz/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

![Voz reading Pride and Prejudice: chapters on the left, the text with the current passage highlighted in the middle, and the cast of voices on the right](docs/images/reader.png)

## What it does

- **A voice per character.** There are 28 English voices (15 female and 13 male, American and British) from [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M). When a book has more characters than that, Voz blends two voices to make new ones. You can change any voice in the Voices panel, and only that character's lines are made again.
- **Voices made on your computer.** Kokoro runs on the Apple-silicon GPU through MLX, and falls back to ONNX on the CPU. No audio leaves your Mac.
- **Long books.** A 500-page novel imports in about a second, and the first audio plays within a few seconds. Audio is made just ahead of you and kept in a small cache.
- **Cleans up the PDF.** Page numbers, running heads and footers are removed. Hyphenated words, drop caps and paragraphs split across pages are joined back together. Chapters come from bookmarks or headings.
- **Audiobook export.** Save one chapter or the whole book as an `.m4b` with chapter marks.
- **A real Mac app.** `Voz.app` opens PDFs dropped on its icon, remembers your place, and has keyboard controls.

## Finding the speakers: pick your AI engine

Built-in rules ("said Anna", two people taking turns) always work with no AI. For better casting, choose an engine in **Settings**:

| Engine | What you need | Where the book's text goes |
|---|---|---|
| **Ollama** on this computer | [Ollama](https://ollama.com) running, plus a model (`ollama pull qwen3:8b`, for example) | Stays on your computer |
| **OpenAI-compatible server** | [LM Studio](https://lmstudio.ai), llama.cpp's `llama-server`, vLLM, Jan, LocalAI, or any `/v1/chat/completions` endpoint | Stays on your computer (or goes to the server you name) |
| **Codex CLI** | OpenAI's [Codex CLI](https://github.com/openai/codex), signed in (`codex login`) | OpenAI, under your account |
| **Claude Code CLI** | Anthropic's [Claude Code](https://docs.claude.com/en/docs/claude-code), signed in | Anthropic, under your account |
| **Ollama Cloud** | An [Ollama Cloud](https://ollama.com) API key | ollama.com |
| **Off** | Nothing | Nowhere (the default) |

**Find on this computer** lists the local servers that are running, with their models, and finds the `codex` and `claude` programs. **Test** checks an engine before you save it. Under the menu, Settings always says where a chapter's text will go.

![The Settings window with the Claude Code CLI chosen](docs/images/settings.png)

Small local models do a reasonable job and larger ones do better. Whatever the engine, check the Voices panel and fix anyone it got wrong; voices you pick by hand are never changed by the AI.

## Install

Voz needs **macOS on Apple silicon** (M1 or later), [uv](https://docs.astral.sh/uv/) and ffmpeg (`brew install uv ffmpeg`).

```bash
git clone https://github.com/s6labs/Voz.git
cd Voz
scripts/install.sh
```

The install script sets up a Python 3.12 environment and downloads about 450 MB of voice models, checking each file's SHA-256. It then builds `Voz.app` on your Desktop (pass a folder to `scripts/make_app.sh` to put it elsewhere).

## Use it

1. Open **Voz**. macOS may ask whether Voz can use the folder the code is in: click **Allow**.
2. Drop a PDF on the window or on the app icon, and press ▶.
3. Click any sentence to read from there. **Space** plays or pauses, and **←** and **→** move one passage. The speed goes from 0.75× to 1.5×.
4. In the **Voices** panel, pick the narrator, change any character's voice or gender, and press ▶ to hear a sample.
5. In **Settings**, choose an AI engine.

Reopen a book from the library and Voz continues where you stopped. Press **How it works** in the app for a full tour.

### From the command line

| Command | What it does |
|---|---|
| `.venv/bin/python app.py` | Opens the window. |
| `.venv/bin/python app.py --open book.pdf` | Opens a book, or hands it to the window that is already open. |
| `.venv/bin/python app.py --server` | Runs Voz in a browser tab at http://127.0.0.1:7321 instead of a window. |
| `.venv/bin/python app.py --version` | Prints the version. |
| `scripts/make_app.sh [folder]` | Rebuilds `Voz.app`. |

Your library is in `~/Library/Application Support/Voz/`, and the log is `~/Library/Logs/Voz.log`.

| Environment variable | Effect |
|---|---|
| `VOZ_HOME` | Use another folder for the library and settings. |
| `VOZ_EXPORT_DIR` | Where exports are saved (default: the Desktop). |
| `VOZ_BACKEND` | `mlx` (default) or `onnx` for the voice model. |
| `OLLAMA_API_KEY` | An Ollama Cloud key, used before the one saved in Settings. |

## Privacy and safety

- Your books, audio and settings stay on your computer. Book text leaves it only for a cloud AI engine you chose, and Settings tells you which one.
- Keys are stored with owner-only permissions and are never shown again in full.
- Voz's local server listens on `127.0.0.1` and answers only its own window. Other websites open in your browser are refused. See [SECURITY.md](SECURITY.md).

## Limits

- **Scanned PDFs** with no text layer are refused with a clear message: there is no OCR.
- **English only.** The voice model has other languages, but the voice list and the casting rules are tuned for English.
- **Speed.** Voices are made several times faster than real time on Apple silicon, so listening never waits after the first passage. Exporting a whole long book (about 16 hours of audio) still takes a few hours of background work.
- **Other platforms.** Voz is built and tested on macOS. `--server` mode may work elsewhere with the ONNX back end, but it is untested.

## How it works and contributing

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the pipeline from PDF to audio, and how each AI engine is called.
- [FEATURES.md](FEATURES.md): every feature, where it lives in the code, and the test that proves it.
- [CONTRIBUTING.md](CONTRIBUTING.md): set up, test, and send a change. Please also read the [Code of Conduct](CODE_OF_CONDUCT.md).
- [CHANGELOG.md](CHANGELOG.md): release notes.

## Licence

Voz is licensed under the [Apache License 2.0](LICENSE). © 2026 S6 Labs LLC.

It is built on open-source work. See [NOTICE](NOTICE) for every component and its licence, including the GPL-3.0 phoneme libraries (phonemizer, espeak-ng) that kokoro-onnx uses at run time.

| Component | Licence |
|---|---|
| Kokoro-82M weights | Apache-2.0 |
| kokoro-onnx, mlx, mlx-audio, onnxruntime, FastAPI | MIT |
| phonemizer, espeak-ng | GPL-3.0-or-later (installed separately, not included) |
| pypdfium2 / PDFium | Apache-2.0 / BSD-3-Clause |
| pywebview, Uvicorn, HTTPX, NumPy | BSD-3-Clause |
