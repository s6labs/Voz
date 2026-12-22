"""A stand-in for every AI engine during the walk: never a real service or model.

    python tools/walk/fake_ai.py PORT          serve HTTP on 127.0.0.1:PORT
    python tools/walk/fake_ai.py --cli NAME DIR ARGS…
                                               act as the `codex` or `claude` program

Over HTTP it answers in the three shapes Voz speaks:
  POST /cloud/v1/chat/completions   Ollama Cloud (point VOZ_AI_URL here)
  POST /api/chat, GET /api/tags     Ollama on this computer (native API)
  POST /v1/chat/completions,
  GET /v1/models                    an OpenAI-compatible server (LM Studio, llama.cpp)
Each names the speaker of every [Qn] quote from the test book's known lines.
The key "walk-bad-key" is refused with 401. GET /calls counts the calls per
shape. GET /evil serves a page on this (other) origin that tries to make the
reader import a file (the cross-site probe).

As a CLI it reads the prompt on stdin and answers the way `codex exec -o FILE`
or `claude -p --output-format json` does, and counts its calls in DIR/NAME.calls.
The walk writes a two-line `codex` and `claude` into DIR that run this.
"""

from __future__ import annotations

import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.fixtures import DIALOGUE  # noqa: E402

QUOTES = []
for text, who in DIALOGUE:
    m = re.search(r"“([^”]+)”", text)
    if m:
        QUOTES.append((m.group(1)[:14], who))
CHARS = [
    {"name": "Anna", "gender": "female", "aliases": []},
    {"name": "Tom", "gender": "male", "aliases": []},
    {"name": "Mr. Grey", "gender": "male", "aliases": ["Elias"]},
    {"name": "Mrs. Hale", "gender": "female", "aliases": []},
]
calls = {"n": 0, "cloud": 0, "ollama": 0, "openai": 0}

EVIL = """<!doctype html><title>Some other website</title><h1>Some other website</h1><script>
const q = new URLSearchParams(location.search);
const target = q.get('target'), path = q.get('path');
window.__done = (async () => {
  const out = {};
  // A JSON body with no content type: a "simple" request, sent without asking the reader first.
  try { await fetch(target + '/api/open-path', { method: 'POST', mode: 'no-cors', body: new Blob([JSON.stringify({ path })]) }); out.openPath = 'sent'; } catch (e) { out.openPath = String(e); }
  try { await fetch(target + '/api/books/' + q.get('book') + '/export', { method: 'POST', mode: 'no-cors', body: new Blob(['{}']) }); out.export = 'sent'; } catch (e) { out.export = String(e); }
  try { const r = await fetch(target + '/api/books'); out.read = r.status; } catch (e) { out.read = 'blocked'; }
  return out;
})();
</script>"""


def answer(prompt: str) -> str:
    if "Reply with exactly" in prompt:
        return '{"ok": true}'
    speakers = {}
    for qid, rest in re.findall(r"\[Q(\d+)\](.{0,40})", prompt, re.S):
        words = rest.lstrip("“\"' ")[:14]
        speakers[qid] = next((who for start, who in QUOTES if words.startswith(start[:10])), "Unknown")
    return "```json\n" + json.dumps({"characters": CHARS, "speakers": speakers}) + "\n```"


def cli(name: str, folder: str) -> None:
    prompt = sys.stdin.read()
    counter = Path(folder) / f"{name}.calls"
    counter.write_text(str(int(counter.read_text() or 0) + 1 if counter.exists() else 1))
    reply = answer(prompt)
    if name == "codex":
        out = sys.argv[sys.argv.index("-o") + 1]
        Path(out).write_text(reply)
        print("codex: thinking… done")
    else:
        print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": reply}))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/evil":
            return self._send(200, EVIL, "text/html")
        if u.path == "/calls":
            return self._send(200, json.dumps(calls))
        if u.path == "/api/tags":
            return self._send(200, json.dumps({"models": [{"name": "walk-local:8b"}, {"name": "walk-small:3b"}]}))
        if u.path == "/v1/models":
            return self._send(200, json.dumps({"data": [{"id": "walk-openai-model"}]}))
        self._send(404, "{}")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.headers.get("Authorization", "") == "Bearer walk-bad-key":
            return self._send(401, '{"error":"unauthorized"}')
        path = urlparse(self.path).path
        shape = {"/cloud/v1/chat/completions": "cloud", "/api/chat": "ollama", "/v1/chat/completions": "openai"}.get(path)
        if not shape:
            return self._send(404, '{"error":"not found"}')
        calls["n"] += 1
        calls[shape] += 1
        reply = answer(body["messages"][-1]["content"])
        if shape == "ollama":
            if body.get("options", {}).get("num_ctx", 0) < 4096:
                return self._send(400, '{"error":"num_ctx was not set: the chapter would be cut short"}')
            return self._send(200, json.dumps({"message": {"role": "assistant", "content": reply}, "done": True}))
        self._send(200, json.dumps({"choices": [{"message": {"role": "assistant", "content": reply}}]}))


if __name__ == "__main__":
    if sys.argv[1] == "--cli":
        cli(sys.argv[2], sys.argv[3])
    else:
        ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
