"""Cluster raw detection signals into cohesive highlight clips and compute baseline scores."""
from __future__ import annotations

import re
from typing import Optional

_DB_RE = re.compile(r"\((-?\d+(?:\.\d+)?)\s*dB\)")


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
) -> str:
    """Return spoken transcript text overlapping [start_ms - 2000, end_ms + 1000]."""
    if not segments:
        return ""
    win_start_s = max(0.0, (start_ms - 2000) / 1000.0)
    win_end_s = (end_ms + 1000) / 1000.0
    parts: list[str] = []
    for seg in segments:
        s0 = float(seg.get("start", 0.0))
        s1 = float(seg.get("end", 0.0))
        if s1 >= win_start_s and s0 <= win_end_s:
            txt = str(seg.get("text", "")).strip()
            if txt:
                parts.append(txt)
    return " ".join(parts).strip()


def _fallback_title(cluster: list[dict], transcript: str, peak_ts_ms: int) -> str:
    """Generate a clean human-readable title when Ollama is offline."""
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
        return f"Loud play at {ts}"
    if "scene" in kinds:
        return f"Key transition at {ts}"
    if transcript:
        words = transcript.split()[:6]
        snippet = " ".join(words).strip(".,!? ")
        if snippet:
            return f'"{snippet}..." ({ts})'
    return f"Highlight at {ts}"


def _compute_baseline_scores(cluster: list[dict], transcript: str) -> dict:
    """Compute calibrated multi-signal scores and MoodProfile scores (0-100)."""
    audio_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "audio"]
    scene_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "scene"]
    whisper_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "whisper"]
    has_strong_reaction = any(c.get("strong_reaction") for c in cluster)

    audio_val = max(audio_confs) if audio_confs else 0.0
    if len(audio_confs) >= 3:
        audio_val = min(1.0, audio_val + 0.12)

    scene_val = max(scene_confs) if scene_confs else 0.0

    whisper_val = max(whisper_confs) if whisper_confs else 0.0
    if has_strong_reaction:
        whisper_val = min(1.0, max(whisper_val, 0.78))
    if len(whisper_confs) >= 2:
        whisper_val = min(1.0, whisper_val + 0.10)

    distinct_signals = len({c.get("signal") for c in cluster if c.get("signal")})
    density_bonus = min(0.22, max(0, len(cluster) - 1) * 0.04)
    convergence_bonus = (distinct_signals - 1) * 0.16 + density_bonus

    # Mood scores on 0-100 scale aligned with MoodProfile weights
    skill = int(round(min(96.0, max(25.0, (audio_val * 0.35 + scene_val * 0.30 + whisper_val * 0.25 + convergence_bonus) * 90.0))))
    funny = int(round(min(96.0, max(25.0, (audio_val * 0.35 + whisper_val * 0.50 + scene_val * 0.05 + convergence_bonus) * 92.0))))
    montage = int(round(min(96.0, max(25.0, (audio_val * 0.40 + scene_val * 0.35 + whisper_val * 0.15 + convergence_bonus) * 88.0))))
    viral = int(round(min(96.0, max(25.0, (audio_val * 0.38 + whisper_val * 0.42 + scene_val * 0.10 + convergence_bonus) * 94.0))))

    if not transcript and whisper_val == 0.0:
        funny = max(20, funny - 12)
        viral = max(20, viral - 8)

    composite = max(skill, funny, montage, viral)
    confidence = round(min(0.98, max(0.35, 0.42 + convergence_bonus + max(audio_val, whisper_val, scene_val) * 0.35)), 3)

    return {
        "mood_scores": {
            "skill": skill,
            "funny": funny,
            "montage": montage,
            "viral": viral,
        },
        "composite_score": float(composite),
        "confidence": confidence,
        "signal_summary": {
            "audio": round(audio_val, 3),
            "scene": round(scene_val, 3),
            "whisper": round(whisper_val, 3),
            "count": len(cluster),
            "distinct_signals": distinct_signals,
        },
    }


def _describe_signal_summary(cluster: list[dict]) -> str:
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
    return "; ".join(parts) if parts else "highlight signal"


def cluster_candidates(
    raw_candidates: list[dict],
    transcript_segments: Optional[list[dict]] = None,
    duration_ms: int = 0,
    gap_ms: int = 12000,
    pre_pad_ms: int = 6000,
    post_pad_ms: int = 5000,
    min_clip_ms: int = 8000,
    max_clip_ms: int = 35000,
    max_clips: int = 18,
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
            c.get("signal") == "audio" and float(c.get("confidence", 0.0)) >= 0.70
            for c in cluster
        )

        # For full recordings (>2 min), drop weak single-signal noise (e.g., lone "bro" or lone scene cut)
        if is_long_recording and len(cluster) == 1 and len(distinct_signals) == 1:
            only = cluster[0]
            sig = only.get("signal")
            if sig == "scene":
                continue
            if sig == "whisper" and not has_strong:
                continue
            if sig == "audio" and not has_loud_audio and max_conf < 0.72:
                continue

        # Pick peak timestamp inside cluster for clamping very long clusters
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

        transcript = _extract_transcript_window(segments, start_ms, end_ms)
        scoring = _compute_baseline_scores(cluster, transcript)
        title = _fallback_title(cluster, transcript, peak_ts)

        signals_list = [
            {
                "signal_type": str(c.get("signal") or c.get("type") or "event"),
                "signal_value": round(float(c.get("confidence", 0.5)), 3),
                "signal_data": str(c.get("label") or c.get("type") or ""),
                "timestamp_ms": int(c.get("timestamp_ms", start_ms)),
            }
            for c in cluster
        ]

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
            "transcript": transcript or None,
            "rationale": None,
            "signal": "+".join(sorted(distinct_signals)) or "composite",
            "signal_summary": _describe_signal_summary(cluster),
            "signals": signals_list,
        })

    # If filtering dropped everything on a quiet recording, keep the top raw candidates
    if not merged and clusters:
        best_cluster = max(clusters, key=lambda cl: (len(cl), max(float(c.get("confidence", 0.0)) for c in cl)))
        return cluster_candidates(
            best_cluster,
            transcript_segments=segments,
            duration_ms=min(duration_ms, 60_000),
            gap_ms=gap_ms,
            pre_pad_ms=pre_pad_ms,
            post_pad_ms=post_pad_ms,
            min_clip_ms=min_clip_ms,
            max_clip_ms=max_clip_ms,
            max_clips=max_clips,
        )

    merged.sort(key=lambda c: (c["composite_score"], c["confidence"], len(c["signals"])), reverse=True)
    return merged[:max_clips]
