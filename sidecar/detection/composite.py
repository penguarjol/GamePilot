"""
Composite detection — runs calibrated audio, GPU scene, and GPU Whisper signals,
clusters overlapping detections into cohesive clips, scores them with local Ollama/Qwen3,
and extracts playable H.264 preview clips with live progress reporting and cancellation.
"""
from __future__ import annotations

import asyncio
import tempfile
import threading
import uuid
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
    ollama_url: Optional[str] = None,
    ollama_model: str = "qwen3:8b",
    clip_output_dir: Optional[str] = None,
    progress_cb: Optional[Callable[[str, float, str, Optional[str], int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Run requested detection signals on a video and return clustered, scored, playable clips."""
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
    raw_candidates: list[dict] = []
    transcript_segments: list[dict] = []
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
                lambda f, d: _emit("audio", 0.01 + f * 0.06, d, active_device, len(raw_candidates)),
                cancel_event,
            )

        if "audio" in signals:
            _check_cancel()
            from .audio import detect_audio_peaks
            audio_result = await asyncio.to_thread(
                detect_audio_peaks,
                str(path),
                -17.0,
                shared_wav,
                duration_s,
                lambda f, d: _emit("audio", 0.07 + f * 0.03, d, active_device, len(raw_candidates)),
                cancel_event,
            )
            raw_candidates.extend(audio_result.get("peaks", []))
            if audio_result.get("duration_ms", 0) > 0:
                duration_ms = audio_result["duration_ms"]
                duration_s = duration_ms / 1000.0
            signals_used.append("audio")
            _emit("audio", 0.10, f"Audio peaks detected ({len(raw_candidates)} peaks)", active_device, len(raw_candidates))

        if "scene" in signals:
            _check_cancel()
            from .scene import detect_scene_changes
            base_cands = len(raw_candidates)

            def _scene_cb(frac: float, detail: str, scene_count: int, dev: str) -> None:
                nonlocal active_device
                active_device = dev
                _emit("scene", 0.10 + frac * 0.25, detail, dev, base_cands + scene_count)

            scene_result = await asyncio.to_thread(
                detect_scene_changes,
                str(path),
                0.28,
                duration_s,
                _scene_cb,
                cancel_event,
            )
            raw_candidates.extend(scene_result.get("scenes", []))
            active_device = scene_result.get("device") or active_device
            signals_used.append("scene")
            _emit("scene", 0.35, f"Scene scan complete ({len(raw_candidates)} raw signals)", active_device, len(raw_candidates))

        if "whisper" in signals:
            _check_cancel()
            from .whisper_detect import transcribe_video
            base_cands = len(raw_candidates)

            def _whisper_cb(frac: float, detail: str, reaction_count: int, dev: str) -> None:
                nonlocal active_device
                active_device = dev
                _emit("whisper", 0.35 + frac * 0.40, detail, dev, base_cands + reaction_count)

            whisper_result = await transcribe_video(
                str(path),
                wav_path=shared_wav,
                duration_s=duration_s,
                progress_cb=_whisper_cb,
                cancel_event=cancel_event,
            )
            active_device = whisper_result.get("device") or active_device
            transcript_segments = whisper_result.get("segments", [])
            for word in whisper_result.get("words", []):
                if word.get("is_reaction", False):
                    raw_candidates.append({
                        "timestamp_ms": int(word["start"] * 1000),
                        "type": "reaction",
                        "label": word.get("word", ""),
                        "confidence": word.get("probability", 0.5),
                        "signal": "whisper",
                        "strong_reaction": bool(word.get("strong_reaction", False)),
                    })
            signals_used.append("whisper")

        if "yolo" in signals:
            _check_cancel()
            from .yolo_detect import detect_game_events
            yolo_result = await asyncio.to_thread(
                detect_game_events, str(path), game_id=game_id, frame_skip=frame_skip
            )
            raw_candidates.extend(yolo_result.get("events", []))
            signals_used.append("yolo")

        if "ocr" in signals:
            _check_cancel()
            from .ocr import filter_false_positives
            raw_candidates = await asyncio.to_thread(filter_false_positives, raw_candidates, str(path))
            signals_used.append("ocr")

        # Cluster & merge raw detections into cohesive, non-overlapping highlight clips
        _check_cancel()
        from .clustering import cluster_candidates
        _emit("scoring", 0.76, "Clustering highlight moments...", active_device, len(raw_candidates))
        clips = cluster_candidates(
            raw_candidates=raw_candidates,
            transcript_segments=transcript_segments,
            duration_ms=duration_ms,
        )

        # Score clips with local Ollama (Qwen3) when available
        used_llm = False
        if clips and ollama_url is not None:
            _check_cancel()
            from .llm_scorer import score_clips_with_ollama
            clips, used_llm = await asyncio.to_thread(
                score_clips_with_ollama,
                clips,
                game_id,
                ollama_url,
                ollama_model,
                lambda f, d: _emit("scoring", 0.77 + f * 0.11, d, active_device, len(clips)),
                cancel_event,
            )

        # Extract playable H.264 preview clips so HEVC/AV1 recordings render cleanly in WebView2
        if clips and clip_output_dir:
            _check_cancel()
            from processing.clip import extract_preview_clip_h264
            out_dir = Path(clip_output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            total_clips = len(clips)
            for idx, clip in enumerate(clips):
                _check_cancel()
                clip_id = str(uuid.uuid4())
                clip["id"] = clip_id
                dst_path = out_dir / f"{clip_id}.mp4"
                _emit(
                    "processing",
                    0.88 + (idx / max(1, total_clips)) * 0.11,
                    f"Rendering playable H.264 clip {idx + 1} / {total_clips}...",
                    active_device,
                    total_clips,
                )
                try:
                    await asyncio.to_thread(
                        extract_preview_clip_h264,
                        str(path),
                        int(clip["start_time_ms"]),
                        int(clip["end_time_ms"]),
                        str(dst_path),
                        cancel_event,
                    )
                    clip["clip_path"] = str(dst_path)
                except InterruptedError:
                    raise
                except Exception:
                    clip["clip_path"] = None

        _emit("done", 1.0, f"Complete ({len(clips)} highlight clips)", active_device, len(clips))

        return {
            "video_path": video_path,
            "duration_ms": duration_ms,
            "candidates": clips,
            "signals_used": signals_used,
            "device": active_device or "CPU",
            "llm_scored": used_llm,
        }
    finally:
        if shared_wav is not None:
            shared_wav.unlink(missing_ok=True)
