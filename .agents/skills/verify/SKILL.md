---
name: verify
description: "Drive and verify the GamePilot desktop app (Tauri 2 + React WebView2) and Python FastAPI ML sidecar end to end using gp_verify.py and the maintained feature map. Reach for this skill whenever you need to prove UI behavior, queue CRUD, AI Brain benchmarks, or sidecar endpoints work for a real user."
---

# Verify GamePilot

GamePilot is a Windows desktop app (Tauri 2 Rust backend + React/Vite WebView2 UI) paired with a local Python FastAPI ML sidecar (`sidecar/api.py`) and SQLite database (`%APPDATA%\com.gamepilot.app\gamepilot.db`).

Read the [feature map](./features/README.md) before driving a feature.

## Isolation warning

- **Desktop mode (`--mode desktop`)** launches the real Windows binary (`src-tauri/target/debug/gamepilot-app.exe`) with an isolated `WEBVIEW2_USER_DATA_FOLDER` and ephemeral CDP port, **but on Windows Tauri resolves `%APPDATA%\com.gamepilot.app\gamepilot.db` via `SHGetKnownFolderPath`**, which ignores the `APPDATA` env var. Never run two desktop verification sessions concurrently, and never run destructive desktop mutations against a live user session without restoring state.
- **Web + Sidecar mode (`--mode web`)** launches a completely isolated static `dist/` server on an ephemeral port plus an isolated FastAPI sidecar (`--port 0 --token <hex>`) that accepts a disposable `db_path`. Use `--mode web` for safe, repeatable UI + sidecar API proofs, and `--mode desktop` when proving Rust/Tauri IPC or WebView2 rendering.

## Launch

Ensure the frontend (`dist/`) and desktop binary exist before launching:

```powershell
pnpm build
# Required only for --mode desktop:
cargo build --manifest-path src-tauri/Cargo.toml --features custom-protocol
```

Launch an isolated verification run (replace `<run-id>` or omit to auto-generate):

```powershell
# Real Tauri desktop app over WebView2 CDP + isolated sidecar:
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py launch --mode desktop --run-id verify-1

# Fully isolated web UI (dist/) + live FastAPI sidecar:
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py launch --mode web --run-id verify-1
```

Ready criteria: `launch` prints `"status": "launched"`, the sidecar `/health` returns `{"status": "ready"}`, and either WebView2 CDP (`/json/version`) or the `dist/` HTTP server returns HTTP 200. State is written to `.verify-state/<run-id>/session.json`.

## Doctor

Run this read-only check before driving any feature or whenever a step behaves unexpectedly:

```powershell
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py doctor --run-id verify-1
```

Doctor exits `0` only when the tracked app PID is alive, the tracked sidecar PID is alive, sidecar `/health` reports `"ready"`, and Playwright can read the live page title and URL.

## Drive

Use `gp_verify.py` subcommands with stable `data-testid` or ARIA `--role`/`--name` handles (never coordinates):

```powershell
# Navigate to a view (prefer --nav-label for sidebar links):
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py nav /ai-brain --nav-label "AI Brain" --run-id verify-1

# Click by data-testid or ARIA role+name:
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py click --testid run-vod-benchmark-btn --run-id verify-1
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py click --role button --name "Run VOD Benchmark" --run-id verify-1

# Fill an input:
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py fill --testid vod-creator-handles-input --value "caedrel, doublelift" --run-id verify-1

# Call the tracked sidecar API directly (authenticated with the run's launch token):
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py sidecar-post /eval/vod-benchmark --kv game_id=league --run-id verify-1
```

For full multi-view regression coverage of the installed desktop app, also see `tests/e2e/test_app_e2e.py`.

## Evidence

Proof artifacts are written to `.verify-evidence/<run-id>/` and **survive cleanup**:

```powershell
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py snapshot --out ai-brain-before.json --run-id verify-1
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py screenshot --out ai-brain-after.png --full-page --run-id verify-1
```

Proof standards:
- Drive the real user path (buttons, inputs, sidebar links), never test-only setters.
- Capture both the action and the resulting visible state (snapshot + screenshot) with the app identity/view heading visible.
- For mutations (CRUD, skill updates, queue clears), verify the stored side effect via a second view or a read-only SQLite / sidecar query.
- In `--mode web`, `src/lib/tauri.ts` uses browser-mode mocks for Tauri `invoke()` calls — state explicitly when a proof ran in `--mode web` vs. `--mode desktop`, and verify real sidecar endpoints via `sidecar-post`.

## Cleanup

Always run cleanup at the end of a run (and after any failed attempt):

```powershell
.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py cleanup --run-id verify-1
```

Cleanup terminates **only** the exact `app_pid` and `sidecar_pid` recorded in `.verify-state/<run-id>/session.json` (never kills by process name), deletes `.verify-state/<run-id>/`, and preserves `.verify-evidence/<run-id>/`.

## Helpers

- [scripts/gp_verify.py](./scripts/gp_verify.py): single-file Python driver CLI (`launch`, `doctor`, `nav`, `click`, `fill`, `snapshot`, `screenshot`, `sidecar-post`, `cleanup`). Requires `.\sidecar\.venv\Scripts\python.exe` (with `playwright` installed).
