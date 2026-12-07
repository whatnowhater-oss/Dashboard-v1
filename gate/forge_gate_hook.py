#!/usr/bin/env python3
"""
Fail-closed PreToolUse command hook for the Forge approval gate.

Why this exists
---------------
The kit originally wired Claude Code straight to the backend with a
`"type": "http"` hook. Claude Code treats an HTTP hook that can't connect,
returns non-2xx, returns a non-JSON body, or times out as a NON-BLOCKING
error: the tool call goes ahead. So if the Forge backend is down, crashed,
or half-started, every "risky" command (git push, rm, Remove-Item...) runs
with no approval at all.

This wrapper is a `"type": "command"` hook that forwards the event to the
backend and turns every failure into exit code 2, which Claude Code treats
as "block this tool call". The only paths that let a call through are:

  * backend answered 2xx with `{}` or an empty body (not a gated command), or
  * backend answered 2xx with `permissionDecision: "allow"`.

Everything else blocks: connection refused, DNS/socket errors, timeouts,
HTTP errors, unparseable or non-object JSON, malformed hook input from
Claude Code, and any bug in this script itself.

Standard library only, so it runs on a bare Windows Python install.

Config (environment variables):
  FORGE_GATE_URL      default http://127.0.0.1:8765/api/hooks/pre-tool-use
  FORGE_GATE_TIMEOUT  seconds to wait for the backend, default 135. Must be
                      longer than the backend's 120 s human-approval wait and
                      shorter than the hook's `timeout` in settings.json.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8765/api/hooks/pre-tool-use"
DEFAULT_TIMEOUT_S = 135.0

EXIT_OK = 0
EXIT_BLOCK = 2

VALID_DECISIONS = {"allow", "deny", "ask", "defer"}


class GateError(Exception):
    """Any condition under which the gate can't render a trustworthy verdict."""


def block(reason: str) -> int:
    # Exit 2 on PreToolUse blocks the tool call; stderr becomes the reason
    # Claude sees. Keep stdout empty so nothing can be parsed as an "allow".
    sys.stderr.write(f"Forge approval gate blocked this call (fail-closed): {reason}\n")
    sys.stderr.flush()
    return EXIT_BLOCK


def read_event(stdin_text: str) -> dict:
    try:
        event = json.loads(stdin_text)
    except ValueError as exc:
        raise GateError(f"hook input from Claude Code was not JSON: {exc}") from exc
    if not isinstance(event, dict):
        raise GateError("hook input from Claude Code was not a JSON object")
    return event


def call_backend(url: str, event: dict, timeout_s: float) -> bytes:
    body = json.dumps(event).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    # Never pick up a system/corporate proxy for a loopback safety check.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            status = resp.status
            payload = resp.read()
    except urllib.error.HTTPError as exc:
        raise GateError(f"backend returned HTTP {exc.code} at {url}") from exc
    except urllib.error.URLError as exc:
        raise GateError(f"backend unreachable at {url}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise GateError(f"backend did not answer within {timeout_s:g}s at {url}") from exc
    except OSError as exc:
        raise GateError(f"backend connection failed at {url}: {exc}") from exc
    if not 200 <= status < 300:
        raise GateError(f"backend returned HTTP {status} at {url}")
    return payload


def interpret(payload: bytes) -> dict:
    """Validate the backend's answer. Returns the JSON object to emit."""
    text = payload.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise GateError(f"backend answer was not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise GateError("backend answer was not a JSON object")
    if not data:
        return {}

    hso = data.get("hookSpecificOutput")
    if hso is None:
        # Anything other than {} or a well-formed hookSpecificOutput is
        # something we don't understand. Don't guess.
        raise GateError(f"backend answer had no hookSpecificOutput: {text[:200]}")
    if not isinstance(hso, dict):
        raise GateError("backend hookSpecificOutput was not an object")
    decision = hso.get("permissionDecision")
    if decision not in VALID_DECISIONS:
        raise GateError(f"backend returned unknown permissionDecision {decision!r}")
    return data


def run(stdin_text: str, url: str, timeout_s: float) -> tuple[int, str]:
    """Pure-ish core for tests: returns (exit_code, stdout_text)."""
    event = read_event(stdin_text)
    payload = call_backend(url, event, timeout_s)
    out = interpret(payload)
    if not out:
        return EXIT_OK, ""

    decision = out["hookSpecificOutput"]["permissionDecision"]
    if decision == "deny":
        # Belt and braces: emit the deny JSON (Claude Code uses its reason)
        # AND exit 2, so a deny still blocks even if the JSON were ignored.
        return EXIT_BLOCK, json.dumps(out)
    return EXIT_OK, json.dumps(out)


def main() -> int:
    try:
        url = os.environ.get("FORGE_GATE_URL", DEFAULT_URL)
        try:
            timeout_s = float(os.environ.get("FORGE_GATE_TIMEOUT", DEFAULT_TIMEOUT_S))
        except ValueError:
            return block("FORGE_GATE_TIMEOUT is not a number")
        if timeout_s <= 0:
            return block("FORGE_GATE_TIMEOUT must be positive")

        stdin_text = sys.stdin.read()
        code, out = run(stdin_text, url, timeout_s)
        if out:
            sys.stdout.write(out)
            sys.stdout.flush()
        if code == EXIT_BLOCK:
            reason = (
                json.loads(out)["hookSpecificOutput"].get("permissionDecisionReason")
                if out
                else None
            ) or "denied by Forge approval gate"
            sys.stderr.write(reason + "\n")
        return code
    except GateError as exc:
        return block(str(exc))
    except BaseException as exc:  # noqa: BLE001 - any bug must fail closed
        if isinstance(exc, SystemExit) and exc.code in (EXIT_OK, None):
            return block("gate exited unexpectedly")
        return block(f"internal gate error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(main())
