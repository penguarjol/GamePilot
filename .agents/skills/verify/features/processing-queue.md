# Processing Queue

Processing Queue lets users monitor VOD clip-detection jobs, clear queued/completed/failed job lists with inline confirmation, and reprocess completed or failed source videos with the active game skill.

## Sub-features

- `processing-clear-queued` clears queued jobs via `clear-queued-btn` and `clear-queued-confirm-btn`.
- `processing-clear-completed` clears completed jobs via `clear-completed-btn` and `clear-completed-confirm-btn`.
- `processing-clear-failed` clears failed jobs via `clear-failed-jobs-btn` and `clear-failed-jobs-confirm-btn`.
- `processing-reprocess-job` re-submits a completed or failed job's `source_video` via `reprocess-job-btn-<id>`.

## How to get to it (user POV)

- Open the sidebar under **Game Studio** and choose **Processing**.
- Navigate directly to `/processing`.

## Driving it with gp_verify.py

Preconditions:

- `gp_verify.py doctor --run-id <run-id>` reports `"healthy": true`.

- **Open Processing Queue.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py nav /processing --nav-label "Processing" --run-id <run-id>`. Job sections render cleanly.
- **Check two-click clear confirmation.** When queued, completed, or failed jobs exist, clicking `clear-queued-btn` / `clear-completed-btn` / `clear-failed-jobs-btn` reveals the matching `*-confirm-btn` without triggering a native modal.
- **Capture proof.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py snapshot --out processing.json --run-id <run-id>` and `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py screenshot --out processing.png --full-page --run-id <run-id>`.

## Gotchas

- Clicking `reprocess-job-btn-<id>` in `--mode desktop` starts a real ML detection job on GPU/CPU; only trigger it when testing real pipeline ingestion and cancel or let it finish before teardown.
- `clear-*-btn` buttons only render when their respective bucket has at least one job.
