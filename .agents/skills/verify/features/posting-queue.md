# Posting Queue (Distribution Hub)

Posting Queue lets users manage Ready-to-Post approved clip batches, schedule or reschedule individual posts, remove individual entries (with best-effort remote Postiz cancellation), and clear scheduled or failed queues in one action.

## Sub-features

- `posting-batch-remove` removes and restores individual approved clips from the Ready-to-Post batch before scheduling.
- `posting-row-reschedule` edits a scheduled or failed row's timestamp inline (`dist-reschedule-btn-<id>`, `dist-reschedule-input-<id>`, `dist-reschedule-save-<id>`).
- `posting-row-remove` deletes a single distribution log row (`dist-remove-btn-<id>`).
- `posting-clear-queue` clears scheduled or failed entries with two-click inline confirmation.

## How to get to it (user POV)

- Open the sidebar under **Game Studio** and choose **Posting**.
- Navigate directly to `/posting`.

## Driving it with gp_verify.py

Preconditions:

- `gp_verify.py doctor --run-id <run-id>` reports `"healthy": true`.

- **Open Posting Queue.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py nav /posting --nav-label "Posting" --run-id <run-id>`. The Posting Hub renders scheduled/failed sections and the Ready-to-Post batch.
- **Inspect queue controls.** Capture a snapshot to confirm per-row `dist-reschedule-btn-*` / `dist-remove-btn-*` and queue clear actions when entries exist.
- **Capture proof.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py snapshot --out posting.json --run-id <run-id>` and `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py screenshot --out posting.png --full-page --run-id <run-id>`.

## Gotchas

- Per-row `dist-reschedule-btn-<id>` and `dist-remove-btn-<id>` only appear when `distribution_log` contains rows for that status bucket.
- If a Postiz API key is configured in Settings, removing a row with a `postiz_post_id` attempts a remote `DELETE` to Postiz; never remove real user scheduled posts during verification.
