# How Voz works

## What happens when you drop a PDF

1. **Upload.** The window posts the file to the local server (`server.py`, 127.0.0.1 only). The file must start with `%PDF-`.
2. **Extract** (`reader/pdf_extract.py`). pypdfium2 reads every line with its position on the page. Then:
   - **Running heads and folios.** A line counts as one when it sits at the edge of the text block, stands apart from it, and repeats at the same height on many pages. Page numbers are dropped.
   - **Paragraphs.** Lines become paragraphs by indent, by the gap above them, and by a short last line.
   - **Words and page breaks.** Hyphenated words and drop caps are rejoined, and so are paragraphs cut by a page break.
   - **Chapters.** These come from the PDF's bookmarks, else from headings ("Chapter 12", "PROLOGUE", "IV"), else from 10-page sections.
3. **Segment** (`reader/segment.py`).
   - Each paragraph is split into narration and quotes. Double or single quote style is detected per book.
   - Sentences are packed into **passages** of about 25 seconds. The first passages of a chapter are shorter, so audio starts fast.
4. **Cast** (`reader/cast.py`).
   - Rules name the speakers at import.
   - If an AI engine is chosen in Settings, `reader/casting.py` sends each chapter to it with every quote tagged `[Q12]` (see **AI engines** below). It does the chapter you are reading first, then the next two, or the whole book on request.
   - Every character gets the best unused voice of their gender. Blends are used when the plain voices run out.
5. **Render** (`reader/render.py`).
   - One worker turns passages into audio with Kokoro. It runs on the GPU through MLX (`reader/tts.py`), with ONNX on the CPU as a fallback.
   - Each passage is encoded to AAC 48 kb/s and named by a hash of its words and voices. A voice change therefore re-renders only the passages that character speaks in.
   - The worker serves, in order:
     1. passages the player is waiting for, ranked by distance from where you are;
     2. the next 30 passages;
     3. export jobs.
   - A more urgent passage interrupts the current render at its next sentence.
   - A passage that is not made yet plays while it is being made. Each spoken piece goes into a `Live` buffer, and the server streams it as AAC (`stream_adts`) until the cached file exists. If that render is interrupted, the stream fails, so the player asks again instead of skipping.
   - The server (`server.py`) answers only its own window and the app icon. Its `gate` refuses other host names, other origins and non-JSON writes, and adds security headers.
6. **Play** (`web/app.js`).
   - Two `<audio>` elements take turns, one playing while the next loads, so there are no gaps.
   - The highlighted text follows the passage being read.
   - Your place is saved every 5 seconds.

## Where things are

| Path | What |
|---|---|
| `app.py` | Window (pywebview), single-instance hand-off, `--server` mode |
| `server.py` | HTTP API |
| `reader/` | The pipeline above, plus `ai.py` (AI engines), `library.py` (storage, settings) and `export.py` (.m4b) |
| `web/` | The interface: plain HTML, CSS and JS, with no build step. It opens on a splash (`#splash`) with **Launch app** and a **How it works** guide (`#how`). |
| `scripts/` | `install.sh`, `fetch_models.sh` (checksummed), `make_app.sh`, `make_icon.swift` |
| `tools/window_check.py` | Test only: run by `app.py` when `VOZ_WINDOW_CHECK` is set. It drives the real window through WebKit's own script call (pywebview's `evaluate_js` uses `eval`, which the page's CSP refuses) and photographs it. |
| `tests/` | `test_reader.py`, `test_server.py` and `test_launcher.py` (pytest), `fixtures.py` (500-page novel PDF), `e2e_ui.py` (Chrome) |
| `tools/walk/` | The browser walkthrough: `walk.mjs` (roles, flows, security probe), `engine.mjs` (the walkthrough engine), `fake_ai.py` (stand-in for every AI engine, including the `codex` and `claude` programs), `make_data.py` (test books), `endpoints.py` (endpoint list from the router) |
| `~/Library/Application Support/Voz/` | Books, cast, progress, audio cache, `settings.json` (0600: the AI engine, its settings and any key). Set `VOZ_HOME` to use another folder. |

## AI engines

`reader/ai.py` answers one question: given a system prompt and a user prompt, what did the model reply? `reader/cast.py` builds the prompt (the chapter with every quote tagged, plus the characters already known) and reads the reply leniently (code fences, prose around the JSON, trailing commas, a reasoning model's `<think>` block).

| Engine | How Voz calls it | Text goes to |
|---|---|---|
| Off | Not at all: the rules name the speakers | Nowhere |
| Ollama on this computer | `POST /api/chat` (native API) with `format: json` and `options.num_ctx`. Ollama's OpenAI-compatible endpoint can't set the context size, and its 2–4k default would silently cut a chapter short. | This computer |
| OpenAI-compatible server | `POST {base}/chat/completions`, trying JSON mode, then plain, then without a temperature | This computer, or the server you named |
| Ollama Cloud | `POST https://ollama.com/v1/chat/completions` with your key | ollama.com |
| Codex CLI | `codex exec --skip-git-repo-check --ephemeral --sandbox read-only -C <empty temp dir> -o <file> -`, with the prompt on stdin | OpenAI, under your sign-in |
| Claude Code CLI | `claude -p --output-format json --tools "" --strict-mcp-config --no-session-persistence --system-prompt …`, with the prompt on stdin, in an empty temp dir | Anthropic, under your sign-in |

- **Chunk size per engine.** Chapters are sent in overlapping parts: 28,000 characters for cloud engines and CLIs, and 12,000 for local models (`chunk_chars`).
- **Finding the CLIs.** An app opened from Finder gets a bare `PATH`. `find_cli()` also looks in `~/.local/bin`, Homebrew, npm, Bun, Volta, pnpm and every nvm Node (newest first). It runs the CLI with its own folder first on `PATH` (so a Node-based CLI finds `node`), and with `USER` set (Claude Code needs it to read its sign-in from the keychain).
- **Errors.** A refused key or a CLI that isn't signed in is a `SignInError`: the worker stops that book's queue, because retrying won't help. Any other failure is tried once more, then the chapter keeps its rules casting and the reason is shown in the Voices panel.
- **One at a time.** One background worker casts chapters in order. A local model shares the GPU with the voice model, so casting can slow rendering a little while it runs.

## Things worth knowing

- **Speed is set by the GPU.** Kokoro on MLX runs at several times real time on Apple silicon, and the first call is faster. Shorter model calls (`MAX_PHONEMES = 180`) make interrupts quick.
- **Don't benchmark with a server running.** A test server left running shares the GPU and halves every measurement.
- **macOS permission.** If the code lives in a protected folder (Desktop, Documents, Downloads), the first launch of `Voz.app` triggers macOS's folder permission prompt. Until it is allowed, the Python process waits silently. Rebuilding the app changes its signature and asks again.
- **Cached audio names.** `ENGINE_VERSION` in `reader/tts.py` is part of every audio file's name. Bump it when a change would alter how text sounds.
- **Environment names.** Settings read from the environment use `VOZ_` names (`VOZ_HOME`, `VOZ_EXPORT_DIR`, `VOZ_MODELS`, `VOZ_BACKEND`). The `STORY_READER_` names of the development builds still work.
