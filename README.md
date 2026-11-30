# GamePilot

**Local AI Auto Clipper + Multi-Game Intelligence for Windows**

GamePilot is a local-first Windows desktop app that turns raw multi-game gameplay recordings into scored, edited highlight clips and provides PC hardware diagnostics, session tracking, and companion tools for your game library. Everything runs locally on your machine with no mandatory cloud accounts or subscriptions.

## Install

1. Open [Latest Release](../../releases/latest)
2. Download `GamePilot_*_x64-setup.exe`
3. Run the installer

Everything required for clipping is bundled: the desktop app, the frozen Python clip processing sidecar, and FFmpeg. Windows SmartScreen may warn on first run because the installer is unsigned; click **More info** then **Run anyway**.

### Optional: Local AI Scoring & Rationale (Ollama)

For calibrated highlight grading, Standalone vs. Compilation/Montage classification, pre-rendered AI Edits, and editable Markdown Skill files, install [Ollama](https://ollama.com) and pull Qwen3:

```bash
ollama pull qwen3:8b
```

Ollama models and Whisper automatically unload from RAM and VRAM as soon as processing finishes so your system stays free while gaming.

### Speech Recognition Model

`faster-whisper` (`large-v3`) downloads automatically on first clip processing run and uses your NVIDIA GPU (CUDA) when available, with automatic CPU fallback.

## Features

- **Recursive Multi-Game Watch Folders & Parallel Processing** — Point a Watch Folder at a parent directory (such as `Medal\Clips\`) to watch all game subfolders recursively, auto-detect each game from its folder name, and process multiple recordings in parallel.
- **GPU-Accelerated Highlight Detection** — Combines audio peak detection, NVDEC scene-change detection, CUDA Whisper speech transcription, and visual gameplay motion scoring.
- **Transparent Local AI Scoring & Continuous Feedback Loop** — Ollama (`qwen3:8b`) grades clips across **Skill**, **Funny**, **Montage**, and **Viral** moods, labels **Standalone** vs. **Montage / Compilation** themes, learns from your Review `Agree` / `I disagree` critiques, and exposes the exact LLM prompt and raw JSON output in the **AI Inspector**.
- **Editable Processing Skill Files (`.md`)** — Customize how the AI grades clips using Markdown skill files stored in `%APPDATA%\com.gamepilot.app\skills\` (built-in profiles: Default Gaming, Funny & Comms Chaos, Skill & Clutch Montage, Strict Viral Standalone).
- **Pre-Rendered AI Edits + Unified Real-Time Clip Editor** — Toggle `Original` vs. `AI Edit` in Review, then open the Editor for live multi-track audio mixing (Main Mix, Game, Mic, Discord up to 300% boost), real-time speed/trim/9:16 crop pan, burn-in ASS captions (`Bold`, `Bar`, `Karaoke`, `Hormozi`), voice mods, transitions, GIPHY GIFs & Stickers, bundled SFX, Freesound CC audio, local audio import, and H.264/HEVC export.
- **Flexible Social Posting** — Connect a free self-hosted [Postiz](https://github.com/gitroomhq/postiz-app) Docker instance or Postiz Cloud in Settings.
- **Multi-Game Companion Modules** — Live Client tracking for **League of Legends**, modpack/JVM/Modrinth optimization with rollback for **Minecraft**, Hiscores & Grand Exchange for **RuneScape (OSRS/RS3)**, currency rates for **Path of Exile**, ammo ballistics & Flea Market search for **Escape from Tarkov**, and **Steam** library discovery.
- **Hardware Diagnostics, Session Tracking & Overlay** — Normalized Task Manager CPU% process monitoring, resource-hog alerts, bloatware cleanup, session telemetry, and an optional in-game overlay.
- **5 UI Themes** — Phantom Dark, Neon Edge, Carbon Pro, Arctic Clean, and Warm Command.

## System Requirements

- Windows 10 or later (64-bit)
- 8 GB RAM minimum (16 GB recommended when running Ollama `qwen3:8b`)
- NVIDIA GPU recommended for NVDEC/NVENC & CUDA Whisper (CPU fallback included)

## Tech Stack

- **Desktop Runtime:** [Tauri 2](https://tauri.app/) (Rust backend + WebView2)
- **Frontend:** React 19 + TypeScript + Tailwind CSS v4 + shadcn/ui
- **Clipper Sidecar:** Python (FastAPI + FFmpeg + OpenCV + librosa + faster-whisper + Ollama)
- **Database:** SQLite (WAL mode)

## Development

### Prerequisites

- [Node.js 22+](https://nodejs.org/) + [pnpm](https://pnpm.io/)
- [Rust](https://rustup.rs/)
- [Python 3.11+](https://www.python.org/)
- [FFmpeg](https://ffmpeg.org/)
- [Tauri Windows prerequisites](https://tauri.app/start/prerequisites/)

### Run & Test

```bash
# Frontend check & build
pnpm lint && pnpm build

# Rust unit & integration tests
cargo test --manifest-path src-tauri/Cargo.toml

# Python sidecar unit tests
python -m unittest discover -s sidecar/tests -v

# Playwright desktop E2E suite (against an installed build)
python tests/e2e/test_app_e2e.py "<path-to-gamepilot-app.exe>" [optional-video.mp4]
```

## License

All rights reserved.
