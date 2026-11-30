"""Cluster raw detection signals into cohesive highlight clips with visual motion,
calibrated non-overfitted scoring, semantic moment classification, and transcript windows."""
from __future__ import annotations

import re
from typing import Optional

_DB_RE = re.compile(r"\((-?\d+(?:\.\d+)?)\s*dB\)")

_KILL_WORDS = (
    "double kill", "triple kill", "quadra", "penta", "pentakill", "ace",
    "clutch", "outplayed", "slain", "baron", "dragon", "3-0", "huge", "win",
    "killed him", "got him", "fuck him up", "destroyed",
)
_DEATH_WORDS = (
    "missed", "throw", "banning", "not balanced", "died", "dead",
    "int", "feeding", "retarded", "trash", "dumbass",
)


def _fmt_time(ms: int) -> str:
    secs = max(0, int(ms // 1000))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def _extract_transcript_window(
    segments: list[dict],
    start_ms: int,
    end_ms: int,
) -> tuple[str, list[dict]]:
    """Return (joined_text, overlapping_segments) for [start_ms - 2000, end_ms + 1000]."""
    if not segments:
        return "", []
    win_start_s = max(0.0, (start_ms - 2000) / 1000.0)
    win_end_s = (end_ms + 1000) / 1000.0
    parts: list[str] = []
    matched: list[dict] = []
    for seg in segments:
        s0 = float(seg.get("start", 0.0))
        s1 = float(seg.get("end", 0.0))
        if s1 >= win_start_s and s0 <= win_end_s:
            txt = str(seg.get("text", "")).strip()
            if txt:
                parts.append(txt)
                matched.append({"start": round(s0, 2), "end": round(s1, 2), "text": txt})
    return " ".join(parts).strip(), matched


def compute_clip_motion_score(video_path: Optional[str], start_ms: int, end_ms: int) -> float:
    """Estimate gameplay visual action intensity (0.0..1.0) by sampling frames across the clip window."""
    if not video_path:
        return 0.45
    try:
        import cv2
        import numpy as np

        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return 0.45
        try:
            dur_ms = max(1000, end_ms - start_ms)
            sample_count = 10
            prev_gray = None
            diffs: list[float] = []
            for i in range(sample_count):
                t_ms = start_ms + (dur_ms * i) / max(1, sample_count - 1)
                cap.set(cv2.CAP_PROP_POS_MSEC, t_ms)
                ret, frame = cap.read()
                if not ret or frame is None:
                    continue
                small = cv2.resize(frame, (160, 90))
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
                if prev_gray is not None:
                    diffs.append(float(np.mean(np.abs(gray - prev_gray))))
                prev_gray = gray
            if not diffs:
                return 0.45
            mean_diff = sum(diffs) / len(diffs)
            # Typical idle/grey screen diff ~2-6; active teamfight/combat diff ~14-35+
            return round(min(1.0, max(0.1, (mean_diff - 3.0) / 25.0)), 3)
        finally:
            cap.release()
    except Exception:
        return 0.45


def _classify_signal_type(item: dict) -> str:
    """Map raw detections to semantic Editor/Review marker types (kill, death, reaction, audio_peak, scene_change)."""
    sig = str(item.get("signal") or "").lower()
    raw_type = str(item.get("type") or "").lower()
    label = str(item.get("label") or "").lower()

    if raw_type in ("kill", "multi_kill", "death"):
        return raw_type
    if sig == "scene" or raw_type == "scene_change":
        return "scene_change"
    if sig == "audio" or raw_type == "audio_peak":
        return "audio_peak"
    if sig == "whisper" or raw_type == "reaction":
        if any(k in label for k in _KILL_WORDS):
            return "kill"
        if any(k in label for k in _DEATH_WORDS):
            return "death"
        return "reaction"
    return raw_type or sig or "event"


def _fallback_title(cluster: list[dict], transcript: str, peak_ts_ms: int) -> str:
    ts = _fmt_time(peak_ts_ms)
    kinds = {c.get("signal", "") for c in cluster}
    strong_reactions = [
        c.get("label", "").strip()
        for c in cluster
        if c.get("signal") == "whisper" and c.get("strong_reaction")
    ]
    if strong_reactions:
        phrase = strong_reactions[0].strip(".,!? ")
        if len(phrase) >= 2:
            return f'"{phrase.capitalize()}" moment at {ts}'
    if "audio" in kinds and "whisper" in kinds:
        return f"Hype reaction at {ts}"
    if "audio" in kinds and "scene" in kinds:
        return f"Action spike at {ts}"
    if "audio" in kinds:
        return f"Loud moment at {ts}"
    if "scene" in kinds:
        return f"Key transition at {ts}"
    if transcript:
        words = transcript.split()[:6]
        snippet = " ".join(words).strip(".,!? ")
        if snippet:
            return f'"{snippet}..." ({ts})'
    return f"Highlight at {ts}"


def _compute_baseline_scores(
    cluster: list[dict],
    transcript: str,
    motion_score: float,
    feedback_context: Optional[dict] = None,
) -> dict:
    """Compute calibrated multi-signal scores that avoid overfitting on audio peaks alone."""
    audio_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "audio"]
    scene_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "scene"]
    whisper_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "whisper"]
    has_strong_reaction = any(c.get("strong_reaction") for c in cluster)

    audio_val = max(audio_confs) if audio_confs else 0.0
    scene_val = max(scene_confs) if scene_confs else 0.0
    whisper_val = max(whisper_confs) if whisper_confs else 0.0
    if has_strong_reaction:
        whisper_val = min(1.0, max(whisper_val, 0.72))

    txt_lower = transcript.lower()
    has_play_evidence = any(k in txt_lower for k in _KILL_WORDS)
    has_frustration = any(k in txt_lower for k in _DEATH_WORDS)

    # Apply learned feedback preference bias (if user rejected audio-only / rage clips repeatedly)
    audio_weight_scale = 1.0
    if feedback_context and isinstance(feedback_context.get("stats"), dict):
        stats = feedback_context["stats"]
        audio_weight_scale = float(stats.get("audio_weight_scale", 1.0))

    distinct_signals = len({c.get("signal") for c in cluster if c.get("signal")})
    convergence_bonus = (distinct_signals - 1) * 0.12 + (0.08 if motion_score >= 0.55 else 0.0)

    # Audio alone is capped so a loud shout without gameplay/narrative payoff never scores 90+
    audio_only = (distinct_signals == 1 and audio_val > 0 and whisper_val == 0 and scene_val == 0)

    eff_audio = min(1.0, audio_val * audio_weight_scale)

    skill_raw = (motion_score * 0.42 + scene_val * 0.20 + eff_audio * 0.14 + (0.24 if has_play_evidence else 0.06) + convergence_bonus * 0.6) * 86.0
    funny_raw = (whisper_val * 0.36 + eff_audio * 0.22 + motion_score * 0.18 + (0.14 if has_frustration else 0.05) + convergence_bonus * 0.7) * 86.0
    montage_raw = (motion_score * 0.40 + scene_val * 0.25 + eff_audio * 0.20 + whisper_val * 0.10 + convergence_bonus * 0.6) * 86.0
    viral_raw = (motion_score * 0.28 + whisper_val * 0.30 + eff_audio * 0.18 + scene_val * 0.10 + (0.14 if has_play_evidence else 0.0) + convergence_bonus * 0.8) * 88.0

    cap = 58.0 if audio_only else 88.0
    skill = int(round(min(cap, max(20.0, skill_raw))))
    funny = int(round(min(cap, max(20.0, funny_raw))))
    montage = int(round(min(cap, max(20.0, montage_raw))))
    viral = int(round(min(cap, max(20.0, viral_raw))))

    if not transcript and whisper_val == 0.0:
        funny = max(18, funny - 14)
        viral = max(18, viral - 12)

    composite = max(skill, funny, montage, viral)
    confidence = round(min(0.95, max(0.35, 0.36 + convergence_bonus + motion_score * 0.18 + max(eff_audio, whisper_val, scene_val) * 0.26)), 3)

    if composite >= 74 and distinct_signals >= 2 and motion_score >= 0.4:
        fmt_rec = "standalone"
        theme = "Highlight Plays" if has_play_evidence else "Hype Moments"
    elif has_frustration:
        fmt_rec = "compilation"
        theme = "Frustrating Moments"
    elif motion_score >= 0.45:
        fmt_rec = "montage"
        theme = "Action Montage"
    else:
        fmt_rec = "compilation"
        theme = "Funny Comms"

    return {
        "mood_scores": {
            "skill": skill,
            "funny": funny,
            "montage": montage,
            "viral": viral,
        },
        "composite_score": float(composite),
        "confidence": confidence,
        "format_recommendation": fmt_rec,
        "collection_theme": theme,
        "motion_score": motion_score,
    }


def _describe_signal_summary(cluster: list[dict], motion_score: float) -> str:
    audio_items = [c for c in cluster if c.get("signal") == "audio"]
    scene_items = [c for c in cluster if c.get("signal") == "scene"]
    whisper_items = [c for c in cluster if c.get("signal") == "whisper"]
    parts: list[str] = []
    if audio_items:
        dbs = []
        for a in audio_items:
            m = _DB_RE.search(str(a.get("label", "")))
            if m:
                dbs.append(float(m.group(1)))
        if dbs:
            parts.append(f"{len(audio_items)} audio peak(s), loudest {max(dbs):.1f} dB")
        else:
            parts.append(f"{len(audio_items)} audio peak(s)")
    if scene_items:
        parts.append(f"{len(scene_items)} scene transition(s)")
    if whisper_items:
        words = sorted({str(w.get("label", "")).strip(".,!? ") for w in whisper_items if w.get("label")})
        parts.append(f"{len(whisper_items)} reaction word(s) ({', '.join(words[:5])})")
    motion_label = "high" if motion_score >= 0.6 else ("moderate" if motion_score >= 0.35 else "low")
    parts.append(f"visual gameplay motion: {motion_label} ({int(motion_score * 100)}%)")
    return "; ".join(parts)


def cluster_candidates(
    raw_candidates: list[dict],
    transcript_segments: Optional[list[dict]] = None,
    duration_ms: int = 0,
    video_path: Optional[str] = None,
    feedback_context: Optional[dict] = None,
    gap_ms: int = 12000,
    pre_pad_ms: int = 6000,
    post_pad_ms: int = 5000,
    min_clip_ms: int = 8000,
    max_clip_ms: int = 35000,
    max_clips: int = 16,
) -> list[dict]:
    """Merge nearby raw signal detections into ranked, non-overlapping highlight clips."""
    if not raw_candidates:
        return []

    segments = transcript_segments or []
    sorted_raw = sorted(raw_candidates, key=lambda c: int(c.get("timestamp_ms", 0)))

    clusters: list[list[dict]] = []
    for item in sorted_raw:
        ts = int(item.get("timestamp_ms", 0))
        if clusters and (ts - int(clusters[-1][-1].get("timestamp_ms", 0))) <= gap_ms:
            clusters[-1].append(item)
        else:
            clusters.append([item])

    is_long_recording = duration_ms > 120_000
    merged: list[dict] = []

    for cluster in clusters:
        distinct_signals = {c.get("signal") for c in cluster if c.get("signal")}
        max_conf = max(float(c.get("confidence", 0.0)) for c in cluster)
        has_strong = any(c.get("strong_reaction") for c in cluster)
        has_loud_audio = any(
            c.get("signal") == "audio" and float(c.get("confidence", 0.0)) >= 0.72
            for c in cluster
        )

        if is_long_recording and len(cluster) == 1 and len(distinct_signals) == 1:
            only = cluster[0]
            sig = only.get("signal")
            if sig == "scene":
                continue
            if sig == "whisper" and not has_strong:
                continue
            if sig == "audio" and not has_loud_audio and max_conf < 0.75:
                continue

        peak_item = max(cluster, key=lambda c: float(c.get("confidence", 0.0)))
        peak_ts = int(peak_item.get("timestamp_ms", 0))

        first_ts = int(cluster[0].get("timestamp_ms", 0))
        last_ts = int(cluster[-1].get("timestamp_ms", 0))

        start_ms = max(0, first_ts - pre_pad_ms)
        end_ms = last_ts + post_pad_ms
        if duration_ms > 0:
            end_ms = min(duration_ms, end_ms)

        if (end_ms - start_ms) > max_clip_ms:
            half = max_clip_ms // 2
            start_ms = max(0, peak_ts - half)
            end_ms = start_ms + max_clip_ms
            if duration_ms > 0 and end_ms > duration_ms:
                end_ms = duration_ms
                start_ms = max(0, end_ms - max_clip_ms)

        if (end_ms - start_ms) < min_clip_ms:
            pad_needed = min_clip_ms - (end_ms - start_ms)
            end_ms = end_ms + pad_needed
            if duration_ms > 0 and end_ms > duration_ms:
                end_ms = duration_ms
                start_ms = max(0, end_ms - min_clip_ms)

        transcript, win_segments = _extract_transcript_window(segments, start_ms, end_ms)
        motion_score = compute_clip_motion_score(video_path, start_ms, end_ms)
        scoring = _compute_baseline_scores(cluster, transcript, motion_score, feedback_context)
        title = _fallback_title(cluster, transcript, peak_ts)

        signals_list = [
            {
                "signal_type": _classify_signal_type(c),
                "signal_value": round(float(c.get("confidence", 0.5)), 3),
                "signal_data": str(c.get("label") or c.get("type") or ""),
                "timestamp_ms": int(c.get("timestamp_ms", start_ms)),
            }
            for c in cluster
        ]
        # Add visual motion signal entry when visual gameplay action is strong
        if motion_score >= 0.45:
            signals_list.append({
                "signal_type": "kill" if any(k in transcript.lower() for k in _KILL_WORDS) else "motion",
                "signal_value": motion_score,
                "signal_data": f"Gameplay motion ({int(motion_score * 100)}%)",
                "timestamp_ms": peak_ts,
            })

        merged.append({
            "timestamp_ms": peak_ts,
            "start_time_ms": int(start_ms),
            "end_time_ms": int(end_ms),
            "duration_ms": int(max(1000, end_ms - start_ms)),
            "type": "highlight_cluster",
            "label": title,
            "title": title,
            "confidence": scoring["confidence"],
            "composite_score": scoring["composite_score"],
            "mood_scores": scoring["mood_scores"],
            "format_recommendation": scoring["format_recommendation"],
            "collection_theme": scoring["collection_theme"],
            "motion_score": motion_score,
            "transcript": transcript or None,
            "transcript_segments": win_segments,
            "rationale": None,
            "signal": "+".join(sorted(distinct_signals)) or "composite",
            "signal_summary": _describe_signal_summary(cluster, motion_score),
            "signals": signals_list,
        })

    if not merged and clusters:
        best_cluster = max(clusters, key=lambda cl: (len(cl), max(float(c.get("confidence", 0.0)) for c in cl)))
        return cluster_candidates(
            best_cluster,
            transcript_segments=segments,
            duration_ms=min(duration_ms, 60_000),
            video_path=video_path,
            feedback_context=feedback_context,
            gap_ms=gap_ms,
            pre_pad_ms=pre_pad_ms,
            post_pad_ms=post_pad_ms,
            min_clip_ms=min_clip_ms,
            max_clip_ms=max_clip_ms,
            max_clips=max_clips,
        )

    merged.sort(key=lambda c: (c["composite_score"], c["confidence"], len(c["signals"])), reverse=True)
    return merged[:max_clips]
