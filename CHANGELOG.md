# Changelog

All notable changes to Voz are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and Voz uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- Tests run on their own library folder, never the real one (`tests/conftest.py`).
- Dependencies: actions/checkout 7, astral-sh/setup-uv 7, playwright-core 1.66.1 (browser walkthrough only).

## [0.1.0] - 2026-12-22

The first public release.

### Added

- **Reading a PDF aloud.** Drop a PDF (500 pages and more) on the window or the app icon, and Voz reads it with a different voice for the narrator and for each character.
  - Voices are made on your computer by Kokoro-82M: 28 English voices (American and British), plus blends when a book has more characters.
  - Audio is made just ahead of you, played without gaps, and kept in a small cache.
- **Tidying the PDF.** Running heads, page numbers and footers are removed; hyphenated words, drop caps and paragraphs split across pages are rejoined; chapters come from bookmarks or headings.
- **Finding the speakers.** Built-in rules ("said Anna", turn-taking) work with no AI. An AI engine, chosen in Settings, can name the speaker of every line instead:
  - a local model through **Ollama** (native API, with a set context size so chapters are not cut short);
  - any **OpenAI-compatible server**, such as LM Studio, llama.cpp's `llama-server`, vLLM, Jan or LocalAI;
  - **Ollama Cloud**, with an API key;
  - the **Codex CLI** (`codex exec`) or the **Claude Code CLI** (`claude -p`), using your own sign-in.
- **Settings.** Settings finds running local servers and installed CLIs, lists a server's models, tests an engine before saving it, and says where a chapter's text is sent.
- **Voices panel.** Pick the narrator's voice, and change any character's voice or gender. A change re-renders only that character's lines.
- **Library.** Books, places and speeds are remembered. "Delete audio" frees the cache.
- **Export.** One chapter or the whole book as an `.m4b` audiobook with chapter marks.
- **Mac app.** `scripts/make_app.sh` builds `Voz.app`, which also accepts PDFs dropped on its icon.
- **Safety.** The local server answers only its own window (see `SECURITY.md`).

### Changed

- The app was called Story Reader during development. Its library in `~/Library/Application Support/Story Reader/` is moved to `…/Voz/` on first run. `STORY_READER_*` environment variables are still read.

[Unreleased]: https://github.com/s6labs/Voz/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/s6labs/Voz/releases/tag/v0.1.0
