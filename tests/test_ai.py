"""The AI engines, each against a stand-in: a local HTTP server that records what
it was sent, and small `codex` / `claude` programs that record their arguments.
No real model, server or CLI account is used."""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from reader import ai as A

REPLY = '{"characters":[{"name":"Anna","gender":"female"}],"speakers":{"0":"Anna"}}'


# ----------------------------------------------------------- HTTP stand-in
class Stand:
    """A tiny HTTP server. ``script`` decides each answer: (status, body)."""

    def __init__(self, script):
        self.seen: list[dict] = []
        stand = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self, body):
                stand.seen.append({"method": self.command, "path": self.path, "body": body,
                                   "auth": self.headers.get("Authorization", "")})
                code, out = script(self.command, self.path, body)
                data = json.dumps(out).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._answer(None)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self._answer(json.loads(self.rfile.read(n) or b"{}"))

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def stand():
    made = []

    def make(script):
        s = Stand(script)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def test_ollama_local_uses_the_native_api_with_a_big_enough_context(stand):
    s = stand(lambda m, p, b: (200, {"message": {"role": "assistant", "content": REPLY}}))
    eng = A.Engine("ollama-local", {"base_url": s.url, "model": "qwen3:8b", "num_ctx": 32768})
    assert eng.ready() and eng.chunk_chars == 12000
    assert eng.complete("sys", "who speaks?") == REPLY
    req = s.seen[0]
    assert req["path"] == "/api/chat"
    assert req["body"]["options"]["num_ctx"] == 32768 and req["body"]["format"] == "json"
    assert req["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert req["auth"] == ""  # no key is sent to a local server


def test_ollama_local_missing_model_says_how_to_get_it(stand):
    s = stand(lambda m, p, b: (404, {"error": "model 'qwen3:8b' not found"}))
    eng = A.Engine("ollama-local", {"base_url": s.url, "model": "qwen3:8b"})
    with pytest.raises(A.AIError, match="ollama pull qwen3:8b"):
        eng.complete("sys", "hi")


def test_nothing_running_is_a_clear_error():
    eng = A.Engine("ollama-local", {"base_url": "http://127.0.0.1:9", "model": "m"})
    with pytest.raises(A.AIError, match="Nothing is answering"):
        eng.complete("sys", "hi", timeout=3)


def test_openai_compatible_falls_back_when_json_mode_or_temperature_is_refused(stand):
    def script(m, p, b):
        if "response_format" in b:
            return 400, {"error": "'response_format.type' must be 'json_schema' or 'text'"}
        if "temperature" in b:
            return 400, {"error": "Unsupported value: 'temperature'"}
        return 200, {"choices": [{"message": {"content": REPLY}}]}

    s = stand(script)
    eng = A.Engine("openai-compatible", {"base_url": s.url + "/v1", "model": "local-model", "key": "sk-local"})
    assert eng.complete("sys", "hi") == REPLY
    assert [r["path"] for r in s.seen] == ["/v1/chat/completions"] * 3
    assert all("reasoning_effort" not in r["body"] for r in s.seen)
    assert s.seen[0]["auth"] == "Bearer sk-local"


def test_ollama_cloud_sends_the_key_and_a_refusal_is_a_sign_in_error(stand, monkeypatch):
    s = stand(lambda m, p, b: (401, {"error": "unauthorized"}) if b["model"] == "bad" else
              (200, {"choices": [{"message": {"content": REPLY}}]}))
    monkeypatch.setattr(A, "CLOUD_URL", s.url + "/v1/chat/completions")
    assert A.Engine("ollama-cloud", {"key": "k-123"}).complete("sys", "hi") == REPLY
    assert s.seen[0]["auth"] == "Bearer k-123" and s.seen[0]["body"]["model"] == "glm-5.3"
    assert s.seen[0]["body"]["reasoning_effort"] == "low"
    with pytest.raises(A.SignInError):
        A.Engine("ollama-cloud", {"key": "k-123", "model": "bad"}).complete("sys", "hi")
    assert A.Engine("ollama-cloud", {}).problem().startswith("Add an Ollama Cloud key")


def test_model_lists_from_both_server_kinds(stand):
    s = stand(lambda m, p, b: (200, {"models": [{"name": "qwen3:8b"}, {"name": "llama3.2:3b"}]}) if p == "/api/tags"
              else (200, {"data": [{"id": "lmstudio-community/qwen3-8b"}]}))
    assert A.list_models("ollama-local", {"base_url": s.url}) == ["llama3.2:3b", "qwen3:8b"]
    assert A.list_models("openai-compatible", {"base_url": s.url + "/v1"}) == ["lmstudio-community/qwen3-8b"]


def test_detect_finds_running_servers_and_starts_nothing(stand, monkeypatch, tmp_path):
    s = stand(lambda m, p, b: (200, {"models": [{"name": "qwen3:8b"}]}))
    servers = [dict(x) for x in A.LOCAL_SERVERS]
    servers[0]["base_url"] = s.url
    for x in servers[1:]:
        x["base_url"] = "http://127.0.0.1:9"
    monkeypatch.setattr(A, "LOCAL_SERVERS", servers)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(A, "_search_dirs", lambda: [str(tmp_path)])
    found = A.detect()
    assert found["servers"][0]["running"] and found["servers"][0]["models"] == ["qwen3:8b"]
    assert not any(x["running"] for x in found["servers"][1:])
    assert all(m == "GET" for m in (r["method"] for r in s.seen))
    assert [c["found"] for c in found["clis"]] == [False, False]


# ------------------------------------------------------------- CLI stand-ins
def _program(folder: Path, name: str, body: str) -> Path:
    """A fake CLI: a Python script that records argv, cwd and stdin next to itself."""
    p = folder / name
    p.write_text(f"#!{sys.executable}\nimport json, os, sys\n"
                 f"LOG = {str(folder / (name + '.log'))!r}\n"
                 "stdin = sys.stdin.read()\n"
                 "json.dump({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'stdin': stdin,"
                 " 'path': os.environ.get('PATH', '')}, open(LOG, 'w'))\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


def _log(folder: Path, name: str) -> dict:
    return json.loads((folder / (name + ".log")).read_text())


def test_codex_cli_runs_read_only_in_an_empty_folder_and_reads_the_last_message(tmp_path):
    exe = _program(tmp_path, "codex", f"""
out = sys.argv[sys.argv.index('-o') + 1]
open(out, 'w').write({REPLY!r})
print('progress chatter that is not the answer')
""")
    eng = A.Engine("codex-cli", {"path": str(exe), "model": "gpt-5.2"})
    assert eng.ready() and eng.complete("SYSTEM TEXT", "PROMPT TEXT") == REPLY
    log = _log(tmp_path, "codex")
    argv = log["argv"]
    assert argv[0] == "exec" and argv[-1] == "-"
    assert {"--skip-git-repo-check", "--ephemeral"} <= set(argv)
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("-m") + 1] == "gpt-5.2"
    assert os.path.realpath(argv[argv.index("-C") + 1]) == os.path.realpath(log["cwd"])
    assert Path(log["cwd"]).name.startswith("voz-codex-")
    assert not Path(log["cwd"]).exists()  # the scratch folder is gone afterwards
    assert "SYSTEM TEXT" in log["stdin"] and "PROMPT TEXT" in log["stdin"]
    assert log["path"].split(os.pathsep)[0] == str(tmp_path)  # node, next to an nvm-installed CLI, is found


def test_codex_not_signed_in(tmp_path):
    exe = _program(tmp_path, "codex", "sys.stderr.write('Error: Not logged in. Run codex login.'); sys.exit(1)\n")
    with pytest.raises(A.SignInError, match="codex login"):
        A.Engine("codex-cli", {"path": str(exe)}).complete("s", "p")


def test_claude_cli_has_no_tools_and_reads_the_json_result(tmp_path):
    exe = _program(tmp_path, "claude", f"""
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": {REPLY!r}}}))
""")
    eng = A.Engine("claude-cli", {"path": str(exe), "model": "sonnet"})
    assert eng.complete("SYSTEM TEXT", "PROMPT TEXT") == REPLY
    log = _log(tmp_path, "claude")
    argv = log["argv"]
    assert argv[0] == "-p" and argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--tools") + 1] == ""
    assert {"--strict-mcp-config", "--no-session-persistence"} <= set(argv)
    assert argv[argv.index("--system-prompt") + 1] == "SYSTEM TEXT"
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert log["stdin"] == "PROMPT TEXT"
    assert Path(log["cwd"]).name.startswith("voz-claude-")


def test_claude_error_results(tmp_path):
    exe = _program(tmp_path, "claude",
                   'print(json.dumps({"type": "result", "is_error": True, "result": "Invalid API key · Please run /login"}))\n')
    with pytest.raises(A.SignInError, match="Claude Code is not signed in"):
        A.Engine("claude-cli", {"path": str(exe)}).complete("s", "p")
    exe = _program(tmp_path, "claude", 'print(json.dumps({"type": "result", "is_error": True, "result": "Overloaded"}))\n')
    with pytest.raises(A.AIError, match="Overloaded"):
        A.Engine("claude-cli", {"path": str(exe)}).complete("s", "p")


def test_cli_timeout(tmp_path):
    exe = _program(tmp_path, "claude", "import time; time.sleep(30)\n")
    with pytest.raises(A.AIError, match="no answer within"):
        A.Engine("claude-cli", {"path": str(exe)}).complete("s", "p", timeout=1)


def test_clis_are_found_with_the_bare_path_an_app_gets(tmp_path, monkeypatch):
    """Opened from Finder, the app's PATH is /usr/bin:/bin:/usr/sbin:/sbin."""
    home = tmp_path / "home"
    nvm = home / ".nvm/versions/node/v24.1.0/bin"
    nvm.mkdir(parents=True)
    local = home / ".local/bin"
    local.mkdir(parents=True)
    _program(nvm, "codex", "")
    _program(local, "claude", "")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    assert A.find_cli("codex-cli") == str(nvm / "codex")
    assert A.find_cli("claude-cli") == str(local / "claude")


def test_a_cli_path_must_name_the_cli_itself(tmp_path):
    sh = _program(tmp_path, "sh", "")
    assert A.find_cli("codex-cli", str(sh)) is None
    assert not A.valid_cli_path("codex-cli", "/bin/sh")
    assert not A.valid_cli_path("claude-cli", "claude")  # relative
    assert A.valid_cli_path("claude-cli", "/opt/tools/claude")
    eng = A.Engine("claude-cli", {"path": str(tmp_path / "missing" / "claude")})
    assert "not found" in eng.problem()


# ------------------------------------------------------------- settings
def test_old_settings_files_become_the_ollama_cloud_engine(tmp_path, monkeypatch):
    from reader import library as L

    monkeypatch.setattr(L, "HOME", tmp_path)
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    (tmp_path / "settings.json").write_text(json.dumps({"ollama_key": "k-old-123", "ai_model": "glm-5.3", "auto_ai": False}))
    s = L.settings()
    assert s["ai_engine"] == "ollama-cloud" and s["auto_ai"] is False
    assert s["ai"]["ollama-cloud"] == {"key": "k-old-123", "model": "glm-5.3"}
    assert L.engine().ready()
    L.save_settings({"ai_engine": "claude-cli", "ai": {"claude-cli": {"model": "sonnet"}}})
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert "ollama_key" not in saved and saved["ai"]["ollama-cloud"]["key"] == "k-old-123"
    assert saved["ai_engine"] == "claude-cli" and saved["ai"]["claude-cli"] == {"model": "sonnet"}
    (tmp_path / "settings.json").write_text("{}")
    assert L.settings()["ai_engine"] == "off"


def test_the_env_key_wins_for_ollama_cloud(tmp_path, monkeypatch):
    from reader import library as L

    monkeypatch.setattr(L, "HOME", tmp_path)
    monkeypatch.setenv("OLLAMA_API_KEY", "k-from-env-999")
    assert L.settings()["ai_engine"] == "ollama-cloud"
    assert L.engine().cfg["key"] == "k-from-env-999"


def test_where_the_text_goes():
    assert A.where_text_goes("ollama-local", {"base_url": "http://localhost:11434"}) == "The text stays on this computer."
    assert "10.0.0.5" in A.where_text_goes("openai-compatible", {"base_url": "http://10.0.0.5:8080/v1"})
    assert "OpenAI" in A.where_text_goes("codex-cli", {})
    assert "Anthropic" in A.where_text_goes("claude-cli", {})


def test_cli_gets_user_for_its_keychain_sign_in(monkeypatch, tmp_path):
    """Without USER, Claude Code cannot read its sign-in and says "Not logged in"."""
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.delenv("LOGNAME", raising=False)
    env = A._cli_env(str(tmp_path / "claude"))
    assert env["USER"] and env["LOGNAME"]
