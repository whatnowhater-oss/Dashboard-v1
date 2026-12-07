"""
Proves the Forge approval gate fails closed.

Every test runs gate/forge_gate_hook.py as a real subprocess, exactly as
Claude Code would: hook event JSON on stdin, verdict read from the exit
code and stdout. Exit code 2 = Claude Code blocks the tool call.

Two groups:
  * Broken backends (stdlib fakes, no extra deps): down, 500, 404, garbage
    body, non-object JSON, unknown decision, hang past timeout, bad stdin.
    Every one must exit 2.
  * The real kit backend (needs fastapi + uvicorn + httpx): deny on rm -rf,
    pass-through on benign commands, human approve/deny round trip, and the
    backend's own 120 s approval timeout path.

Run:  python -m pytest gate/tests -q
"""

from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / "gate" / "forge_gate_hook.py"
BLOCK = 2

BASH_EVENT = {
    "session_id": "test",
    "hook_event_name": "PreToolUse",
    "tool_name": "Bash",
    "tool_input": {"command": "git push origin main"},
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_hook(url: str, stdin: str | dict, timeout_s: float = 5.0, extra_env=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_PROXY")}
    env.update({"FORGE_GATE_URL": url, "FORGE_GATE_TIMEOUT": str(timeout_s)})
    if extra_env:
        env.update(extra_env)
    data = stdin if isinstance(stdin, str) else json.dumps(stdin)
    return subprocess.run(
        [sys.executable, "-I", str(HOOK)],
        input=data,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_s + 30,
    )


def assert_blocked(proc):
    assert proc.returncode == BLOCK, (proc.returncode, proc.stdout, proc.stderr)
    assert proc.stderr.strip(), "a block must carry a reason on stderr"
    # Nothing on stdout may read as an allow.
    if proc.stdout.strip():
        out = json.loads(proc.stdout)
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


# ---------------------------------------------------------------- fake backends
class _Fake(http.server.BaseHTTPRequestHandler):
    status = 200
    body = b"{}"
    delay = 0.0

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        time.sleep(self.delay)
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_backend():
    servers = []

    def make(status=200, body=b"{}", delay=0.0):
        handler = type("H", (_Fake,), {"status": status, "body": body, "delay": delay})
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}/api/hooks/pre-tool-use"

    yield make
    for s in servers:
        s.shutdown()
        s.server_close()


# ------------------------------------------------------- fail-closed: broken backend
def test_backend_down_blocks():
    url = f"http://127.0.0.1:{free_port()}/api/hooks/pre-tool-use"  # nothing listening
    proc = run_hook(url, BASH_EVENT)
    assert_blocked(proc)
    assert "unreachable" in proc.stderr


@pytest.mark.parametrize("status", [500, 502, 404, 401])
def test_backend_http_error_blocks(fake_backend, status):
    proc = run_hook(fake_backend(status=status, body=b'{"detail":"boom"}'), BASH_EVENT)
    assert_blocked(proc)
    assert f"HTTP {status}" in proc.stderr


@pytest.mark.parametrize(
    "body",
    [
        b"Internal Server Error",          # plain text
        b"{not json",                      # broken JSON
        b"[]",                             # JSON but not an object
        b'"allow"',                        # bare string
        b'{"ok": true}',                   # object we don't understand
        b'{"hookSpecificOutput": "allow"}',
        b'{"hookSpecificOutput": {"permissionDecision": "yolo"}}',
        b'{"hookSpecificOutput": {"hookEventName": "PreToolUse"}}',
    ],
)
def test_backend_garbage_answer_blocks(fake_backend, body):
    assert_blocked(run_hook(fake_backend(body=body), BASH_EVENT))


def test_backend_hang_blocks(fake_backend):
    url = fake_backend(delay=5.0)
    t0 = time.monotonic()
    proc = run_hook(url, BASH_EVENT, timeout_s=1.0)
    assert_blocked(proc)
    assert time.monotonic() - t0 < 4.5, "gate must give up at its own timeout"


@pytest.mark.parametrize("stdin", ["", "not json", "[1,2]", "null"])
def test_malformed_hook_input_blocks(fake_backend, stdin):
    assert_blocked(run_hook(fake_backend(), stdin))


def test_bad_timeout_config_blocks(fake_backend):
    assert_blocked(run_hook(fake_backend(), BASH_EVENT, extra_env={"FORGE_GATE_TIMEOUT": "abc"}))


def test_backend_deny_blocks_with_reason(fake_backend):
    body = json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "nope",
            }
        }
    ).encode()
    proc = run_hook(fake_backend(body=body), BASH_EVENT)
    assert_blocked(proc)
    assert "nope" in proc.stderr


# Sanity: the only two ways through.
def test_empty_object_passes_through(fake_backend):
    proc = run_hook(fake_backend(body=b"{}"), BASH_EVENT)
    assert proc.returncode == 0 and proc.stdout == "", proc.stderr


def test_empty_body_passes_through(fake_backend):
    proc = run_hook(fake_backend(body=b""), BASH_EVENT)
    assert proc.returncode == 0 and proc.stdout == "", proc.stderr


def test_explicit_allow_passes(fake_backend):
    body = b'{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}'
    proc = run_hook(fake_backend(body=body), BASH_EVENT)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "allow"


# ------------------------------------------------------------- real kit backend
def _backend_source(tmp_path: Path) -> Path:
    """Find forge_local_backend.py: env override, unpacked tree, or the shipped zip."""
    override = os.environ.get("FORGE_BACKEND_PATH")
    if override:
        return Path(override)
    for cand in (REPO / "backend" / "forge_local_backend.py", REPO / "forge_local_backend.py"):
        if cand.exists():
            return cand
    zpath = REPO / "forge_win11_local_backend.zip"
    if zpath.exists():
        with zipfile.ZipFile(zpath) as z:
            z.extract("forge_local_backend.py", tmp_path)
        return tmp_path / "forge_local_backend.py"
    pytest.skip("forge_local_backend.py not found")


@pytest.fixture
def real_backend(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("uvicorn")
    pytest.importorskip("httpx")
    src = _backend_source(tmp_path)
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_PROXY")}
    env.update(
        {
            "FORGE_PORT": str(port),
            "FORGE_DATA_DIR": str(tmp_path / "state"),
            "FORGE_UI_HTML": str(tmp_path / "missing.html"),
        }
    )
    proc = subprocess.Popen(
        [sys.executable, str(src)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(100):
        try:
            opener.open(base + "/", timeout=0.5).read()
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("backend did not start")
    yield base, opener, proc
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def _post(opener, url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    return json.loads(opener.open(req, timeout=5).read())


def _get(opener, url):
    return json.loads(opener.open(url, timeout=5).read())


def test_real_backend_denies_rm_rf(real_backend):
    base, _, _ = real_backend
    ev = dict(BASH_EVENT, tool_input={"command": "rm -rf /"})
    proc = run_hook(base + "/api/hooks/pre-tool-use", ev)
    assert_blocked(proc)
    assert "Zero-Delete" in proc.stderr


def test_real_backend_lets_benign_command_through(real_backend):
    base, _, _ = real_backend
    ev = dict(BASH_EVENT, tool_input={"command": "ls -la"})
    proc = run_hook(base + "/api/hooks/pre-tool-use", ev)
    assert proc.returncode == 0 and proc.stdout == "", proc.stderr


def _resolve_when_pending(base, opener, approve):
    def worker():
        for _ in range(100):
            pending = _get(opener, base + "/api/hooks/pending")
            if pending:
                _post(
                    opener,
                    base + "/api/hooks/resolve",
                    {"approval_id": pending[0]["id"], "approve": approve, "reason": "human said no"},
                )
                return
            time.sleep(0.1)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    return t


def test_real_backend_human_approve_allows(real_backend):
    base, opener, _ = real_backend
    t = _resolve_when_pending(base, opener, approve=True)
    proc = run_hook(base + "/api/hooks/pre-tool-use", BASH_EVENT, timeout_s=20)
    t.join(5)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_real_backend_human_deny_blocks(real_backend):
    base, opener, _ = real_backend
    t = _resolve_when_pending(base, opener, approve=False)
    proc = run_hook(base + "/api/hooks/pre-tool-use", BASH_EVENT, timeout_s=20)
    t.join(5)
    assert_blocked(proc)
    assert "human said no" in proc.stderr


def test_real_backend_killed_mid_approval_blocks(real_backend):
    """Backend dies while a risky call is waiting for a human: must block."""
    base, opener, backend_proc = real_backend

    def killer():
        for _ in range(100):
            if _get(opener, base + "/api/hooks/pending"):
                backend_proc.kill()
                return
            time.sleep(0.1)

    t = threading.Thread(target=killer, daemon=True)
    t.start()
    proc = run_hook(base + "/api/hooks/pre-tool-use", BASH_EVENT, timeout_s=20)
    t.join(5)
    assert_blocked(proc)


def test_real_backend_then_stopped_blocks(real_backend):
    """Same port, backend stopped: the exact 'forgot to start the hub' case."""
    base, _, backend_proc = real_backend
    backend_proc.terminate()
    backend_proc.wait(timeout=5)
    assert_blocked(run_hook(base + "/api/hooks/pre-tool-use", BASH_EVENT))


# --------------------------------------------------------------- shipped config
def test_settings_use_fail_closed_command_hook():
    cfg = json.loads((REPO / "gate" / "claude_hooks_settings.json").read_text())
    groups = cfg["hooks"]["PreToolUse"]
    hooks = [h for g in groups for h in g["hooks"]]
    assert hooks, "no PreToolUse hooks configured"
    for h in hooks:
        assert h["type"] == "command", "http hooks fail open when the backend is down"
        assert h.get("onFailure") == "block"
        assert any("forge_gate_hook.py" in a for a in h.get("args", [])) or "forge_gate_hook.py" in h["command"]
        # Hook timeout must outlast the gate's backend wait (135 s default),
        # which must outlast the backend's 120 s human-approval wait.
        assert h.get("timeout", 600) > 135
