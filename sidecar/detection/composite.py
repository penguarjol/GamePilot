"""
Composite detection — runs calibrated audio, GPU scene, GPU Whisper, visual motion scoring,
feedback-aware Ollama/Qwen3 scoring, high-quality H.264 clip extraction, and pre-rendered AI edits.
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
    feedback_context: Optional[dict] = None,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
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
    has_audio = False
    needs_wav = ("audio" in signals) or ("whisper" in signals)

    from .gpu_gate import enter_detection_job, exit_detection_job

    enter_detection_job()
    try:
        if needs_wav:
            _check_cancel()
            from .audio import extract_audio_wav
            shared_wav = Path(tempfile.mktemp(suffix=".wav", prefix="gp_audio_"))
            _emit("audio", 0.01, "Extracting audio track...", active_device, 0)
            try:
                await asyncio.to_thread(
                    extract_audio_wav,
                    str(path),
                    shared_wav,
                    16000,
                    duration_s,
                    lambda f, d: _emit("audio", 0.01 + f * 0.05, d, active_device, len(raw_candidates)),
                    cancel_event,
                )
                has_audio = shared_wav.exists() and shared_wav.stat().st_size > 44
            except InterruptedError:
                raise
            except Exception:
                # Audio-less or corrupted-audio recordings fall back gracefully to visual scene detection
                has_audio = False
                if shared_wav is not None:
                    shared_wav.unlink(missing_ok=True)
                    shared_wav = None
                _emit("audio", 0.08, "No playable audio track; continuing with scene scan...", active_device, 0)

        if "audio" in signals and has_audio:
            _check_cancel()
            from .audio import detect_audio_peaks
            audio_result = await asyncio.to_thread(
                detect_audio_peaks,
                str(path),
                -17.0,
                shared_wav,
                duration_s,
                lambda f, d: _emit("audio", 0.06 + f * 0.03, d, active_device, len(raw_candidates)),
                cancel_event,
            )
            raw_candidates.extend(audio_result.get("peaks", []))
            if audio_result.get("duration_ms", 0) > 0:
                duration_ms = audio_result["duration_ms"]
                duration_s = duration_ms / 1000.0
            signals_used.append("audio")
            _emit("audio", 0.09, f"Audio peaks detected ({len(raw_candidates)} peaks)", active_device, len(raw_candidates))

        if "scene" in signals:
            _check_cancel()
            from .scene import detect_scene_changes
            base_cands = len(raw_candidates)

            def _scene_cb(frac: float, detail: str, scene_count: int, dev: str) -> None:
                nonlocal active_device
                active_device = dev
                _emit("scene", 0.09 + frac * 0.22, detail, dev, base_cands + scene_count)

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
            _emit("scene", 0.31, f"Scene scan complete ({len(raw_candidates)} raw signals)", active_device, len(raw_candidates))

        if "whisper" in signals and has_audio:
            _check_cancel()
            from .whisper_detect import transcribe_video
            base_cands = len(raw_candidates)

            def _whisper_cb(frac: float, detail: str, reaction_count: int, dev: str) -> None:
                nonlocal active_device
                active_device = dev
                _emit("whisper", 0.31 + frac * 0.36, detail, dev, base_cands + reaction_count)

            whisper_result = await transcribe_video(
                str(path),
                wav_path=shared_wav,
                duration_s=duration_s,
                progress_cb=_whisper_cb,
                cancel_event=cancel_event,
                ollama_url=ollama_url,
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

        # Cluster & merge raw detections with visual gameplay motion scoring
        _check_cancel()
        from .clustering import cluster_candidates
        _emit("scoring", 0.68, "Clustering highlights & measuring gameplay motion...", active_device, len(raw_candidates))
        clips = await asyncio.to_thread(
            cluster_candidates,
            raw_candidates,
            transcript_segments,
            duration_ms,
            str(path),
            feedback_context,
        )

        # Score clips with local Ollama (Qwen3) using past user feedback & active Skill file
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
                feedback_context,
                lambda f, d: _emit("scoring", 0.70 + f * 0.12, d, active_device, len(clips)),
                cancel_event,
                skill_name,
                skill_prompt,
                False,
            )

        # Render high-quality H.264 originals + pre-rendered AI Edits for top clips
        if clips and clip_output_dir:
            _check_cancel()
            from processing.clip import extract_preview_clip_h264, render_clip_with_edits

            out_dir = Path(clip_output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            total_clips = len(clips)
            ai_edit_limit = min(total_clips, 6)

            for idx, clip in enumerate(clips):
                _check_cancel()
                clip_id = str(uuid.uuid4())
                clip["id"] = clip_id
                dst_path = out_dir / f"{clip_id}.mp4"
                _emit(
                    "processing",
                    0.82 + (idx / max(1, total_clips)) * 0.10,
                    f"Rendering high-quality H.264 clip {idx + 1} / {total_clips}...",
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

                # Pre-render AI-edited version for top highlights so user can A/B compare Original vs AI Edit
                clip["edited_clip_path"] = None
                if idx < ai_edit_limit and clip.get("clip_path"):
                    plan = clip.get("edit_plan") or {
                        "captions_on": bool(clip.get("transcript_segments")),
                        "caption_style": "bold",
                        "transition": "fade",
                        "zoom_peak": True,
                        "vertical_crop": False,
                        "voice_mod": "none",
                    }
                    ai_dst = out_dir / f"{clip_id}_ai_edit.mp4"
                    peak_rel_s = max(0.5, (int(clip["timestamp_ms"]) - int(clip["start_time_ms"])) / 1000.0)
                    _emit(
                        "processing",
                        0.92 + (idx / max(1, ai_edit_limit)) * 0.07,
                        f"Pre-rendering AI Edit {idx + 1} / {ai_edit_limit}...",
                        active_device,
                        total_clips,
                    )
                    try:
                        await asyncio.to_thread(
                            render_clip_with_edits,
                            video_path=str(path),
                            start_ms=int(clip["start_time_ms"]),
                            end_ms=int(clip["end_time_ms"]),
                            output_path=str(ai_dst),
                            vertical_crop=bool(plan.get("vertical_crop", False)),
                            burn_captions=bool(plan.get("captions_on", True)),
                            caption_style=str(plan.get("caption_style", "bold")),
                            caption_segments=clip.get("transcript_segments") or [],
                            voice_mod=str(plan.get("voice_mod", "none")),
                            transition=str(plan.get("transition", "fade")),
                            zoom_peak_s=peak_rel_s if plan.get("zoom_peak", True) else None,
                            normalize_audio=True,
                            cancel_event=cancel_event,
                        )
                        clip["edited_clip_path"] = str(ai_dst)
                    except InterruptedError:
                        raise
                    except Exception:
                        clip["edited_clip_path"] = None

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
        await asyncio.to_thread(exit_detection_job, ollama_url)
