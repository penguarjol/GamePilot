# GamePilot verification map

This directory is the maintained source for verifying user-facing behavior in GamePilot. Read this index before driving the app, then follow the matching feature file.

## Baseline preconditions

- Build the frontend (`pnpm build`) and, for desktop mode, the Windows Tauri binary (`cargo build --manifest-path src-tauri/Cargo.toml --features custom-protocol`).
- Launch a dedicated run with `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py launch --mode desktop --run-id <run-id>` (or `--mode web` for isolated UI + live sidecar API checks).
- Run `gp_verify.py doctor --run-id <run-id>` and require `"healthy": true` before driving any feature.
- Never drive an instance that was not started by the current verification run.

## Driving conventions

- Prefer stable `data-testid` handles and ARIA `--role`/`--name` selectors over CSS classes or coordinates.
- Capture both the action and the resulting visible state (`snapshot` + `screenshot`) into `.verify-evidence/<run-id>/`.
- Verify backend/sidecar side effects directly (second view or `sidecar-post`) alongside visible UI state.
- Always run `gp_verify.py cleanup --run-id <run-id>` after every run, including failed runs. Never remove `.verify-evidence/<run-id>/` during cleanup.

## Proof and skip reporting

- Record the feature ID, mode (`desktop` or `web`), and entry point with every artifact.
- If a feature requires data not present in the current DB (e.g., zero failed jobs or zero pending clips), report the unmet precondition honestly — never weaken the journey to make it pass.

## Feature entry contract

Each feature file uses an H1 title, a one-paragraph user-facing summary, and exactly four H2 sections in order:
1. `Sub-features`
2. `How to get to it (user POV)`
3. `Driving it with gp_verify.py`
4. `Gotchas`

## Features

- [AI Brain & Creator VOD Benchmark](./ai-brain-and-benchmark.md) covers 4-agent skill revision, offline backtest, Creator VOD Benchmark & multi-format forensics, and the Human Approval Gate.
- [Clips Library & Beat-Locked Montage](./clips-and-montage.md) covers clip filtering, multi-select bulk actions, inline metadata rename, and the Music-First Montage Builder with Spring FX and Synth Audio toggles.
- [Review Queue](./review-queue.md) covers pending clip triage, AI-Suggested Review Notes, Clear & Reprocess Review Queue, and Editor handoff.
- [Posting Queue (Distribution Hub)](./posting-queue.md) covers Ready-to-Post batch removal, per-row Reschedule and Remove, and Clear Scheduled/Failed queue actions.
- [Processing Queue](./processing-queue.md) covers job inspection, Clear Queued/Completed/Failed queue actions, and Reprocess job controls.
