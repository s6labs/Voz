# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue:

- through GitHub: **Security → Report a vulnerability** on this repository; or
- by email to **support@s6labs.com**, with "Voz security" in the subject.

Say what you found, how to reproduce it, and which version or commit you tested. We aim to reply within 5 working days and to agree a fix and disclosure date with you.

## Supported versions

Security fixes go into the latest release on `main`.

## How Voz is built to be safe

Voz runs a small web server on your computer that only its own window talks to.

- **Local only.** The server listens on `127.0.0.1`, never on the network.
- **Only its own window.** Requests must name `127.0.0.1` or `localhost` as the host, which stops DNS-rebinding pages. Requests that carry another site's `Origin` or `Sec-Fetch-Site` are refused. Writes must be JSON or a PDF upload, so another website cannot send a "simple" cross-site request.
- **Strict page policy.** The window's page has a Content-Security-Policy with no inline or eval'd script, and `X-Frame-Options: DENY`.
- **Input is checked.** Book ids, chapter numbers, voices and settings are validated, and bad input gets a 4xx with a reason.
- **Settings.** AI keys are stored in `settings.json` with mode `0600` and are never sent back to the page whole. Server addresses must be `http(s)`. A CLI path must point to the `codex` or `claude` program itself.
- **CLIs.** The Codex and Claude Code engines run with an argument list (never a shell), in an empty temporary folder, with the prompt on standard input. Codex runs in its read-only sandbox, and Claude Code runs with no tools and no MCP servers.
- **Where book text goes.** It leaves the computer only through the AI engine you chose in Settings, and the window says where that is. With a local model, or with AI turned off, it stays on your computer.

The browser walkthrough (`tools/walk/walk.mjs`) includes a security probe that checks these rules from another origin, with bad input, and directly against the API.
