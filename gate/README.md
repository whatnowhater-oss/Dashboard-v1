# Fail-closed approval gate

The kit's original `claude_hooks_settings.json` points Claude Code at the backend with a `"type": "http"` hook. Claude Code treats an HTTP hook that can't connect, returns non-2xx, returns a body it can't parse, or times out as a non-blocking error, so the tool call runs. If the Forge hub isn't running, every `git push`, `rm` and `Remove-Item` goes straight through with no approval.

This folder replaces that with a command hook that blocks on any failure.

## Install

1. Copy `forge_gate_hook.py` somewhere stable, for example `C:/forge/gate/forge_gate_hook.py`.
2. Merge `claude_hooks_settings.json` into `~/.claude/settings.json`, replacing the old `"type": "http"` entry, and fix the path in `args` to match step 1. Use forward slashes. If `python` isn't on PATH, use `py` or the full path to `python.exe` in `command`.
3. With the hub stopped, ask Claude to run `git status`. It should be blocked with `Forge approval gate blocked this call (fail-closed): backend unreachable ...`. Start the hub and try again.

## How it fails closed

Two layers, so a gap in one is covered by the other:

`forge_gate_hook.py` exits 2 (Claude Code's "block this tool call") on connection refused, timeout, HTTP errors, non-JSON or unrecognised answers, malformed hook input, bad config, and any exception in the script itself. The only ways through are an empty `{}` from the backend (command isn't gated) or an explicit `permissionDecision: "allow"`. A backend `deny` is passed through as JSON and also exits 2.

`"onFailure": "block"` on the hook covers what the script can't: Python missing, the script path wrong, or the hook hitting its `timeout`. This field needs Claude Code v2.1.295 or later. Older versions ignore it, which leaves those cases fail-open, so keep Claude Code current.

## Timeouts

The backend waits up to 120 s for a human. The wrapper waits 135 s (`FORGE_GATE_TIMEOUT`). The hook `timeout` is 150 s. Each must be longer than the one before it, or a slow human approval turns into a block (safe, but annoying).

## Config

`FORGE_GATE_URL` (default `http://127.0.0.1:8765/api/hooks/pre-tool-use`) and `FORGE_GATE_TIMEOUT` (seconds, default 135). The wrapper ignores system proxy settings so a corporate proxy can't intercept the loopback call.

## Tests

```
pip install pytest fastapi uvicorn httpx pydantic python-multipart
python -m pytest gate/tests -q
```

Without fastapi/uvicorn/httpx the broken-backend tests still run and the real-backend tests skip. The real-backend tests find `forge_local_backend.py` at `backend/`, the repo root, inside `forge_win11_local_backend.zip`, or at `FORGE_BACKEND_PATH`.
