"""AI engines for finding who speaks each line.

The casting prompt and the reply parser live in ``cast.py``. This module only
answers one question: given a system prompt and a user prompt, what did the
model reply? Six engines can answer it:

  off                 no AI: the built-in rules name the speakers
  ollama-cloud        Ollama Cloud (ollama.com), with an API key
  ollama-local        Ollama running on this computer (native /api/chat)
  openai-compatible   any OpenAI-compatible server: LM Studio, llama.cpp's
                      llama-server, vLLM, Jan, LocalAI, or a hosted API
  codex-cli           OpenAI's Codex CLI (`codex exec`), with its own sign-in
  claude-cli          Anthropic's Claude Code CLI (`claude -p`), with its own sign-in

Local engines keep the book's text on this computer. The cloud and CLI engines
send each chapter's text to their provider under the user's own account.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from . import env

log = logging.getLogger("voz.ai")


class AIError(RuntimeError):
    """The engine answered, but not usefully (or did not answer at all)."""


class SignInError(PermissionError):
    """A refused key or a CLI that is not signed in: retrying will not help."""


# Tests only: point the Ollama Cloud engine at a stand-in server.
CLOUD_URL = env("AI_URL", "https://ollama.com/v1/chat/completions")

ENGINES: dict[str, dict] = {
    "off": {"label": "Off (built-in rules only)", "kind": "off"},
    "ollama-cloud": {
        "label": "Ollama Cloud", "kind": "http",
        "defaults": {"model": "glm-5.3", "key": "", "chunk_chars": 28000, "timeout": 300},
    },
    "ollama-local": {
        "label": "Ollama on this computer", "kind": "http", "local": True,
        "defaults": {"base_url": "http://127.0.0.1:11434", "model": "", "num_ctx": 16384,
                     "chunk_chars": 12000, "timeout": 900},
    },
    "openai-compatible": {
        "label": "OpenAI-compatible server (LM Studio, llama.cpp, vLLM…)", "kind": "http", "local": True,
        "defaults": {"base_url": "http://127.0.0.1:1234/v1", "model": "", "key": "",
                     "chunk_chars": 12000, "timeout": 900},
    },
    "codex-cli": {
        "label": "Codex CLI (OpenAI)", "kind": "cli", "binary": "codex",
        "defaults": {"model": "", "path": "", "chunk_chars": 28000, "timeout": 600},
    },
    "claude-cli": {
        "label": "Claude Code CLI (Anthropic)", "kind": "cli", "binary": "claude",
        "defaults": {"model": "", "path": "", "chunk_chars": 28000, "timeout": 600},
    },
}

# Local servers worth looking for, and where they usually listen.
LOCAL_SERVERS = [
    {"id": "ollama", "label": "Ollama", "engine": "ollama-local", "base_url": "http://127.0.0.1:11434", "list": "/api/tags"},
    {"id": "lmstudio", "label": "LM Studio", "engine": "openai-compatible", "base_url": "http://127.0.0.1:1234/v1", "list": "/models"},
    {"id": "llamacpp", "label": "llama.cpp server", "engine": "openai-compatible", "base_url": "http://127.0.0.1:8080/v1", "list": "/models"},
    {"id": "jan", "label": "Jan", "engine": "openai-compatible", "base_url": "http://127.0.0.1:1337/v1", "list": "/models"},
]


def config_for(engine: str, saved: dict | None = None) -> dict:
    """The engine's defaults with the saved values laid over them."""
    cfg = dict(ENGINES[engine].get("defaults", {}))
    for k, v in (saved or {}).items():
        if k in cfg and v is not None and v != "":
            cfg[k] = v
    return cfg


def is_local_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1") or host.endswith(".localhost")


def where_text_goes(engine: str, cfg: dict) -> str:
    """One sentence for the Settings window: where a chapter's text is sent."""
    if engine == "off":
        return "No text leaves this computer."
    if engine == "ollama-cloud":
        return "Each chapter's text is sent to Ollama Cloud (ollama.com)."
    if engine in ("ollama-local", "openai-compatible"):
        url = cfg.get("base_url", "")
        if is_local_url(url):
            return "The text stays on this computer."
        return f"Each chapter's text is sent to {urlparse(url).hostname or url}."
    if engine == "codex-cli":
        return "Each chapter's text is sent to OpenAI through your Codex sign-in."
    if engine == "claude-cli":
        return "Each chapter's text is sent to Anthropic through your Claude Code sign-in."
    return ""


# ------------------------------------------------------------------- CLIs
def _search_dirs() -> list[str]:
    """Where CLIs are usually installed. An app opened from Finder gets a bare
    PATH (/usr/bin:/bin:...), so the user's shell PATH cannot be relied on."""
    home = Path.home()
    dirs = os.environ.get("PATH", "").split(os.pathsep)
    dirs += [str(home / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(home / ".npm-global/bin"),
             str(home / ".bun/bin"), str(home / ".volta/bin"), str(home / ".claude/local"),
             str(home / "Library/pnpm"), str(home / ".yarn/bin")]
    # nvm: newest Node first
    nvm = sorted(glob.glob(str(home / ".nvm/versions/node/*/bin")),
                 key=lambda p: [int(x) if x.isdigit() else 0 for x in re.findall(r"\d+", p)], reverse=True)
    dirs += nvm
    seen, out = set(), []
    for d in dirs:
        if d and d not in seen:
            seen.add(d)
            out.append(d)
    return out


def valid_cli_path(engine: str, path: str) -> bool:
    """A user-given CLI path must be an absolute path to the engine's own program."""
    binary = ENGINES[engine]["binary"]
    p = Path(path)
    return p.is_absolute() and p.name in (binary, f"{binary}.exe", f"{binary}.cmd")


def find_cli(engine: str, explicit: str = "") -> str | None:
    binary = ENGINES[engine]["binary"]
    if explicit:
        if valid_cli_path(engine, explicit) and os.access(explicit, os.X_OK):
            return explicit
        return None
    return shutil.which(binary, path=os.pathsep.join(_search_dirs()))


def _cli_env(exe: str) -> dict:
    """Both CLIs may be Node scripts (`#!/usr/bin/env node`): put the CLI's own
    folder (where nvm also keeps node) and the usual places on PATH."""
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(Path(exe).parent)] + _search_dirs())
    env.setdefault("HOME", str(Path.home()))
    # Claude Code reads its sign-in from the login keychain, which needs USER.
    if not env.get("USER") or not env.get("LOGNAME"):
        try:
            import pwd

            name = pwd.getpwuid(os.getuid()).pw_name
            env.setdefault("USER", name)
            env.setdefault("LOGNAME", name)
        except (ImportError, KeyError):
            pass
    env["NO_COLOR"] = "1"
    return env


_SIGN_IN = re.compile(r"not (logged|signed) in|please (run )?/?login|log ?in required|invalid api key|"
                      r"authentication|unauthori[sz]ed|\b401\b|credit balance", re.I)


def _run_cli(argv: list[str], stdin: str, timeout: float, cwd: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout,
                              cwd=cwd, env=_cli_env(argv[0]), check=False)
    except subprocess.TimeoutExpired:
        raise AIError(f"{Path(argv[0]).name} gave no answer within {int(timeout)} seconds") from None
    except OSError as e:
        raise AIError(f"Could not start {argv[0]}: {e}") from None


def _codex(cfg: dict, exe: str, system: str, prompt: str, timeout: float) -> str:
    with tempfile.TemporaryDirectory(prefix="voz-codex-") as work:
        out = Path(work) / "reply.txt"
        argv = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only",
                "--color", "never", "-C", work, "-o", str(out)]
        if cfg.get("model"):
            argv += ["-m", cfg["model"]]
        argv.append("-")  # the prompt comes on stdin
        r = _run_cli(argv, f"{system}\n\n{prompt}", timeout, work)
        reply = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
        if r.returncode != 0 or not reply.strip():
            msg = (r.stderr or r.stdout or "").strip()[-400:]
            if _SIGN_IN.search(msg):
                raise SignInError("Codex is not signed in. Run `codex login` once in a terminal, then try again.")
            raise AIError(f"Codex failed (exit {r.returncode}): {msg or 'no answer'}")
        return reply


def _claude(cfg: dict, exe: str, system: str, prompt: str, timeout: float) -> str:
    with tempfile.TemporaryDirectory(prefix="voz-claude-") as work:
        # No tools, no MCP servers, no saved session: one question, one answer.
        argv = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
                "--no-session-persistence", "--system-prompt", system]
        if cfg.get("model"):
            argv += ["--model", cfg["model"]]
        r = _run_cli(argv, prompt, timeout, work)
        data = None
        try:
            data = json.loads(r.stdout)
        except (json.JSONDecodeError, TypeError):
            pass
        if isinstance(data, dict) and not data.get("is_error") and isinstance(data.get("result"), str):
            return data["result"]
        msg = (data.get("result") if isinstance(data, dict) else None) or (r.stderr or r.stdout or "").strip()
        msg = str(msg)[-400:]
        if _SIGN_IN.search(msg):
            raise SignInError("Claude Code is not signed in. Run `claude` once in a terminal and sign in, then try again.")
        raise AIError(f"Claude Code failed (exit {r.returncode}): {msg or 'no answer'}")


# ------------------------------------------------------------------- HTTP
def _post(url: str, body: dict, key: str, timeout: float, who: str):
    import httpx

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        return httpx.post(url, json=body, headers=headers, timeout=timeout)
    except httpx.ConnectError:
        raise AIError(f"Nothing is answering at {url}. Is {who} running?") from None
    except httpx.TimeoutException:
        raise AIError(f"{who} gave no answer within {int(timeout)} seconds") from None


def _check(r, who: str, model: str) -> None:
    if r.status_code in (401, 403):
        raise SignInError(f"{who} refused the key ({r.status_code}). Check it in Settings.")
    if r.status_code == 404 and "model" in r.text.lower():
        hint = f" Download it first: ollama pull {model}" if who.startswith("Ollama") else ""
        raise AIError(f"{who} has no model called {model!r}.{hint}")
    if r.status_code >= 400:
        raise AIError(f"{who} answered HTTP {r.status_code}: {r.text[:200]}")


def _openai_reply(r) -> str:
    try:
        data = r.json()
        return (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    except (ValueError, AttributeError):
        raise AIError(f"Not an OpenAI-style answer: {r.text[:200]}") from None


def _ollama_cloud(cfg: dict, system: str, prompt: str, timeout: float) -> str:
    body = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "temperature": 0.1,
        "reasoning_effort": "low",
        "max_tokens": 16000,
        "stream": False,
    }
    r = _post(CLOUD_URL, body, cfg["key"], timeout, "Ollama Cloud")
    _check(r, "Ollama Cloud", cfg["model"])
    return _openai_reply(r)


def _ollama_local(cfg: dict, system: str, prompt: str, timeout: float) -> str:
    # The native API, because only it lets us set the context size: Ollama's
    # default (2-4k tokens) would silently cut a chapter short.
    body = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1, "num_ctx": int(cfg["num_ctx"])},
    }
    r = _post(cfg["base_url"].rstrip("/") + "/api/chat", body, "", timeout, "Ollama")
    _check(r, "Ollama", cfg["model"])
    try:
        return (r.json().get("message") or {}).get("content") or ""
    except ValueError:
        raise AIError(f"Not an Ollama answer: {r.text[:200]}") from None


def _openai_compatible(cfg: dict, system: str, prompt: str, timeout: float) -> str:
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    base = {"model": cfg["model"], "messages": [{"role": "system", "content": system},
                                                {"role": "user", "content": prompt}], "stream": False}
    # Servers differ in what they accept: try JSON mode, then plain, then without
    # a temperature (some hosted reasoning models refuse any but the default).
    attempts = [dict(base, temperature=0.1, response_format={"type": "json_object"}),
                dict(base, temperature=0.1), base]
    who = "The server" if is_local_url(cfg["base_url"]) else (urlparse(cfg["base_url"]).hostname or "The server")
    r = None
    for body in attempts:
        r = _post(url, body, cfg.get("key", ""), timeout, who)
        if r.status_code not in (400, 422):
            break
    _check(r, who, cfg["model"])
    return _openai_reply(r)


# ---------------------------------------------------------------- engines
class Engine:
    """One configured engine: ``complete()`` asks it a question."""

    def __init__(self, engine: str, cfg: dict):
        if engine not in ENGINES:
            raise ValueError(f"Unknown AI engine {engine!r}")
        self.id = engine
        self.label = ENGINES[engine]["label"]
        self.cfg = config_for(engine, cfg)

    @property
    def chunk_chars(self) -> int:
        return int(self.cfg.get("chunk_chars") or 28000)

    def problem(self) -> str:
        """Why this engine cannot run yet, or '' when it can."""
        kind = ENGINES[self.id]["kind"]
        if kind == "off":
            return "AI casting is off. Choose an engine in Settings."
        if self.id == "ollama-cloud" and not self.cfg.get("key"):
            return "Add an Ollama Cloud key in Settings."
        if kind == "http" and self.id != "ollama-cloud":
            if not self.cfg.get("base_url"):
                return "Give the server's address in Settings."
            if not self.cfg.get("model"):
                return "Choose a model in Settings."
        if kind == "cli" and not find_cli(self.id, self.cfg.get("path", "")):
            name = ENGINES[self.id]["binary"]
            return f"The `{name}` command was not found. Install it, or give its full path in Settings."
        return ""

    def ready(self) -> bool:
        return not self.problem()

    def complete(self, system: str, prompt: str, timeout: float | None = None) -> str:
        problem = self.problem()
        if problem:
            raise SignInError(problem)
        t = float(timeout or self.cfg.get("timeout") or 300)
        if self.id == "ollama-cloud":
            return _ollama_cloud(self.cfg, system, prompt, t)
        if self.id == "ollama-local":
            return _ollama_local(self.cfg, system, prompt, t)
        if self.id == "openai-compatible":
            return _openai_compatible(self.cfg, system, prompt, t)
        exe = find_cli(self.id, self.cfg.get("path", ""))
        if self.id == "codex-cli":
            return _codex(self.cfg, exe, system, prompt, t)
        return _claude(self.cfg, exe, system, prompt, t)


# -------------------------------------------------------------- discovery
def _get_json(url: str, timeout: float = 0.6):
    import httpx

    try:
        r = httpx.get(url, timeout=timeout)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def list_models(engine: str, cfg: dict) -> list[str]:
    """Models a local (or OpenAI-compatible) server offers."""
    cfg = config_for(engine, cfg)
    import httpx

    base = cfg.get("base_url", "").rstrip("/")
    if engine == "ollama-local":
        url = base + "/api/tags"
    elif engine == "openai-compatible":
        url = base + "/models"
    else:
        return []
    headers = {"Authorization": f"Bearer {cfg['key']}"} if cfg.get("key") else {}
    try:
        r = httpx.get(url, headers=headers, timeout=5)
    except httpx.HTTPError:
        raise AIError(f"Nothing is answering at {base}.") from None
    if r.status_code in (401, 403):
        raise SignInError(f"The server refused the key ({r.status_code}).")
    if r.status_code != 200:
        raise AIError(f"The server answered HTTP {r.status_code} when asked for its models.")
    try:
        return _model_names(r.json())
    except ValueError:
        raise AIError("The server's model list was not JSON.") from None


def _model_names(data) -> list[str]:
    if not isinstance(data, dict):
        return []
    items = data.get("models") if "models" in data else data.get("data")
    names = []
    for m in items or []:
        if isinstance(m, dict):
            n = m.get("name") or m.get("model") or m.get("id")
            if isinstance(n, str) and n:
                names.append(n)
    return sorted(set(names))


def _cli_version(exe: str) -> str:
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10, env=_cli_env(exe))
        return (r.stdout or r.stderr).strip().splitlines()[0][:80] if r.returncode == 0 else ""
    except Exception:
        return ""


def detect(saved: dict | None = None) -> dict:
    """What can answer on this computer: local servers and the two CLIs.
    Only reads (GETs a model list, runs `--version`); it never starts anything."""
    saved = saved or {}

    def server(s):
        data = _get_json(s["base_url"] + s["list"])
        return dict(s, running=data is not None, models=_model_names(data) if data else [])

    def cli(engine):
        path = find_cli(engine, (saved.get(engine) or {}).get("path", ""))
        return {"engine": engine, "found": bool(path), "path": path or "",
                "version": _cli_version(path) if path else ""}

    with ThreadPoolExecutor(max_workers=6) as pool:
        servers = list(pool.map(server, LOCAL_SERVERS))
        clis = list(pool.map(cli, ["codex-cli", "claude-cli"]))
    return {"servers": servers, "clis": clis}
