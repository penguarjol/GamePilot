# Clips Library & Beat-Locked Montage

Clips Library lets users browse and filter extracted clips, rename titles/themes inline, perform multi-select bulk actions (approve, move to review, delete), and build music-first beat-synced montages with optional Spring Physics Beat FX and Synth Beat Risers & Drops.

## Sub-features

- `clips-bulk-select` selects multiple clips and opens the floating bulk action bar.
- `clips-inline-rename` edits a clip's title or collection theme via `update_clip_metadata`.
- `clips-montage-music-first` expands the Montage Builder, shows beat analysis after song selection, and exposes `Spring Physics Beat FX` and `Synth Beat Risers & Drops` toggles.

## How to get to it (user POV)

- Open the sidebar under **Game Studio** and choose **Clips**.
- Navigate directly to `/clips`.

## Driving it with gp_verify.py

Preconditions:

- `gp_verify.py doctor --run-id <run-id>` reports `"healthy": true`.
- At least one clip exists in the library (for bulk select and inline rename journeys).

- **Open Clips Library.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py nav /clips --nav-label "Clips" --run-id <run-id>`. `clips-pending-count` and `montage-accordion` appear.
- **Open Montage Builder.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py click --testid montage-accordion-toggle --wait-ms 400 --run-id <run-id>`. The Montage Builder expands showing music selection and beat-sync options.
- **Verify Montage FX toggles.** Once a music track is selected, `montage-music-analysis`, `montage-spring-fx-toggle` (`Spring Physics Beat FX`), and `montage-synth-audio-fx-toggle` (`Synth Beat Risers & Drops`) render and toggle cleanly.
- **Capture proof.** Run `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py snapshot --out clips.json --run-id <run-id>` and `.\sidecar\.venv\Scripts\python.exe .agents\skills\verify\scripts\gp_verify.py screenshot --out clips.png --full-page --run-id <run-id>`.

## Gotchas

- `montage-spring-fx-toggle` and `montage-synth-audio-fx-toggle` appear only after a music track is selected in the Music-First Montage Builder.
- Never confirm `Delete Selected` on a live user desktop DB without first verifying the clip is a disposable test fixture.
