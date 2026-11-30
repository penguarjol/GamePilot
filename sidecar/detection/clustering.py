"""Cluster raw detection signals into cohesive highlight clips with visual motion,
per-game skill parameters, learned feedback weights, telemetry anchors, and 2-second hook trimming."""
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


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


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


def _skill_keywords(game_skill: Optional[dict]) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    if not game_skill:
        return _KILL_WORDS, _DEATH_WORDS, ()
    kills = tuple(str(k).lower() for k in (game_skill.get("kill_keywords") or _KILL_WORDS) if k)
    fails = tuple(str(k).lower() for k in (game_skill.get("fail_keywords") or _DEATH_WORDS) if k)
    hypes = tuple(str(k).lower() for k in (game_skill.get("hype_keywords") or ()) if k)
    return kills or _KILL_WORDS, fails or _DEATH_WORDS, hypes


def _classify_signal_type(item: dict, game_skill: Optional[dict] = None) -> str:
    """Map raw detections to semantic Editor/Review marker types."""
    sig = str(item.get("signal") or "").lower()
    raw_type = str(item.get("type") or "").lower()
    label = str(item.get("label") or "").lower()
    kill_words, fail_words, _ = _skill_keywords(game_skill)

    if sig == "telemetry":
        if any(tok in raw_type or tok in label for tok in ("death", "died", "fail")):
            return "death"
        if any(tok in raw_type or tok in label for tok in ("multi", "penta", "quadra", "triple", "double", "ace")):
            return "multi_kill"
        return "kill"
    if sig == "motion" or raw_type == "motion_burst":
        return "motion"
    if raw_type in ("kill", "multi_kill", "death"):
        return raw_type
    if sig == "scene" or raw_type == "scene_change":
        return "scene_change"
    if sig == "audio" or raw_type == "audio_peak":
        return "audio_peak"
    if sig == "whisper" or raw_type == "reaction":
        if any(k in label for k in kill_words):
            return "kill"
        if any(k in label for k in fail_words):
            return "death"
        return "reaction"
    return raw_type or sig or "event"


def _fallback_title(cluster: list[dict], transcript: str, peak_ts_ms: int) -> str:
    ts = _fmt_time(peak_ts_ms)
    kinds = {c.get("signal", "") for c in cluster}
    telemetry_labels = [
        str(c.get("label", "")).strip()
        for c in cluster
        if c.get("signal") == "telemetry" and c.get("label")
    ]
    if telemetry_labels:
        return f"{telemetry_labels[0]} at {ts}"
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
    if "motion" in kinds and "audio" not in kinds:
        return f"Action burst at {ts}"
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


def _snap_hook_start(
    start_ms: int,
    end_ms: int,
    first_ts: int,
    peak_ts: int,
    transcript_segments: list[dict],
    min_clip_ms: int,
    max_pre_pad_ms: int,
    target_hook_ms: int = 2000,
) -> int:
    """Tighten clip start_ms past leading dead air so speech or action begins within ~1.5-2.5s."""
    # Earliest speech segment starting inside the clip window before/near the peak
    speech_starts = [
        int(round(float(seg.get("start", 0.0)) * 1000.0))
        for seg in transcript_segments
        if float(seg.get("end", 0.0)) * 1000.0 >= start_ms
        and int(round(float(seg.get("start", 0.0)) * 1000.0)) >= start_ms
        and int(round(float(seg.get("start", 0.0)) * 1000.0)) <= peak_ts + 1500
    ]
    first_speech_ms = min(speech_starts) if speech_starts else None
    action_anchor_ms = min(first_ts, peak_ts)
    hook_anchor_ms = min(first_speech_ms, action_anchor_ms) if first_speech_ms is not None else action_anchor_ms

    lead_in_ms = hook_anchor_ms - start_ms
    # Only trim if there is >2.5s of dead air before the hook anchor
    if lead_in_ms <= (target_hook_ms + 500):
        return start_ms

    desired_start = max(start_ms, hook_anchor_ms - target_hook_ms)
    # Respect Game Skill pre-pad bound and never shrink below min_clip_ms
    min_allowed_from_pad = max(0, first_ts - max_pre_pad_ms)
    max_allowed_for_min_len = max(start_ms, end_ms - min_clip_ms)
    snapped = min(desired_start, max_allowed_for_min_len)
    snapped = max(start_ms, min_allowed_from_pad, snapped)
    return int(snapped)


def _compute_baseline_scores(
    cluster: list[dict],
    transcript: str,
    motion_score: float,
    feedback_context: Optional[dict] = None,
    game_skill: Optional[dict] = None,
) -> dict:
    """Compute calibrated multi-signal scores respecting Game Skill weights and learned feedback."""
    audio_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "audio"]
    scene_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "scene"]
    whisper_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "whisper"]
    motion_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "motion"]
    telemetry_confs = [float(c.get("confidence", 0.0)) for c in cluster if c.get("signal") == "telemetry"]
    has_strong_reaction = any(c.get("strong_reaction") and c.get("signal") == "whisper" for c in cluster)
    has_telemetry = bool(telemetry_confs)

    audio_val = max(audio_confs) if audio_confs else 0.0
    scene_val = max(scene_confs) if scene_confs else 0.0
    whisper_val = max(whisper_confs) if whisper_confs else 0.0
    if motion_confs:
        motion_score = max(motion_score, max(motion_confs))
    if has_strong_reaction:
        whisper_val = min(1.0, max(whisper_val, 0.72))

    kill_words, fail_words, hype_words = _skill_keywords(game_skill)
    txt_lower = transcript.lower()
    has_play_evidence = has_telemetry or any(k in txt_lower for k in kill_words)
    has_frustration = any(k in txt_lower for k in fail_words)
    has_hype = bool(hype_words) and any(k in txt_lower for k in hype_words)
    if has_hype:
        whisper_val = min(1.0, max(whisper_val, 0.70))

    # Extract learned per-signal feedback multipliers (Loop A) + legacy stats fallback
    legacy_audio_scale = 1.0
    sw: dict = {}
    if feedback_context:
        if isinstance(feedback_context.get("stats"), dict):
            legacy_audio_scale = float(feedback_context["stats"].get("audio_weight_scale", 1.0))
        if isinstance(feedback_context.get("signal_weights"), dict):
            sw = feedback_context["signal_weights"]

    audio_scale = _clamp(float(sw.get("audio_scale", legacy_audio_scale)), 0.55, 1.45)
    scene_scale = _clamp(float(sw.get("scene_scale", 1.0)), 0.55, 1.45)
    motion_scale = _clamp(float(sw.get("motion_scale", 1.0)), 0.55, 1.45)
    reaction_scale = _clamp(float(sw.get("reaction_scale", 1.0)), 0.55, 1.45)
    score_bias = _clamp(float(sw.get("score_bias", 0.0)), -12.0, 10.0)
    standalone_bar_shift = _clamp(float(sw.get("standalone_bar_shift", 0.0)), -10.0, 15.0)

    # Game Skill weights (defaults match balanced generic profile: 0.25 / 0.30 / 0.15 / 0.30)
    w_audio = float(game_skill.get("audio_weight", 0.25)) if game_skill else 0.25
    w_motion = float(game_skill.get("motion_weight", 0.30)) if game_skill else 0.30
    w_scene = float(game_skill.get("scene_weight", 0.15)) if game_skill else 0.15
    w_react = float(game_skill.get("reaction_weight", 0.30)) if game_skill else 0.30
    w_sum = max(1e-6, w_audio + w_motion + w_scene + w_react)
    w_audio, w_motion, w_scene, w_react = w_audio / w_sum, w_motion / w_sum, w_scene / w_sum, w_react / w_sum

    distinct_signals = len({c.get("signal") for c in cluster if c.get("signal")})
    convergence_bonus = (distinct_signals - 1) * 0.12 + (0.08 if motion_score >= 0.55 else 0.0)
    if has_telemetry:
        convergence_bonus += 0.16

    # Audio alone is capped so a loud shout without gameplay/narrative payoff never scores 90+
    audio_only = (
        distinct_signals == 1
        and audio_val > 0
        and whisper_val == 0
        and scene_val == 0
        and not has_telemetry
    )

    eff_audio = min(1.0, audio_val * audio_scale)
    eff_scene = min(1.0, scene_val * scene_scale)
    eff_motion = min(1.0, motion_score * motion_scale)
    eff_whisper = min(1.0, whisper_val * reaction_scale)
    telemetry_boost = 0.24 if has_telemetry else 0.0

    # Blend game-skill signal weighting with classic mood axes
    skill_weighted = eff_motion * (0.20 + w_motion * 0.70) + eff_scene * (0.10 + w_scene * 0.40) + eff_audio * (0.06 + w_audio * 0.30) + eff_whisper * (w_react * 0.35)
    funny_weighted = eff_whisper * (0.18 + w_react * 0.65) + eff_audio * (0.12 + w_audio * 0.40) + eff_motion * (0.06 + w_motion * 0.35)
    montage_weighted = eff_motion * (0.20 + w_motion * 0.65) + eff_scene * (0.14 + w_scene * 0.45) + eff_audio * (0.10 + w_audio * 0.35) + eff_whisper * (0.05 + w_react * 0.20)
    viral_weighted = eff_motion * (0.12 + w_motion * 0.55) + eff_whisper * (0.15 + w_react * 0.60) + eff_audio * (0.10 + w_audio * 0.35) + eff_scene * (0.05 + w_scene * 0.25)

    skill_raw = (skill_weighted + (0.24 if has_play_evidence else 0.06) + telemetry_boost + convergence_bonus * 0.6) * 86.0 + score_bias
    funny_raw = (funny_weighted + (0.14 if has_frustration else 0.05) + (0.08 if has_hype else 0.0) + convergence_bonus * 0.7) * 86.0 + score_bias
    montage_raw = (montage_weighted + telemetry_boost * 0.7 + convergence_bonus * 0.6) * 86.0 + score_bias
    viral_raw = (viral_weighted + (0.14 if has_play_evidence else 0.0) + telemetry_boost * 0.8 + convergence_bonus * 0.8) * 88.0 + score_bias

    cap = 58.0 if audio_only else (94.0 if has_telemetry else 88.0)
    skill = int(round(min(cap, max(20.0, skill_raw))))
    funny = int(round(min(cap, max(20.0, funny_raw))))
    montage = int(round(min(cap, max(20.0, montage_raw))))
    viral = int(round(min(cap, max(20.0, viral_raw))))

    if not transcript and whisper_val == 0.0 and not has_telemetry:
        funny = max(18, funny - 14)
        viral = max(18, viral - 12)

    composite = max(skill, funny, montage, viral)
    raw_conf = (
        0.36
        + convergence_bonus
        + eff_motion * 0.18
        + max(eff_audio, eff_whisper, eff_scene, 0.95 if has_telemetry else 0.0) * 0.26
    )
    if has_telemetry:
        raw_conf = max(0.92, raw_conf)
    confidence = round(min(0.98 if has_telemetry else 0.95, max(0.35, raw_conf)), 3)

    standalone_bar = 74.0 + standalone_bar_shift
    low_motion_genre = game_skill is not None and w_motion <= 0.15
    motion_ok = True if (low_motion_genre or has_telemetry) else (motion_score >= 0.4)

    if composite >= standalone_bar and (distinct_signals >= 2 or has_telemetry) and motion_ok:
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
    telemetry_items = [c for c in cluster if c.get("signal") == "telemetry"]
    audio_items = [c for c in cluster if c.get("signal") == "audio"]
    scene_items = [c for c in cluster if c.get("signal") == "scene"]
    motion_items = [c for c in cluster if c.get("signal") == "motion"]
    whisper_items = [c for c in cluster if c.get("signal") == "whisper"]
    parts: list[str] = []
    if telemetry_items:
        labels = sorted({str(t.get("label") or t.get("type") or "Game Event").strip() for t in telemetry_items})
        parts.append(f"telemetry: {', '.join(labels[:4])}")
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
    if motion_items:
        parts.append(f"{len(motion_items)} visual motion burst(s)")
    if whisper_items:
        words = sorted({str(w.get("label", "")).strip(".,!? ") for w in whisper_items if w.get("label")})
        parts.append(f"{len(whisper_items)} reaction word(s) ({', '.join(words[:5])})")
    motion_label = "high" if motion_score >= 0.6 else ("moderate" if motion_score >= 0.35 else "low")
    parts.append(f"visual gameplay motion: {motion_label} ({int(motion_score * 100)}%)")
    return "; ".join(parts)


def telemetry_events_to_candidates(telemetry_events: Optional[list[dict]]) -> list[dict]:
    """Convert normalized game telemetry events into high-confidence 0.95 anchor candidates."""
    out: list[dict] = []
    for ev in telemetry_events or []:
        if not isinstance(ev, dict) or ev.get("timestamp_ms") is None:
            continue
        ev_type = str(ev.get("event_type") or ev.get("type") or "game_event").strip()
        label = str(ev.get("label") or ev_type).strip()
        conf = max(0.95, min(1.0, float(ev.get("confidence", 0.95))))
        out.append({
            "timestamp_ms": int(ev["timestamp_ms"]),
            "signal": "telemetry",
            "type": ev_type,
            "label": label,
            "confidence": round(conf, 3),
            "strong_reaction": True,
            "telemetry_event": dict(ev),
        })
    return out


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
    game_skill: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
) -> list[dict]:
    """Merge nearby raw signal detections into ranked, non-overlapping highlight clips."""
    combined_raw = list(raw_candidates or [])

    # Fuse telemetry events as high-confidence 0.95 anchors (deduping if already injected)
    if telemetry_events:
        existing_tel = {
            (int(c.get("timestamp_ms", -1)), str(c.get("label") or ""))
            for c in combined_raw
            if c.get("signal") == "telemetry"
        }
        for tc in telemetry_events_to_candidates(telemetry_events):
            key = (int(tc["timestamp_ms"]), str(tc["label"]))
            if key not in existing_tel:
                combined_raw.append(tc)
                existing_tel.add(key)

    if not combined_raw:
        return []

    eff_pre_pad_ms = (
        int(round(float(game_skill["clip_pre_pad_s"]) * 1000))
        if game_skill and game_skill.get("clip_pre_pad_s") is not None
        else pre_pad_ms
    )
    eff_post_pad_ms = (
        int(round(float(game_skill["clip_post_pad_s"]) * 1000))
        if game_skill and game_skill.get("clip_post_pad_s") is not None
        else post_pad_ms
    )
    if game_skill and game_skill.get("max_clips_per_30m") is not None:
        per_30m = float(game_skill["max_clips_per_30m"])
        if duration_ms > 0:
            eff_max_clips = max(4, int(round(per_30m * max(0.5, duration_ms / 1_800_000.0))))
        else:
            eff_max_clips = max(4, int(round(per_30m)))
    else:
        eff_max_clips = max_clips

    kill_words, _, _ = _skill_keywords(game_skill)
    segments = transcript_segments or []
    sorted_raw = sorted(combined_raw, key=lambda c: int(c.get("timestamp_ms", 0)))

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
        has_telemetry = "telemetry" in distinct_signals
        has_loud_audio = any(
            c.get("signal") == "audio" and float(c.get("confidence", 0.0)) >= 0.72
            for c in cluster
        )
        has_strong_motion = any(
            c.get("signal") == "motion" and float(c.get("confidence", 0.0)) >= 0.65
            for c in cluster
        )

        if is_long_recording and len(cluster) == 1 and len(distinct_signals) == 1 and not has_telemetry:
            only = cluster[0]
            sig = only.get("signal")
            if sig == "scene":
                continue
            if sig == "whisper" and not has_strong:
                continue
            if sig == "audio" and not has_loud_audio and max_conf < 0.75:
                continue
            if sig == "motion" and not has_strong_motion:
                continue

        peak_item = max(
            cluster,
            key=lambda c: (1 if c.get("signal") == "telemetry" else 0, float(c.get("confidence", 0.0))),
        )
        peak_ts = int(peak_item.get("timestamp_ms", 0))

        first_ts = int(cluster[0].get("timestamp_ms", 0))
        last_ts = int(cluster[-1].get("timestamp_ms", 0))

        start_ms = max(0, first_ts - eff_pre_pad_ms)
        end_ms = last_ts + eff_post_pad_ms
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

        # 2-Second Hook Trimming: snap past leading dead air while honoring min_clip_ms & skill padding
        start_ms = _snap_hook_start(
            start_ms=start_ms,
            end_ms=end_ms,
            first_ts=first_ts,
            peak_ts=peak_ts,
            transcript_segments=segments,
            min_clip_ms=min_clip_ms,
            max_pre_pad_ms=eff_pre_pad_ms,
        )

        transcript, win_segments = _extract_transcript_window(segments, start_ms, end_ms)
        motion_score = compute_clip_motion_score(video_path, start_ms, end_ms)
        scoring = _compute_baseline_scores(
            cluster, transcript, motion_score, feedback_context, game_skill=game_skill
        )
        title = _fallback_title(cluster, transcript, peak_ts)

        signals_list = [
            {
                "signal_type": _classify_signal_type(c, game_skill=game_skill),
                "signal_value": round(float(c.get("confidence", 0.5)), 3),
                "signal_data": str(c.get("label") or c.get("type") or ""),
                "timestamp_ms": int(c.get("timestamp_ms", start_ms)),
            }
            for c in cluster
        ]
        if motion_score >= 0.45 and not any(c.get("signal") == "motion" for c in cluster):
            signals_list.append({
                "signal_type": "kill" if any(k in transcript.lower() for k in kill_words) else "motion",
                "signal_value": motion_score,
                "signal_data": f"Gameplay motion ({int(motion_score * 100)}%)",
                "timestamp_ms": peak_ts,
            })

        clip_telemetry = [
            c.get("telemetry_event") or {
                "timestamp_ms": int(c.get("timestamp_ms", peak_ts)),
                "event_type": str(c.get("type") or "game_event"),
                "label": str(c.get("label") or c.get("type") or "Game Event"),
            }
            for c in cluster
            if c.get("signal") == "telemetry"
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
            "format_recommendation": scoring["format_recommendation"],
            "collection_theme": scoring["collection_theme"],
            "motion_score": motion_score,
            "transcript": transcript or None,
            "transcript_segments": win_segments,
            "telemetry_events": clip_telemetry,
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
            game_skill=game_skill,
            telemetry_events=None,
        )

    merged.sort(key=lambda c: (c["composite_score"], c["confidence"], len(c["signals"])), reverse=True)
    return merged[:eff_max_clips]
