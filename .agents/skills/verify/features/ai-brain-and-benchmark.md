# AI Brain & Creator VOD Benchmark

AI Brain lets users inspect game skill files, run offline accuracy backtests, benchmark clip detection against creator VODs and local multi-format VODs, and review bounded skill proposals behind a Human Approval Gate before applying changes.

## Sub-features

- `ai-brain-vod-benchmark` runs local + creator VOD benchmark (`tIoU@0.2`, `tIoU@0.3`, `#1` Peak hit rate) and displays signal forensics.
- `ai-brain-vod-propose` generates a bounded skill update diff and opens the Human Approval Gate without auto-applying.
- `ai-brain-offline-backtest` runs grouped-CV calibration backtest on labeled clips.
- `ai-brain-skill-timeline` displays versioned skill history.

## How to get to it (user POV)

- Open the sidebar under **Game Studio** and choose **AI Brain**.
- Navigate directly to `/ai-brain`.

## Driving it with gp_verify.py

Preconditions:

- `gp_verify.py doctor --run-id <run-id>` reports `"healthy": true`.

- **Open AI Brain.** Navigate to `/ai-brain`. Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py nav /ai-brain --nav-label "AI Brain" --run-id <run-id>`. The `vod-benchmark-card`, `offline-backtest-card`, and `agentic-revision-panel` cards render.
- **Customize creator handles.** Fill the seeded handles input. Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py fill --testid vod-creator-handles-input --value "caedrel, doublelift, tgltn" --run-id <run-id>`. The input reflects the entered handles.
- **Run VOD Benchmark.** Click the benchmark trigger. Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py click --testid run-vod-benchmark-btn --wait-ms 1500 --run-id <run-id>`. `vod-benchmark-results` renders with `tIoU` and `#1` Peak metrics.
- **Verify live sidecar benchmark endpoint.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py sidecar-post /eval/vod-benchmark --kv game_id=league --run-id <run-id>`. Exit code `0` and JSON contains `overall`, `by_format`, and `forensics`.
- **Propose Skill Update (Human Gate).** Click `propose-vod-skill-update-btn`. Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py click --testid propose-vod-skill-update-btn --wait-ms 1200 --run-id <run-id>`. `vod-skill-proposal-gate` appears with `approve-vod-proposal-btn` and `discard-vod-proposal-btn`.
- **Capture proof.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py snapshot --out ai-brain.json --run-id <run-id>` and `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py screenshot --out ai-brain.png --full-page --run-id <run-id>`.

## Gotchas

- Do not click `approve-vod-proposal-btn` during a non-destructive verification run unless you restore the skill markdown afterward; click `discard-vod-proposal-btn` to leave skill files unchanged.
- In `--mode desktop`, running `Run VOD Benchmark` on a large local `gamepilot.db` queries real SQLite clips and optional Twitch GQL (may take 3–8 seconds).
- Offline/firewalled machines return empty `creator_clips` from Twitch GQL cleanly without failing the local benchmark.
