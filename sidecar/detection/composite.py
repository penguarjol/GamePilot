"""
Composite detection — runs multiple detection signals with shared audio extraction,
GPU acceleration, live per-stage progress reporting, and cancellation.
"""
from __future__ import annotations

import asyncio
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional


def _probe_duration_s(video_path: str) -> float:
    try:
        import cv2
        cap = cv2.VideoCapture(video_path)
        try:
            fps = cap.get(cv2.CAP_PROP_FPS)
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            if fps and fps > 0 and frames and frames > 0:
                return float(frames / fps)
        finally:
            cap.release()
    except Exception:
        pass
    return 0.0


async def run_detection(
    video_path: str,
    game_id: Optional[str] = None,
    signals: list[str] | None = None,
    frame_skip: int = 10,
    progress_cb: Optional[Callable[[str, float, str, Optional[str], int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Run requested detection signals on a video and return fused candidates."""
    signals = signals or ["audio", "scene", "whisper"]
    path = Path(video_path)

    if not path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")

    def _emit(stage: str, progress: float, detail: str, device: Optional[str], cands: int) -> None:
        if progress_cb:
            progress_cb(stage, max(0.0, min(1.0, progress)), detail, device, cands)

    def _check_cancel() -> None:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

    duration_s = await asyncio.to_thread(_probe_duration_s, str(path))
    duration_ms = int(duration_s * 1000)
    candidates: list[dict] = []
    signals_used: list[str] = []
    active_device: Optional[str] = None

    shared_wav: Optional[Path] = None
    needs_wav = ("audio" in signals) or ("whisper" in signals)

    try:
        if needs_wav:
            _check_cancel()
            from .audio import extract_audio_wav
            shared_wav = Path(tempfile.mktemp(suffix=".wav", prefix="gp_audio_"))
            _emit("audio", 0.01, "Extracting audio track...", active_device, 0)
            await asyncio.to_thread(
                extract_audio_wav,
                str(path),
                shared_wav,
                16000,
                duration_s,
                lambda f, d: _emit("audio", 0.01 + f * 0.07, d, active_device, len(candidates)),
                cancel_event,
            )

        if "audio" in signals:
            _check_cancel()
            from .audio import detect_audio_peaks
            audio_result = await asyncio.to_thread(
                detect_audio_peaks,
                str(path),
                -20.0,
                shared_wav,
                duration_s,
                lambda f, d: _emit("audio", 0.08 + f * 0.04, d, active_device, len(candidates)),
                cancel_event,
            )
            candidates.extend(audio_result.get("peaks", []))
            if audio_result.get("duration_ms", 0) > 0:
                duration_ms = audio_result["duration_ms"]
                duration_s = duration_ms / 1000.0
            signals_used.append("audio")
            _emit("audio", 0.12, f"Audio peaks detected ({len(candidates)} candidates)", active_device, len(candidates))

        if "scene" in signals:
            _check_cancel()
            from .scene import detect_scene_changes
            base_cands = len(candidates)

            def _scene_cb(frac: float, detail: str, scene_count: int, dev: str) -> None:
                nonlocal active_device
                active_device = dev
                _emit("scene", 0.12 + frac * 0.30, detail, dev, base_cands + scene_count)

            scene_result = await asyncio.to_thread(
                detect_scene_changes,
                str(path),
                0.28,
                duration_s,
                _scene_cb,
                cancel_event,
            )
            candidates.extend(scene_result.get("scenes", []))
            active_device = scene_result.get("device") or active_device
            signals_used.append("scene")
            _emit("scene", 0.42, f"Scene scan complete ({len(candidates)} candidates)", active_device, len(candidates))

        if "whisper" in signals:
            _check_cancel()
            from .whisper_detect import transcribe_video
            base_cands = len(candidates)

            def _whisper_cb(frac: float, detail: str, reaction_count: int, dev: str) -> None:
                nonlocal active_device
                active_device = dev
                _emit("whisper", 0.42 + frac * 0.56, detail, dev, base_cands + reaction_count)

            whisper_result = await transcribe_video(
                str(path),
                wav_path=shared_wav,
                duration_s=duration_s,
                progress_cb=_whisper_cb,
                cancel_event=cancel_event,
            )
            active_device = whisper_result.get("device") or active_device
            for word in whisper_result.get("words", []):
                if word.get("is_reaction", False):
                    candidates.append({
                        "timestamp_ms": int(word["start"] * 1000),
                        "type": "reaction",
                        "label": word.get("word", ""),
                        "confidence": word.get("probability", 0.5),
                        "signal": "whisper",
                    })
            signals_used.append("whisper")

        if "yolo" in signals:
            _check_cancel()
            from .yolo_detect import detect_game_events
            yolo_result = await asyncio.to_thread(
                detect_game_events, str(path), game_id=game_id, frame_skip=frame_skip
            )
            candidates.extend(yolo_result.get("events", []))
            signals_used.append("yolo")

        if "ocr" in signals:
            _check_cancel()
            from .ocr import filter_false_positives
            candidates = await asyncio.to_thread(filter_false_positives, candidates, str(path))
            signals_used.append("ocr")

        candidates.sort(key=lambda c: c.get("timestamp_ms", 0))
        _emit("done", 1.0, f"Detection complete ({len(candidates)} candidates)", active_device, len(candidates))

        return {
            "video_path": video_path,
            "duration_ms": duration_ms,
            "candidates": candidates,
            "signals_used": signals_used,
            "device": active_device or "CPU",
        }
    finally:
        if shared_wav is not None:
            shared_wav.unlink(missing_ok=True)
