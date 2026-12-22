# Contributing to Voz

Thanks for helping. Voz is small and plain on purpose: Python on the server, plain HTML, CSS and JavaScript in the window, and no build step. Please keep it that way.

## Set up

You need macOS on Apple Silicon, Python 3.12, [uv](https://docs.astral.sh/uv/) and ffmpeg (`brew install ffmpeg`).

```bash
git clone https://github.com/s6labs/Voz.git
cd Voz
uv venv -p 3.12 .venv
uv pip install -p .venv/bin/python -r requirements-dev.txt
uv pip install -p .venv/bin/python --no-deps mlx-audio==0.6.13
scripts/fetch_models.sh          # ~450 MB of voice models, checksummed
.venv/bin/python app.py          # opens the window
```

`scripts/install.sh` does all of this and also builds `Voz.app` on your Desktop.

## Before you open a pull request

```bash
.venv/bin/ruff check .                 # lint
.venv/bin/python -m pytest -q          # unit and server tests
```

The tests use stand-ins for every AI engine (a local HTTP server and fake `codex` / `claude` programs). They never call a real model or account. The voice test skips itself when the models have not been fetched.

For changes to the window, also run the browser walkthrough. It drives the real page in Chrome through every workflow and runs a security probe of the local server:

```bash
npm install
WALK_DIR=/tmp/voz-walk node tools/walk/walk.mjs     # add --headless to hide the browser
```

Results go to `tools/walk/report/` (`notes.md` lists every problem found).

## What a good change looks like

- **One topic per pull request**, with a short description of what changed and why.
- **Tests with the change.** A bug fix comes with a test that fails without it.
- **No new dependencies without a reason.** Pin new ones exactly in `requirements.txt`, and add their licence to `NOTICE`.
- **Privacy stays the default.** Book text leaves the computer only through an AI engine the user chose, and the Settings window says where it goes. Keep it that way.
- **The local server stays closed.** It answers only its own window (see `SECURITY.md`). New endpoints go through the same gate and must refuse bad input with a 4xx and a reason, never a 500.
- **Cached audio names.** If a change alters how text sounds, bump `ENGINE_VERSION` in `reader/tts.py`.

## Adding an AI engine

Engines live in `reader/ai.py`. An engine takes a system prompt and a user prompt and returns the model's text; `reader/cast.py` builds the prompt and reads the reply. To add one:

1. Add it to `ENGINES` with its defaults.
2. Handle it in `Engine.complete()` and `Engine.problem()`.
3. Give it a sentence in `where_text_goes()`.
4. Add a stand-in test to `tests/test_ai.py`.

## Reporting bugs and asking for features

Use the issue templates. For a security problem, don't open an issue: follow [SECURITY.md](SECURITY.md).

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE), and you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
