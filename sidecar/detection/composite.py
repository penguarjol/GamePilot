"""
Composite detection — runs per-game skills, multi-track adaptive audio, GPU scene & visual
motion bursts, telemetry anchors, GPU Whisper, feedback-aware Ollama/Vision scoring, and
VRAM-gated H.264 clip & AI Edit rendering.
"""
from __future__ import annotations

import asyncio
import inspect
import shutil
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


def _filter_supported_kwargs(fn: Callable, kwargs: dict) -> dict:
    """Pass only kwargs accepted by `fn` (or all if `fn` accepts **kwargs)."""
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return kwargs
        return {k: v for k, v in kwargs.items() if k in params}
    except Exception:
        return kwargs


def _attach_speaker_ids_to_clips(clips: list[dict], transcript_segments: list[dict]) -> None:
    """Propagate speaker_id from diarized transcript segments onto each clip's transcript_segments."""
    exact_map: dict[tuple[float, float, str], str] = {}
    timed_sources: list[tuple[float, float, str]] = []
    for src in transcript_segments or []:
        spk = str(src.get("speaker_id") or "").strip()
        if not spk:
            continue
        s0 = round(float(src.get("start", 0.0)), 2)
        s1 = round(float(src.get("end", 0.0)), 2)
        txt = str(src.get("text", "")).strip()
        exact_map[(s0, s1, txt)] = spk
        timed_sources.append((s0, s1, spk))

    for clip in clips:
        segs = clip.get("transcript_segments")
        if not isinstance(segs, list):
            continue
        for seg in segs:
            if not isinstance(seg, dict):
                continue
            existing = str(seg.get("speaker_id") or "").strip()
            if existing:
                continue
            s0 = round(float(seg.get("start", 0.0)), 2)
            s1 = round(float(seg.get("end", 0.0)), 2)
            txt = str(seg.get("text", "")).strip()
            found = exact_map.get((s0, s1, txt))
            if not found and timed_sources:
                best_overlap = 0.0
                for ts0, ts1, spk in timed_sources:
                    ov = min(s1, ts1) - max(s0, ts0)
                    if ov > best_overlap:
                        best_overlap = ov
                        found = spk
            seg["speaker_id"] = found or "speaker_1"


def _ensure_clip_impact_offset(clip: dict) -> None:
    """Guarantee clip['impact_offset_ms'] has a clamped relative offset even when Ollama is offline."""
    start_ms = int(clip.get("start_time_ms", 0))
    end_ms = int(clip.get("end_time_ms", start_ms + int(clip.get("duration_ms", 10000))))
    dur_ms = max(1000, int(clip.get("duration_ms") or (end_ms - start_ms)))
    min_ms = min(500, dur_ms // 2)
    max_ms = max(min_ms, dur_ms - 500)
    existing = clip.get("impact_offset_ms")
    if isinstance(existing, (int, float)) and not isinstance(existing, bool):
        clip["impact_offset_ms"] = int(max(min_ms, min(max_ms, round(float(existing)))))
        return
    peak_ms = int(clip.get("timestamp_ms", start_ms + dur_ms // 2))
    rel_ms = peak_ms - start_ms
    clip["impact_offset_ms"] = int(max(min_ms, min(max_ms, rel_ms)))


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
    checkpoint_dir: Optional[str] = None,
    smart_whisper: bool = True,
    game_skill_md: Optional[str] = None,
    telemetry_events: Optional[list[dict]] = None,
    viral_benchmark: Optional[dict] = None,
    vision_model: Optional[str] = None,
    auto_stickers_sfx: bool = False,
    giphy_api_key: Optional[str] = None,
    brand_preset: Optional[dict] = None,
    speaker_profiles: Optional[list[dict]] = None,
    voiceprint_path: Optional[str] = None,
    caption_color_mode: str = "simple",
    custom_glossary: Optional[str] = None,
    proofread_captions: bool = True,
    enable_ocr: bool = True,
    ranker_state: Optional[dict] = None,
    ai_provider: str = "local",
    gemini_api_key: Optional[str] = None,
    gemini_model: str = "gemini-helium",
    use_decision_model: bool = False,
) -> dict:
    """Run requested detection signals with per-game skills, durable stage checkpointing,
    multi-track audio, visual motion fallback, telemetry fusion, Smart Whisper, batched/vision
    Ollama scoring, and VRAM-gated FFmpeg clip rendering."""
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

    from .checkpoints import clear_checkpoint, load_checkpoint, save_checkpoint
    from .clustering import telemetry_events_to_candidates
    from .game_skills import get_preset_game_skill, parse_game_skill
    from .gpu_gate import acquire_encode_slot, enter_detection_job, exit_detection_job

    parsed_skill = (
        parse_game_skill(game_skill_md)
        if (game_skill_md and game_skill_md.strip())
        else get_preset_game_skill(game_id or "generic")["parsed"]
    )

    ckpt = load_checkpoint(checkpoint_dir, str(path)) or {}
    completed_stages: set[str] = set(ckpt.get("completed_stages") or [])
    resumed_from_checkpoint = bool(completed_stages)

    duration_s = float(ckpt.get("duration_ms") or 0) / 1000.0
    if duration_s <= 0.0:
        duration_s = await asyncio.to_thread(_probe_duration_s, str(path))
    duration_ms = int(duration_s * 1000)

    raw_candidates: list[dict] = []
    transcript_segments: list[dict] = []
    signals_used: list[str] = []
    active_device: Optional[str] = ckpt.get("device")

    audio_done = "audio" in completed_stages
    scene_done = "scene" in completed_stages
    whisper_done = "whisper" in completed_stages
    scored_done = (
        "scored" in completed_stages
        and ckpt.get("skill_name") == (skill_name or "Default Gaming")
        and ckpt.get("ollama_model") == ollama_model
        and isinstance(ckpt.get("scored_clips"), list)
    )

    audio_tmp_dir: Optional[Path] = None
    shared_wav: Optional[Path] = None
    track_wav_paths: list[Path] = []
    has_audio = bool(ckpt.get("has_audio", False))
    audio_all_muted = bool(ckpt.get("audio_all_muted", False))
    audio_peaks_count = len(ckpt.get("audio_peaks") or [])
    needs_wav = (
        (("audio" in signals) and not audio_done)
        or (("whisper" in signals) and not whisper_done)
    )

    def _persist_ckpt() -> None:
        if not checkpoint_dir:
            return
        save_checkpoint(checkpoint_dir, str(path), {
            "duration_ms": duration_ms,
            "completed_stages": sorted(completed_stages),
            "has_audio": has_audio,
            "audio_all_muted": audio_all_muted,
            "device": active_device,
            "audio_peaks": ckpt.get("audio_peaks") or [],
            "scenes": ckpt.get("scenes") or [],
            "motion_bursts": ckpt.get("motion_bursts") or [],
            "transcript_segments": ckpt.get("transcript_segments") or [],
            "whisper_words": ckpt.get("whisper_words") or [],
            "skill_name": skill_name or "Default Gaming",
            "ollama_model": ollama_model,
            "scored_clips": ckpt.get("scored_clips"),
            "used_llm": bool(ckpt.get("used_llm", False)),
        })

    enter_detection_job()
    try:
        if scored_done:
            clips = list(ckpt.get("scored_clips") or [])
            used_llm = bool(ckpt.get("used_llm", False))
            signals_used = list(signals)
            _attach_speaker_ids_to_clips(clips, list(ckpt.get("transcript_segments") or []))
            for c in clips:
                _ensure_clip_impact_offset(c)
            _emit("scoring", 0.81, f"Resumed {len(clips)} scored clips from checkpoint", active_device, len(clips))
        else:
            multitrack_result: Optional[dict] = None
            if needs_wav:
                _check_cancel()
                from .audio import extract_multitrack_audio_wavs
                audio_tmp_dir = Path(tempfile.mkdtemp(prefix="gp_audio_"))
                _emit("audio", 0.01, "Extracting & analyzing audio tracks...", active_device, 0)
                try:
                    multitrack_result = await asyncio.to_thread(
                        extract_multitrack_audio_wavs,
                        str(path),
                        audio_tmp_dir,
                        16000,
                        duration_s,
                        lambda f, d: _emit("audio", 0.01 + f * 0.08, d, active_device, len(raw_candidates)),
                        cancel_event,
                        float(parsed_skill["audio_threshold_db"]),
                        float(parsed_skill["audio_min_gap_s"]),
                        int(parsed_skill["max_raw_peaks_per_10m"]),
                    )
                    whisper_wav_str = multitrack_result.get("whisper_wav")
                    shared_wav = Path(whisper_wav_str) if whisper_wav_str else None
                    track_wav_paths = [
                        Path(p) for p in (multitrack_result.get("track_wavs") or []) if p
                    ]
                    audio_all_muted = bool(multitrack_result.get("all_muted", True))
                    has_audio = (
                        not audio_all_muted
                        and shared_wav is not None
                        and shared_wav.exists()
                        and shared_wav.stat().st_size > 44
                    )
                    if multitrack_result.get("duration_ms", 0) > 0:
                        duration_ms = int(multitrack_result["duration_ms"])
                        duration_s = duration_ms / 1000.0
                except InterruptedError:
                    raise
                except Exception:
                    has_audio = False
                    audio_all_muted = True
                    shared_wav = None
                    _emit("audio", 0.08, "No playable audio track; continuing with visual scan...", active_device, 0)

            if "audio" in signals:
                if audio_done:
                    cached_peaks = ckpt.get("audio_peaks") or []
                    audio_peaks_count = len(cached_peaks)
                    raw_candidates.extend(cached_peaks)
                    if has_audio:
                        signals_used.append("audio")
                    _emit("audio", 0.09, f"Resumed audio peaks from checkpoint ({len(cached_peaks)} peaks)", active_device, len(raw_candidates))
                elif has_audio and multitrack_result is not None:
                    peaks = multitrack_result.get("peaks", [])
                    audio_peaks_count = len(peaks)
                    raw_candidates.extend(peaks)
                    signals_used.append("audio")
                    ckpt["audio_peaks"] = peaks
                    completed_stages.add("audio")
                    _persist_ckpt()
                    _emit("audio", 0.09, f"Audio peaks detected ({len(peaks)} peaks)", active_device, len(raw_candidates))
                else:
                    audio_peaks_count = 0
                    ckpt["audio_peaks"] = []
                    completed_stages.add("audio")
                    _persist_ckpt()

            if "scene" in signals:
                if scene_done:
                    cached_scenes = ckpt.get("scenes") or []
                    raw_candidates.extend(cached_scenes)
                    signals_used.append("scene")
                    _emit("scene", 0.31, f"Resumed scene scan from checkpoint ({len(cached_scenes)} cuts)", active_device, len(raw_candidates))
                else:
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
                    scenes_found = scene_result.get("scenes", [])
                    raw_candidates.extend(scenes_found)
                    active_device = scene_result.get("device") or active_device
                    signals_used.append("scene")
                    ckpt["scenes"] = scenes_found
                    completed_stages.add("scene")
                    _persist_ckpt()
                    _emit("scene", 0.31, f"Scene scan complete ({len(raw_candidates)} raw signals)", active_device, len(raw_candidates))

            # Muted or quiet-audio visual motion burst fallback so muted gameplay still surfaces clips
            if (not has_audio or audio_all_muted or audio_peaks_count < 3) and ("scene" in signals or "audio" in signals):
                if "motion" in completed_stages:
                    cached_bursts = ckpt.get("motion_bursts") or []
                    raw_candidates.extend(cached_bursts)
                    if cached_bursts:
                        signals_used.append("motion")
                else:
                    _check_cancel()
                    from .scene import detect_visual_motion_bursts
                    _emit("scene", 0.31, "Quiet/muted audio detected; scanning visual motion bursts...", active_device, len(raw_candidates))
                    bursts = await asyncio.to_thread(
                        detect_visual_motion_bursts,
                        str(path),
                        duration_s,
                        cancel_event,
                    )
                    if bursts:
                        raw_candidates.extend(bursts)
                        signals_used.append("motion")
                    ckpt["motion_bursts"] = bursts
                    completed_stages.add("motion")
                    _persist_ckpt()

            # Inject anti-cheat-safe game telemetry anchors BEFORE Smart Whisper windowing
            # so Smart Whisper always transcribes around real kills/objectives!
            if telemetry_events:
                tel_cands = telemetry_events_to_candidates(telemetry_events)
                if tel_cands:
                    raw_candidates.extend(tel_cands)
                    signals_used.append("telemetry")

            if "whisper" in signals:
                if whisper_done:
                    transcript_segments = list(ckpt.get("transcript_segments") or [])
                    if transcript_segments:
                        from .diarization import assign_speakers_to_segments
                        transcript_segments = await asyncio.to_thread(
                            assign_speakers_to_segments,
                            transcript_segments,
                            mix_wav_path=shared_wav,
                            track_wavs=track_wav_paths or None,
                            voiceprint_path=voiceprint_path,
                            caption_color_mode=caption_color_mode,
                        )
                        ckpt["transcript_segments"] = transcript_segments
                    cached_words = list(ckpt.get("whisper_words") or [])
                    for word in cached_words:
                        if word.get("is_reaction", False):
                            raw_candidates.append({
                                "timestamp_ms": int(word["start"] * 1000),
                                "type": "reaction",
                                "label": word.get("word", ""),
                                "confidence": word.get("probability", 0.5),
                                "signal": "whisper",
                                "strong_reaction": bool(word.get("strong_reaction", False)),
                            })
                    if has_audio:
                        signals_used.append("whisper")
                    _emit("whisper", 0.67, f"Resumed transcript from checkpoint ({len(transcript_segments)} segments)", active_device, len(raw_candidates))
                elif has_audio:
                    _check_cancel()
                    from .whisper_detect import (
                        build_whisper_initial_prompt,
                        compute_smart_whisper_windows,
                        transcribe_video,
                    )
                    base_cands = len(raw_candidates)

                    def _whisper_cb(frac: float, detail: str, reaction_count: int, dev: str) -> None:
                        nonlocal active_device
                        active_device = dev
                        _emit("whisper", 0.31 + frac * 0.36, detail, dev, base_cands + reaction_count)

                    smart_windows = (
                        compute_smart_whisper_windows(raw_candidates, duration_s)
                        if smart_whisper
                        else None
                    )
                    whisper_prompt = build_whisper_initial_prompt(parsed_skill, custom_glossary)
                    # Single-track recordings share unfiltered game+mic audio in shared_wav;
                    # pass wav_path=None so whisper_detect applies highpass=90,lowpass=7000 vocal filtering.
                    whisper_wav_arg = shared_wav if len(track_wav_paths) > 1 else None
                    whisper_result = await transcribe_video(
                        str(path),
                        wav_path=whisper_wav_arg,
                        duration_s=duration_s,
                        progress_cb=_whisper_cb,
                        cancel_event=cancel_event,
                        ollama_url=ollama_url,
                        active_windows_s=smart_windows,
                        initial_prompt=whisper_prompt,
                    )
                    active_device = whisper_result.get("device") or active_device
                    transcript_segments = whisper_result.get("segments", [])
                    if transcript_segments:
                        from .diarization import assign_speakers_to_segments
                        transcript_segments = await asyncio.to_thread(
                            assign_speakers_to_segments,
                            transcript_segments,
                            mix_wav_path=shared_wav,
                            track_wavs=track_wav_paths or None,
                            voiceprint_path=voiceprint_path,
                            caption_color_mode=caption_color_mode,
                        )
                    whisper_words = whisper_result.get("words", [])
                    for word in whisper_words:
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
                    ckpt["transcript_segments"] = transcript_segments
                    ckpt["whisper_words"] = whisper_words
                    completed_stages.add("whisper")
                    _persist_ckpt()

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

            # Cluster & merge raw detections with Game Skill, learned weights, telemetry, and 2s hook trim
            _check_cancel()
            from .clustering import chain_adjacent_clips, cluster_candidates
            audio_1hz: Optional[dict] = None
            if shared_wav is not None and shared_wav.exists():
                try:
                    from .format_profiles import extract_1hz_audio_features
                    audio_1hz = await asyncio.to_thread(extract_1hz_audio_features, shared_wav)
                except Exception:
                    audio_1hz = None
            _emit("scoring", 0.68, "Clustering highlights & measuring gameplay motion...", active_device, len(raw_candidates))
            clips = await asyncio.to_thread(
                cluster_candidates,
                raw_candidates,
                transcript_segments,
                duration_ms,
                str(path),
                feedback_context,
                game_skill=parsed_skill,
                telemetry_events=telemetry_events,
                audio_1hz=audio_1hz,
            )
            _attach_speaker_ids_to_clips(clips, transcript_segments)

            # Local HUD / killfeed OCR before LLM scoring (non-fatal)
            if clips and enable_ocr:
                _check_cancel()
                try:
                    from .ocr import extract_clip_hud_ocr
                    _emit("scoring", 0.69, "Scanning clip HUD & killfeed banners with local OCR...", active_device, len(clips))
                    clips = await asyncio.to_thread(
                        extract_clip_hud_ocr,
                        str(path),
                        clips,
                        cancel_event,
                    )
                    if any(c.get("ocr_text") for c in clips) and "ocr" not in signals_used:
                        signals_used.append("ocr")
                except InterruptedError:
                    raise
                except Exception:
                    pass

            # Deterministic OpenCV visual state & vocal prosody BEFORE LLM scoring (defensive imports)
            if clips:
                _check_cancel()
                try:
                    from .visual_state import analyze_clip_visual_state
                    from .hook_audit import analyze_clip_hook_and_cadence

                    def _enrich_visual_state() -> None:
                        for c in clips:
                            if cancel_event and cancel_event.is_set():
                                raise InterruptedError("Cancelled by user")
                            s_ms = int(c.get("start_time_ms", 0))
                            e_ms = int(c.get("end_time_ms", s_ms + int(c.get("duration_ms", 10000))))
                            c["visual_state"] = analyze_clip_visual_state(str(path), s_ms, e_ms)
                            c["hook_audit"] = analyze_clip_hook_and_cadence(str(path), s_ms, e_ms)

                    await asyncio.to_thread(_enrich_visual_state)
                except InterruptedError:
                    raise
                except (ImportError, Exception):
                    pass

                if shared_wav is not None and shared_wav.exists():
                    try:
                        from .prosody import extract_clip_prosody

                        def _enrich_prosody() -> None:
                            for c in clips:
                                if cancel_event and cancel_event.is_set():
                                    raise InterruptedError("Cancelled by user")
                                c["prosody"] = extract_clip_prosody(
                                    str(shared_wav),
                                    int(c.get("start_time_ms", 0)),
                                    int(c.get("end_time_ms", int(c.get("start_time_ms", 0)) + int(c.get("duration_ms", 10000)))),
                                    transcript=str(c.get("transcript") or ""),
                                )

                        await asyncio.to_thread(_enrich_prosody)
                    except InterruptedError:
                        raise
                    except (ImportError, Exception):
                        pass

            # Hydrate optional PersonalizedClipRanker for calibrated scores & borderline VLM gating
            active_ranker = None
            if isinstance(ranker_state, dict) and ranker_state:
                try:
                    from .ranker import PersonalizedClipRanker
                    cand_ranker = PersonalizedClipRanker.from_dict(ranker_state)
                    if cand_ranker.is_fitted_:
                        active_ranker = cand_ranker
                except Exception:
                    active_ranker = None

            # Score clips via selected AI provider (Local Ollama qwen3.5:9b/qwen3:8b, Gemini API, or Hybrid)
            used_llm = False
            if clips and ai_provider in ("gemini", "hybrid"):
                _check_cancel()
                from .llm_scorer import score_clips_with_provider
                clips, used_llm = await asyncio.to_thread(
                    score_clips_with_provider,
                    clips,
                    game_id,
                    ollama_url or "http://localhost:11434",
                    ollama_model,
                    feedback_context,
                    lambda f, d: _emit("scoring", 0.70 + f * 0.12, d, active_device, len(clips)),
                    cancel_event,
                    skill_name,
                    skill_prompt,
                    False,
                    game_skill=parsed_skill,
                    viral_benchmark=viral_benchmark,
                    telemetry_events=telemetry_events,
                    video_path=str(path),
                    vision_model=vision_model,
                    transcript_segments=transcript_segments,
                    ranker=active_ranker,
                    borderline_only_vision=True,
                    ai_provider=ai_provider,
                    gemini_api_key=gemini_api_key,
                    gemini_model=gemini_model,
                    use_decision_model=use_decision_model,
                )
            elif clips and ollama_url is not None:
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
                    game_skill=parsed_skill,
                    viral_benchmark=viral_benchmark,
                    telemetry_events=telemetry_events,
                    video_path=str(path),
                    vision_model=vision_model,
                    transcript_segments=transcript_segments,
                    ranker=active_ranker,
                    borderline_only_vision=True,
                )
            elif clips and active_ranker is not None:
                from .llm_scorer import _attach_ranker_prediction
                for c in clips:
                    _attach_ranker_prediction(c, active_ranker, game_id)

            # Chain adjacent / continuing clips and filter out loading-screen skips (with fallback)
            if clips:
                clips = chain_adjacent_clips(
                    clips,
                    transcript_segments=transcript_segments,
                    duration_ms=duration_ms,
                )
                non_skip = [c for c in clips if str(c.get("format_recommendation") or "").lower() != "skip"]
                if non_skip:
                    clips = non_skip
                else:
                    clips = clips[:2]
                _attach_speaker_ids_to_clips(clips, transcript_segments)

            # Proofread kept clip captions via local Qwen3 (timestamp & speaker locked)
            if clips and used_llm and proofread_captions and ollama_url is not None:
                _check_cancel()
                from .llm_scorer import proofread_caption_segments
                game_label = (
                    str(parsed_skill.get("game_name") or "").strip()
                    or str(game_id or "Gaming")
                )
                _emit("scoring", 0.81, "Proofreading clip captions with local Qwen3...", active_device, len(clips))
                for clip in clips:
                    _check_cancel()
                    clip_segs = clip.get("transcript_segments")
                    if not isinstance(clip_segs, list) or not clip_segs:
                        continue
                    cleaned_segs = await asyncio.to_thread(
                        proofread_caption_segments,
                        clip_segs,
                        game_label,
                        ollama_url,
                        ollama_model,
                        parsed_skill,
                        custom_glossary,
                        cancel_event,
                    )
                    clip["transcript_segments"] = cleaned_segs
                    joined_txt = " ".join(
                        str(s.get("text") or "").strip()
                        for s in cleaned_segs
                        if isinstance(s, dict) and str(s.get("text") or "").strip()
                    ).strip()
                    if joined_txt:
                        clip["transcript"] = joined_txt

            for c in clips:
                _ensure_clip_impact_offset(c)

            ckpt["scored_clips"] = clips
            ckpt["used_llm"] = used_llm
            completed_stages.add("scored")
            _persist_ckpt()

        # Render high-quality H.264 originals + pre-rendered AI Edits using global NVENC VRAM gate
        if clips and clip_output_dir:
            _check_cancel()
            from processing.clip import extract_preview_clip_h264, render_clip_with_edits

            out_dir = Path(clip_output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            total_clips = len(clips)
            ai_edit_limit = min(total_clips, 6)
            rendered_originals = 0
            rendered_edits = 0
            brand = brand_preset if isinstance(brand_preset, dict) else {}

            def _guarded_extract_preview(
                src: str, s_ms: int, e_ms: int, dst: str, cev: Optional[threading.Event]
            ) -> str:
                with acquire_encode_slot(cancel_event=cev):
                    return extract_preview_clip_h264(src, s_ms, e_ms, dst, cev)

            def _guarded_render_edit(render_kwargs: dict, cev: Optional[threading.Event]) -> dict:
                safe_kwargs = _filter_supported_kwargs(render_clip_with_edits, render_kwargs)
                with acquire_encode_slot(cancel_event=cev):
                    return render_clip_with_edits(**safe_kwargs)

            for idx, clip in enumerate(clips):
                _check_cancel()
                clip_id = clip.get("id") or str(uuid.uuid4())
                clip["id"] = clip_id
                dst_path = out_dir / f"{clip_id}.mp4"
                try:
                    await asyncio.to_thread(
                        _guarded_extract_preview,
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

                rendered_originals += 1
                _emit(
                    "processing",
                    0.82 + (rendered_originals / max(1, total_clips)) * 0.10,
                    f"Rendered high-quality H.264 clip {rendered_originals} / {total_clips}...",
                    active_device,
                    total_clips,
                )

                clip["edited_clip_path"] = None
                if idx < ai_edit_limit and clip.get("clip_path"):
                    _check_cancel()
                    plan = clip.get("edit_plan") or {}
                    ai_dst = out_dir / f"{clip_id}_ai_edit.mp4"

                    render_kwargs: dict = {
                        "video_path": str(path),
                        "start_ms": int(clip["start_time_ms"]),
                        "end_ms": int(clip["end_time_ms"]),
                        "output_path": str(ai_dst),
                        "vertical_crop": bool(brand.get("vertical_crop", plan.get("vertical_crop", False))),
                        "burn_captions": True,
                        "caption_style": str(brand.get("caption_style") or plan.get("caption_style", "bold")),
                        "caption_segments": clip.get("transcript_segments") or [],
                        "voice_mod": "none",
                        "transition": "cut",
                        "zoom_peak_s": None,
                        "normalize_audio": True,
                        "cancel_event": cancel_event,
                    }

                    if speaker_profiles is not None:
                        render_kwargs["speaker_profiles"] = speaker_profiles

                    if brand:
                        if brand.get("watermark_text"):
                            render_kwargs["watermark_text"] = str(brand["watermark_text"])
                        if brand.get("watermark_pos"):
                            render_kwargs["watermark_pos"] = str(brand["watermark_pos"])
                        if brand.get("vertical_layout"):
                            render_kwargs["vertical_layout"] = str(brand["vertical_layout"])
                        if "normalize_lufs" in brand:
                            render_kwargs["normalize_lufs"] = bool(brand["normalize_lufs"])

                    try:
                        await asyncio.to_thread(_guarded_render_edit, render_kwargs, cancel_event)
                        clip["edited_clip_path"] = str(ai_dst)
                    except InterruptedError:
                        raise
                    except Exception:
                        clip["edited_clip_path"] = None
                    rendered_edits += 1
                    _emit(
                        "processing",
                        0.92 + (rendered_edits / max(1, ai_edit_limit)) * 0.07,
                        f"Pre-rendered AI Edit {rendered_edits} / {ai_edit_limit}...",
                        active_device,
                        total_clips,
                    )

        clear_checkpoint(checkpoint_dir, str(path))
        _emit("done", 1.0, f"Complete ({len(clips)} highlight clips)", active_device, len(clips))

        return {
            "video_path": video_path,
            "duration_ms": duration_ms,
            "candidates": clips,
            "signals_used": signals_used,
            "device": active_device or "CPU",
            "llm_scored": used_llm,
            "resumed_from_checkpoint": resumed_from_checkpoint,
            "game_skill_version": int(parsed_skill.get("version", 1)),
            "game_skill_genre": str(parsed_skill.get("genre", "generic")),
        }
    finally:
        if audio_tmp_dir is not None:
            shutil.rmtree(audio_tmp_dir, ignore_errors=True)
        await asyncio.to_thread(exit_detection_job, ollama_url)
