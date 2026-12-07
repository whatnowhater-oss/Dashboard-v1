# Forge Command: Windows 11 Local Backend

A local FastAPI bridge on `127.0.0.1:8765` for the Forge Command dashboard. It wires together:

- Ollama VRAM monitoring (`GET /api/vram`) and instant model eviction (`POST /api/vram/evict`, `keep_alive: 0`)
- Offline voice: Kokoro-82M TTS on `:8880` and Faster-Whisper STT on `:8881`
- A Claude Code `PreToolUse` approval queue with a `99-archive` zero-delete guard
- Isolated `git worktree` spawning for parallel agents
- A JSON shared memory bus persisted to `forge_local_state/shared_memory_bus.json` (archive-only, no deletes)

## Layout

```
backend/
  forge_local_backend.py   FastAPI app (run this)
  requirements.txt         Python deps, versions verified on Python 3.13
config/
  claude_hooks_settings.json  Original kit hook config (see warning below)
start-forge-hub.ps1        One-click Windows launcher
```

This tree replaces the old `forge_win11_local_backend.zip`. The files were copied out of it unchanged apart from the launcher, which now finds `backend\` on its own and installs from `requirements.txt`.

## Run it

### Windows (PowerShell)

```powershell
.\start-forge-hub.ps1
```

It sets `OLLAMA_MAX_LOADED_MODELS=1` and `OLLAMA_KEEP_ALIVE=5m`, installs deps, starts the backend and opens the browser.

### Manually (any OS)

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python forge_local_backend.py
```

Then hit `http://127.0.0.1:8765/` (status JSON) or `http://127.0.0.1:8765/docs` (interactive API docs).

Run it from inside `backend/`. The data folder and UI path are relative to the working directory, so starting it from elsewhere puts `forge_local_state/` wherever you are.

The backend starts fine with nothing else running. Ollama, Kokoro and Whisper are only called when you hit their endpoints; `/api/vram` reports `ollama_online: false` if Ollama is down.

### Configuration

All optional, via environment variables:

| Variable | Default |
|---|---|
| `FORGE_HOST` / `FORGE_PORT` | `127.0.0.1` / `8765` |
| `FORGE_VRAM_GB` | `16.0` |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` |
| `KOKORO_TTS_URL` | `http://127.0.0.1:8880/v1/audio/speech` |
| `WHISPER_STT_URL` | `http://127.0.0.1:8881/v1/audio/transcriptions` |
| `FORGE_DATA_DIR` | `./forge_local_state` |
| `FORGE_UI_HTML` | `./ai_command_hub.html` |

## Missing: the dashboard UI

The backend expects to serve `ai_command_hub.html` at `/`, but that file was never in the kit or this repo. Until it is added, `/` returns a status JSON with a hint instead of the dashboard, and nothing approves or denies queued tool calls except direct calls to `POST /api/hooks/resolve`. Drop the HTML into `backend/` (or point `FORGE_UI_HTML` at it) to get the UI back.

## Claude Code hook: don't use the kit config as-is

`config/claude_hooks_settings.json` is the kit's original `http` hook. It fails open: if the backend is down or the request errors, Claude Code lets the tool call through. Use the fail-closed replacement in `gate/claude_hooks_settings.json` instead (added in [PR #3](https://github.com/whatnowhater-oss/Dashboard-v1/pull/3)); don't merge the `config/` file into `~/.claude/settings.json`.
