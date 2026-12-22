# Voz: every feature

Every feature, how to use it, where it lives in the code, and what proves it works.

> **How it is checked**
> - `pytest`: the reader, the server and its gate, the AI engines (against stand-ins), and the app-icon launcher.
> - The browser walkthrough (`node tools/walk/walk.mjs`): every role and workflow in a visible Chrome, including AI casting through each engine (against stand-ins), plus a security probe of the local server.
> - The real app window (WebKit, with its own cache): `tools/window_check.py` photographs and measures the splash, the guide, the library, the reader, playback, Settings and Export.
> - A real novel (*Pride and Prejudice*, 479-page PDF) and a synthetic 500-page novel.

Voz is a Mac app. Drop a PDF on it and it reads the story aloud: one voice for the narrator, and a voice of their own for each character. Voices are made on your computer. Book text leaves the computer only if you choose a cloud AI engine for finding the speakers (Ollama Cloud, Codex or Claude Code), and then only to that provider.

## 0. First look

| # | Feature | How you use it | Where it lives | Proven by |
|---|---|---|---|---|
| 0.1 | Splash screen | Every launch opens on a splash that says what the app is (three cards: any book up to 500 pages and more, a voice for every character, made on this Mac). It offers two buttons: **Launch app** (focused, so Enter works) and **How it works**. A line underneath counts your books and names the one to continue. A PDF dropped on the splash, or opened on the Desktop icon, skips straight to the book. | `#splash`, `showSplash()` / `leaveSplash()` in `web/app.js` | walk: newcomer "the splash says what the product is and how to start" (6 steps), desktop "past the splash" and "a PDF dropped on the splash"; e2e; pytest `test_page_opens_on_the_splash_with_both_choices`; WebKit probe |
| 0.2 | How it works | A pop-up guide with three steps (add a book, press play, make it yours), eight areas covering everything the app does (bringing in a book, tidying the PDF, who is speaking, the Voices panel, listening, the library, audiobooks, privacy), the keyboard keys and the limits. From the splash it ends with **Launch app**. After launch it stays one click away in the top bar. Esc closes it. | `#how` dialog, `openHow()` | walk: newcomer (sections, Esc, Launch app inside the guide, the top-bar button); e2e |
| 0.3 | Always the current page | The page names its stylesheet, script and icon by a fingerprint of their contents (`styles.css?v=…`), so a window holding older copies can never mix them with a new page. Those files are also always rechecked (`no-cache`; an unchanged file is a 304). | `_page()` and `gate` in `server.py` | pytest `test_page_names_its_files_by_their_contents`, `test_page_and_script_always_revalidate`; `tools/window_check.py` on the real window with its stale cache |

## 1. Getting a book in

| # | Feature | How you use it | Where it lives | Proven by |
|---|---|---|---|---|
| 1.1 | Drop a PDF on the window | Drag a PDF anywhere on the window. The whole window turns into a drop target ("Drop your PDF to start reading"). | `web/app.js` drop handlers; `POST /api/books` | walk: newcomer "drop a PDF and listen" |
| 1.2 | Choose a PDF from disk | Click the drop zone and pick a file. | `#file-input` | walk: listener "open a real book from disk" |
| 1.3 | Drop a PDF on the Desktop icon | Drop it on **Voz.app**, or use Open With. If the window is already open, the book goes to it and the window comes forward. | `scripts/make_app.sh` (AppleScript droplet), `app.py --open`, `POST /api/open-path`, `/api/show`, `/api/inbox` | walk: desktop "a PDF dropped on the Desktop icon"; pytest `test_own_window_and_desktop_icon_are_allowed`, `test_launcher.py` (the icon hands off and quits, so a later drop is not lost); checked on the real icon, with the app closed and with it open |
| 1.4 | One window only | A second launch hands its PDFs to the running window and quits. | port file + `/api/ping` in `app.py` | walk: desktop |
| 1.5 | Non-PDFs refused with a reason | A dropped `.txt` gets "Drop a PDF file." A text file named `.pdf` gets "That file is not a PDF" (the `%PDF-` signature is checked). The limit is 1 GB, checked before anything is stored. | `server.upload`, `server._refusal` | walk: newcomer "files that are not PDFs are refused"; pytest `test_size_is_refused_from_the_header` |
| 1.6 | Import progress | Each import shows a row "page N of M" with a bar. A 500-page book takes under a second to read, and the reader is open in about 3.5 s. | `library.import_pdf` (background thread), `GET /api/books/{id}/import` | walk: librarian "a 500-page book opens quickly" |
| 1.7 | The same PDF twice is one book | Books are named by a hash of the file's bytes, so a re-drop opens the existing book with your place and voices. | `library.file_id` | walk: librarian "the same PDF twice is one book" |
| 1.8 | Scanned PDFs explained | If half or more of the pages have no text layer, the import stops with a clear message (there is no OCR). If more than a tenth of the pages are pictures, a notice says they are skipped. | `library._import`, `openBook` toast | code |

## 2. Turning a PDF into a story

| # | Feature | What it does | Where it lives | Proven by |
|---|---|---|---|---|
| 2.1 | Running heads and page numbers removed | Lines repeated at the same height across pages, at the edge of the text block, are dropped, as are page numbers. | `pdf_extract.find_furniture`, `strip_page` | pytest `test_500_pages_fast_and_clean` |
| 2.2 | Paragraphs put back together | Lines are rejoined into paragraphs (by indent, gap and short last lines). Words hyphenated at line ends are rejoined, and so are paragraphs that cross a page break. Drop caps are merged. | `pdf_extract.reflow`, `_join_across_pages` | pytest; *Pride and Prejudice*: 9 unterminated paragraphs left, all genuine |
| 2.3 | Chapters | From the PDF's bookmarks if it has them; else from headings ("Chapter Twelve", "CHAPTER XII", "Prologue"…); else from 10-page sections. | `pdf_extract.extract` | pytest `test_bookmarks_give_chapters`, `test_headings`; walk: desktop "bookmarks become the chapters" |
| 2.4 | A readable title | The PDF's title, unless it is junk ("Microsoft Word - …", "Untitled"); then the file name. | `library._nice_title` | code |
| 2.5 | Markup in a PDF is only text | Titles and text that contain `<script>` or `<img onerror>` are shown as letters and never run. | `esc()` in `web/app.js`, CSP | walk: librarian "markup inside a PDF is shown as text" |

## 3. Who is speaking

| # | Feature | What it does | Where it lives | Proven by |
|---|---|---|---|---|
| 3.1 | Quotes found | Narration is split from dialogue, with “curly”, "straight" or ‘single’ quotes (detected per book). Apostrophes stay words, and a speech that runs over several paragraphs stays one speaker. | `segment.py` | pytest (3 tests) |
| 3.2 | Speakers from the text, offline | Rules cover "said Anna", "Anna asked", "she whispered", "her mother said", Mr./Mrs. names, a speaker continuing in the same paragraph, and two people taking turns. Quotes it cannot place go to "Unknown woman" or "Unknown man". | `cast.rules_speakers` | pytest `test_rules_on_fixture`; *Pride and Prejudice*: 938 of 1,786 lines placed by rules alone |
| 3.3 | Speakers found by AI | An AI engine reads each chapter with every quote tagged and names the speaker. It runs in the background for the chapter you are reading and the next two (if "automatically" is on), and on demand: **Re-check this chapter** or **Whole book**. Long chapters are sent in overlapping parts, sized for the engine (smaller for local models). If a call fails it is tried once more, then the rules are kept and the engine's own reason is shown. Chapters cast by AI get a ● in the chapter list. | `cast.ai_speakers`, `casting.CastWorker`, `reader/ai.py`, `POST /api/books/{id}/cast/ai` | walk: director "cast with AI" and "cast with a local model or a CLI"; pytest `test_ai_cast_path`, `test_parse_ai_reply_tolerant` |
| 3.4 | Six AI engines | **Off** (rules only, the default for new installs). **Ollama on this computer**, through its native API with the context size set (`num_ctx`, default 16,384), so a chapter is never silently cut short. **Any OpenAI-compatible server**: LM Studio, llama.cpp's `llama-server`, vLLM, Jan, LocalAI or a hosted API. It tries JSON mode, then plain, then without a temperature, so servers that refuse an option still work. **Ollama Cloud** with an API key. The **Codex CLI** (`codex exec`, read-only sandbox, empty temporary folder) and the **Claude Code CLI** (`claude -p`, no tools, no MCP servers), each with your own sign-in. A reasoning model's `<think>…</think>` is ignored. | `reader/ai.py` | pytest `tests/test_ai.py` (each engine against a stand-in server or program); walk: director "cast with a local model or a CLI" |
| 3.5 | Voices handed out sensibly | Characters get voices of their gender, the busiest first, all different. The narrator's voice is never given to a character. Past 28 voices, blends of two voices make new ones. | `cast.assign_voices`, `voices.pool` | pytest `test_voice_assignment_distinct_and_gendered` |
| 3.6 | Your choices are kept | A voice you pick is locked: AI re-casting and recounts never change it. | `locked` in `cast.json` | walk: director "hand-picked voices survive the AI pass" |

## 4. The Voices panel

| # | Feature | How you use it | Where it lives | Proven by |
|---|---|---|---|---|
| 4.1 | Narrator voice | Pick from 28 voices (15 female, 13 male; American and British), each with a short description. | `#narrator-voice`; `PUT /api/books/{id}/cast` | walk: director "change the narrator's voice" |
| 4.2 | Character voice and gender | Each character shows a line count, a gender menu and a voice menu. A change applies from the next passage, and only passages where that character speaks are made again. | cast rows; cache keys in `render.block_plan` | walk: director; pytest `test_cache_keys_change_only_where_voice_changes` |
| 4.3 | Hear a voice | ▶ beside any voice plays a short sample. It jumps ahead of background rendering, but never cuts off a passage you are listening to. | `GET /api/voices/{voice}/preview` | walk: director "hear a voice sample"; pytest `test_a_voice_sample_does_not_cut_a_passage_someone_is_hearing` |
| 4.4 | Lines tinted by speaker | Each character's lines are tinted in their own colour (all at least 4.5:1 contrast). Hover a line to see who says it. | `colorFor`, `PALETTE` | walk: director "each speaker's lines are tinted"; axe |

## 5. Listening

| # | Feature | How you use it | Where it lives | Proven by |
|---|---|---|---|---|
| 5.1 | Play within seconds | ▶ plays in about 1–4 s. The first passages of each chapter are short, so they are made fast. | `segment` ramp, `render.Renderer` | walk: newcomer, listener |
| 5.2 | Jump anywhere, play at once | A passage not made yet plays *while* it is made, as a live AAC stream, then is cached. A jump into the middle of a chapter starts in a few seconds instead of waiting for the whole passage. | `Renderer.stream`, `render.stream_adts`, `GET /audio/{ci}/{bi}` | walk: listener "jump deeper into a chapter"; pytest `test_a_passage_streams_while_it_is_made`; WebKit probe |
| 5.3 | No gaps | Two audio players take turns: the next passage loads while this one plays. | `A[0]`, `A[1]` in `app.js` | walk: listener "a passage heard while it was made plays to its end, then the next" |
| 5.4 | The text follows the voice | The passage being read is highlighted, and the page scrolls to keep it in view. | `highlight()` | walk: newcomer "the text follows the voice" |
| 5.5 | Move around | ↺ / ↻ go back or forward one passage (↺ restarts the passage after 3 s in). ⏮ / ⏭ move by chapter. Click any chapter in the list, or click any sentence to read from its passage. | player bar, chapter list, `#page` | walk: listener "listen and move around" |
| 5.6 | Speed | 0.75× to 1.5×, applied by the player, so nothing is re-made. | `#speed` | walk: listener "speed 1.25×" |
| 5.7 | Keyboard | Space plays or pauses. ← and → move one passage. The text page can be focused and scrolled with the keyboard. | `keydown` handler | walk: listener (3 keyboard steps) |
| 5.8 | Status line | Shows chapter and passage, how many passages are ready ahead, the render speed, and export progress. | `poll()` | walk: newcomer "the player says how far ahead audio is ready" |
| 5.9 | Rendering ahead, smartly | One worker works through, in order: the passage you wait for, then up to 30 passages ahead (about 20 min) plus the start of the next chapter, then exports. A jump interrupts lower-priority work between sentences. | `Renderer._next_job`, `_rank` | pytest; walk |
| 5.10 | Come back later | Your chapter, passage, position in it and speed are saved every 5 s and on pause. Reopening continues there. A damaged progress file reads as "the start" instead of breaking the library. | `PUT /api/books/{id}/progress`, `library.progress` | walk: listener "come back later"; pytest `test_a_bad_progress_file_cannot_break_the_library` |
| 5.11 | Pause means pause | Pressing pause while the next passage is still loading (after a jump or ⏭) stays paused: the audio that arrives later does not start by itself. | `playTicket` in `playFrom` / `pause` | walk: listener "pause while the next passage is still loading stays paused"; `tools/window_check.py` (6 s silence check) |

## 6. The library

| # | Feature | How you use it | Where it lives | Proven by |
|---|---|---|---|---|
| 6.1 | Your books | Each book shows pages, chapters, % read and audio size, with **Start reading** / **Continue**. The most recent is first. | `#shelf`, `GET /api/books` | walk: librarian "the shelf shows progress and audio size" |
| 6.2 | Delete audio | Frees the disk space a book's audio uses (about 350 MB at most for 16 hours). Text, place and voices are kept. Asks first. | `DELETE /api/books/{id}/audio` | walk: librarian "delete a book's audio" |
| 6.3 | Remove a book | Deletes the book, its audio and your place. The PDF on disk is never touched. Asks first. | `DELETE /api/books/{id}` | walk: librarian "remove a book" |

## 7. Export

| # | Feature | How you use it | Where it lives | Proven by |
|---|---|---|---|---|
| 7.1 | Audiobook file | **Export** → **This chapter** or **Whole book** saves an `.m4b` with chapter marks to the Desktop. It plays in Apple Books, Music and most audiobook players. Missing passages are made first, with progress and time left. | `POST /api/books/{id}/export`, `reader/export.py` | walk: exporter "export this chapter" (ffprobe: duration and chapter marks) |
| 7.2 | Stop an export | **Stop export** ends a long export. Passages already made are kept, so a later export continues from there. | `DELETE /api/books/{id}/export` | walk: exporter "export the whole book, then cancel it" |
| 7.3 | Show in Finder | After an export, opens Finder at the file. It only opens files this app exported. | `POST /api/reveal` | pytest `test_reveal_opens_only_finished_exports` (the walk does not click it: it would open Finder) |

## 8. Settings

| # | Feature | How you use it | Where it lives | Proven by |
|---|---|---|---|---|
| 8.1 | Choose an AI engine | **AI engine** picks one of the six engines. Each shows only its own fields: server address, model, API key, program path or context size. Under the menu, one line says where a chapter's text goes ("The text stays on this computer", "…sent to Anthropic through your Claude Code sign-in"). What you type for one engine is kept while you look at another, and everything is saved together. | `#settings`, `showEngine()`; `GET/PUT /api/settings` | walk: director "choose … in Settings" (4 engines); pytest `test_choosing_an_engine_and_its_settings` |
| 8.2 | Find on this computer | Lists the local servers that are running (Ollama on 11434, LM Studio on 1234, llama.cpp on 8080, Jan on 1337) with their models, and finds the `codex` and `claude` programs even when the app is opened from Finder with a bare PATH. **Use …** fills in the address and the first model. It only reads: it never starts a server or downloads a model. | `GET /api/ai/detect`, `ai.detect()`, `ai.find_cli()` | pytest `test_detect_finds_running_servers_and_starts_nothing`, `test_clis_are_found_with_the_bare_path_an_app_gets` |
| 8.3 | Model list | For a local server, the Model box suggests the models the server has, and fills in the first one when it is empty. | `POST /api/ai/models` | walk: director (local engines); pytest `test_model_lists_from_both_server_kinds` |
| 8.4 | Keys | An API key is stored only on this computer (`settings.json`, readable by you alone) and is never shown again in full, only as `abcd…wxyz`. `OLLAMA_API_KEY` in the environment wins for Ollama Cloud. **Remove key** deletes a saved key. | `PUT /api/settings` | walk: director "a working key is accepted and saved", "the key can be removed again"; pytest |
| 8.5 | Test before saving | **Test** asks the engine as typed (nothing is saved) a tiny question, and says why it failed: a refused key, a CLI that is not signed in, nothing answering at the address, or a model the server doesn't have (with the `ollama pull` line to fix it). | `POST /api/settings/test` | walk: director "a refused key is reported"; pytest `test_testing_a_typed_key_does_not_save_it_and_says_why`, `test_codex_not_signed_in`, `test_claude_error_results` |
| 8.6 | Automatic casting | Whether AI casting runs on its own as you read. Unusable values (an unknown engine, a `file://` address, a path to a program that isn't the CLI, a model name with shell characters) are refused with a reason. | `PUT /api/settings` | pytest `test_engine_settings_refuse_unusable_values` (12 cases); walk: security |
| 8.7 | Settings from before | A settings file from before engines existed (just an Ollama Cloud key and model) is read as the Ollama Cloud engine. | `library.settings()` | pytest `test_old_settings_files_become_the_ollama_cloud_engine` |

## 9. Safety of the local server

| # | Feature | What it does | Where it lives | Proven by |
|---|---|---|---|---|
| 9.1 | Answers only its own window | The server listens on 127.0.0.1 only. It answers only its own host names (blocking DNS rebinding) and only its own page or no browser at all (the Desktop icon). Writes must be JSON or a PDF upload, so another website open in your browser cannot make it import, export or read anything. | `server._refusal` / `gate` | walk: security (cross-site checks, including the AI detect and test endpoints); pytest `test_other_websites_are_refused`, `test_detect_and_model_list_answer_only_our_own_window` |
| 9.2 | Security headers | Strict Content-Security-Policy (no inline script, no framing), nosniff, no referrer. | `SECURITY_HEADERS` | walk: security headers; pytest `test_security_headers` |
| 9.3 | Bad input refused with a reason | Every endpoint validates its numbers, lists and names and answers a 400 that says what was wrong, never a crash. | `_whole`, `_obj` in `server.py` | walk: security (input checks, including AI settings); pytest |
| 9.4 | Ids reach only books | Book ids must be 16 hex characters, so paths like `../../settings` reach nothing. | `library.book_dir` | walk: security (7 id checks) |

## 10. Install and app

| # | Feature | What it does | Where it lives |
|---|---|---|---|
| 10.1 | One-step install | `scripts/install.sh` sets up Python 3.12, about 450 MB of voice models (SHA-256 checked) and the Desktop app. | `scripts/` |
| 10.2 | Fast voices on Apple silicon | Kokoro-82M runs on MLX (the GPU) at several times real time, with ONNX on the CPU as a fallback. | `reader/tts.py` |
| 10.3 | Its own icon and name in the Dock | | `app.py _brand_process`, `scripts/make_icon.swift` |
| 10.4 | Log file | Written to `~/Library/Logs/Voz.log`. Keys are never logged. | `app.py` |
| 10.5 | Moving from Story Reader | Voz was called Story Reader during development. Its library moves to `~/Library/Application Support/Voz/` on first run (never over an existing one), and `STORY_READER_*` environment variables are still read. | `library.move_old_home`, `reader.env` |

## Not built

| Feature | Why |
|---|---|
| OCR for scanned PDFs | Not built: scans are refused with a message. |
| Starting exactly at a clicked sentence | Clicking a sentence starts its passage (a passage is about 2–4 sentences). |
| Languages other than English | The model has some, but the voice list and the casting rules are tuned for English. |
