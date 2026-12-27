# Review Queue

Review Queue lets users rapidly triage pending clips with game filters, AI-Suggested Review Notes (1-click approve or quick chips), Editor handoff (`Edit & Approve`), and 1-click `Clear & Reprocess` for the pending queue.

## Sub-features

- `review-game-filter` filters pending clips by game pill.
- `review-ai-note` displays an AI-suggested review note with 1-click approval (`approve-ai-note-btn`).
- `review-clear-reprocess` opens `clear-reprocess-dialog` to clear pending clips and reprocess with updated AI detection.
- `review-editor-handoff` sends the active clip to the Clip Editor with `editor-review-bar` return controls.

## How to get to it (user POV)

- Open the sidebar under **Game Studio** and choose **Review**.
- Click the **Pending Review** tile on **Studio Overview** (`/studio`).
- Navigate directly to `/review`.

## Driving it with gp_verify.py

Preconditions:

- `gp_verify.py doctor --run-id <run-id>` reports `"healthy": true`.

- **Open Review Queue.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py nav /review --nav-label "Review" --run-id <run-id>`. `review-game-filter` and `review-calibration-card` render.
- **Inspect Clear & Reprocess dialog.** When pending clips exist, run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py click --testid clear-reprocess-queue-btn --wait-ms 300 --run-id <run-id>`. `clear-reprocess-dialog` opens with `Clear & Reprocess with New AI` and a cancel action.
- **Capture proof.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py snapshot --out review.json --run-id <run-id>` and `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py screenshot --out review.png --full-page --run-id <run-id>`.

## Gotchas

- If there are `0` pending clips, `clear-reprocess-queue-btn` and `review-edit-approve-btn` are not shown; report the empty-queue precondition rather than skipping silently.
- Do not confirm `Clear & Reprocess with New AI` against a live user desktop DB unless explicitly testing queue clearing.
