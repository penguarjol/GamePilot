"""Cluster raw detection signals into cohesive highlight clips with visual motion,
per-game skill parameters, learned feedback weights, telemetry anchors, and 2-second hook trimming."""
from __future__ import annotations

import bisect
import json
import math
import re
from typing import Any, Optional

import numpy as np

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
_REACTION_KEYWORDS = (
    "no way", "let's go", "lets go", "wtf", "holy", "insane", "crazy",
    "bro", "bruh", "oh my god", "omg", "what the", "headshot", "one shot",
    "clip it", "clip that", "unbelievable", "actually", "cooked",
)
_BRACKET_TAG_RE = re.compile(r"[\[\(][^\]\)]*[\]\)]")
_WORD_RE = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)?")
_WHISPER_HALLUCINATION_PHRASES = (
    "thank you for watching",
    "thanks for watching",
    "thanks for listening",
    "thank you very much",
    "thank you so much",
    "thank you",
    "like and subscribe",
    "please subscribe",
    "see you next time",
    "see you in the next",
    "bye bye",
    "goodbye",
    "blank audio",
)
_FILLER_WORDS = frozenset({
    "you", "yeah", "yea", "yep", "nope", "uh", "um", "umm", "er", "erm",
    "ok", "okay", "bye", "subscribe", "music", "applause", "laughter",
    "silence", "thanks", "thank", "oh", "ah", "hmm", "hm", "mhm", "huh",
})


def has_meaningful_speech(transcript: str) -> bool:
    """Return True only when transcript contains real spoken content beyond fillers/Whisper hallucinations."""
    if not transcript or not transcript.strip():
        return False
    cleaned = _BRACKET_TAG_RE.sub(" ", transcript).lower()
    cleaned = cleaned.replace("♪", " ")
    for phrase in _WHISPER_HALLUCINATION_PHRASES:
        cleaned = re.sub(rf"\b{re.escape(phrase)}\b", " ", cleaned)

    words = _WORD_RE.findall(cleaned)
    meaningful = [w for w in words if w not in _FILLER_WORDS]
    if len(meaningful) >= 3:
        return True
    if len(meaningful) >= 2:
        joined = " ".join(meaningful)
        if any(k in joined for k in _KILL_WORDS) or any(k in joined for k in _DEATH_WORDS) or any(k in joined for k in _REACTION_KEYWORDS):
            return True
    return False


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _fmt_time(ms: int) -> str:
    secs = max(0, int(ms // 1000))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def _interval_start(iv: Any) -> float:
    if isinstance(iv, dict):
        if "start_ms" in iv:
            return float(iv["start_ms"])
        if "start_time_ms" in iv:
            return float(iv["start_time_ms"])
        return float(iv.get("start", 0.0))
    return float(iv[0])


def _interval_end(iv: Any) -> float:
    if isinstance(iv, dict):
        if "end_ms" in iv:
            return float(iv["end_ms"])
        if "end_time_ms" in iv:
            return float(iv["end_time_ms"])
        return float(iv.get("end", _interval_start(iv)))
    return float(iv[1])


def find_overlapping_intervals(
    sorted_intervals: list[Any],
    start_ms: float,
    end_ms: float,
) -> list[Any]:
    """O(log M + k) bisect-based lookup for intervals overlapping `[start_ms, end_ms]`.

    Requires `sorted_intervals` to be sorted in ascending order by interval start.
    Supports dicts with `start_ms`/`end_ms`, `start_time_ms`/`end_time_ms`, or
    `start`/`end`, as well as `(start, end, ...)` tuples.
    """
    if not sorted_intervals or end_ms < start_ms:
        return []

    hi = bisect.bisect_right(sorted_intervals, float(end_ms), key=_interval_start)
    if hi == 0:
        return []

    lo = bisect.bisect_left(sorted_intervals, float(start_ms), key=_interval_start)
    left = lo
    misses = 0
    while left > 0:
        prev_end = _interval_end(sorted_intervals[left - 1])
        if prev_end >= start_ms:
            left -= 1
            misses = 0
        else:
            misses += 1
            if misses > 16:
                break
            left -= 1

    out: list[Any] = []
    for idx in range(left, hi):
        iv = sorted_intervals[idx]
        if _interval_end(iv) >= start_ms and _interval_start(iv) <= end_ms:
            out.append(iv)
    return out


def detect_pelt_changepoints(
    signal_matrix: np.ndarray,
    penalty: float = 3.0,
    min_size: int = 3,
) -> list[int]:
    """Pure-NumPy O(N) PELT changepoint detector on a multivariate 1 Hz signal matrix.

    Typical 6-channel columns:
    `[audio_z, vocal_excitement, flow_action, scene_cut, speech_density, telemetry_impulse]`.
    Returns sorted internal changepoint indices `0 < cp < N`.
    """
    arr = np.asarray(signal_matrix, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[:, None]
    if arr.ndim != 2:
        return []

    n, d = arr.shape
    min_seg = max(1, int(min_size))
    if n < 2 * min_seg or d == 0:
        return []

    # Standardize active channels so all modalities contribute on comparable scale
    normed = np.zeros_like(arr, dtype=np.float64)
    for col in range(d):
        c = arr[:, col]
        std = float(np.std(c))
        if std > 1e-6:
            normed[:, col] = (c - float(np.mean(c))) / std
        else:
            normed[:, col] = 0.0

    # O(1) prefix sums for multivariate L2 mean-shift segment cost
    csum = np.zeros((n + 1, d), dtype=np.float64)
    csum2 = np.zeros((n + 1, d), dtype=np.float64)
    csum[1:] = np.cumsum(normed, axis=0)
    csum2[1:] = np.cumsum(normed * normed, axis=0)

    def _seg_cost(s: int, t: int) -> float:
        length = t - s
        if length <= 1:
            return 0.0
        sum_x = csum[t] - csum[s]
        sum_x2 = csum2[t] - csum2[s]
        cost = float(np.sum(sum_x2 - (sum_x * sum_x) / float(length)))
        return max(0.0, cost)

    eff_penalty = float(penalty) * max(1.0, float(d) * 0.5)
    f_cost = np.full(n + 1, np.inf, dtype=np.float64)
    prev_cp = np.full(n + 1, -1, dtype=np.int64)
    f_cost[0] = -eff_penalty

    candidates: list[int] = [0]
    for t in range(min_seg, n + 1):
        best_val = np.inf
        best_s = 0
        costs_at_t: list[tuple[int, float]] = []

        for s in candidates:
            if t - s < min_seg:
                continue
            seg_c = _seg_cost(s, t)
            base_val = f_cost[s] + seg_c
            cand_val = base_val + eff_penalty
            costs_at_t.append((s, base_val))
            if cand_val < best_val:
                best_val = cand_val
                best_s = s

        f_cost[t] = best_val
        prev_cp[t] = best_s

        # Exact PELT pruning for L2 cost (K = 0): keep s only if F[s] + C(s, t) <= F[t]
        next_candidates = [s for s, base_val in costs_at_t if base_val <= best_val + 1e-9]
        # Add newly eligible changepoint `t - min_seg + 1` for future steps t' >= t + 1
        new_cand = t - min_seg + 1
        if new_cand >= min_seg and np.isfinite(f_cost[new_cand]) and new_cand not in next_candidates:
            next_candidates.append(new_cand)
        candidates = next_candidates

    changepoints: list[int] = []
    cur = int(prev_cp[n])
    while cur > 0:
        changepoints.append(cur)
        cur = int(prev_cp[cur])
    changepoints.reverse()
    return changepoints


def snap_window_to_boundaries(
    start_ms: int,
    end_ms: int,
    changepoints_ms: list[int],
    transcript_segments: Optional[list[dict]],
    duration_ms: int,
    max_snap_ms: int = 3000,
) -> tuple[int, int]:
    """Snap clip `[start_ms, end_ms]` to nearby PELT changepoints or Whisper sentence edges."""
    s = max(0, int(start_ms))
    e = max(s + 1000, int(end_ms))
    if duration_ms > 0:
        e = min(int(duration_ms), e)
        s = min(s, max(0, e - 1000))

    start_anchors: list[int] = [int(cp) for cp in (changepoints_ms or [])]
    end_anchors: list[int] = [int(cp) for cp in (changepoints_ms or [])]

    for seg in transcript_segments or []:
        seg_s = int(round(float(seg.get("start", 0.0)) * 1000.0))
        seg_e = int(round(float(seg.get("end", 0.0)) * 1000.0))
        start_anchors.append(seg_s)
        end_anchors.append(seg_e)

    def _nearest(target: int, anchors: list[int]) -> int:
        best = target
        best_dist = max_snap_ms + 1
        for a in anchors:
            dist = abs(a - target)
            if dist < best_dist:
                best_dist = dist
                best = a
        return best

    snapped_s = _nearest(s, start_anchors) if start_anchors else s
    snapped_e = _nearest(e, end_anchors) if end_anchors else e

    if duration_ms > 0:
        snapped_s = max(0, min(int(duration_ms) - 1000, snapped_s))
        snapped_e = max(snapped_s + 1000, min(int(duration_ms), snapped_e))
    else:
        snapped_s = max(0, snapped_s)
        snapped_e = max(snapped_s + 1000, snapped_e)

    return int(snapped_s), int(snapped_e)


def soft_nms_clips(
    clips: list[dict],
    sigma: float = 0.5,
    score_threshold: float = 15.0,
) -> list[dict]:
    """1D Gaussian Soft-NMS over clip temporal windows (`score *= exp(-tIoU^2 / sigma)`)."""
    if not clips:
        return []

    eff_sigma = max(1e-6, float(sigma))
    pool: list[dict] = [dict(c) for c in clips]
    kept: list[dict] = []

    while pool:
        best_idx = max(
            range(len(pool)),
            key=lambda i: (float(pool[i].get("composite_score", 0.0)), float(pool[i].get("confidence", 0.0))),
        )
        best = pool.pop(best_idx)
        best_score = float(best.get("composite_score", 0.0))
        if best_score < score_threshold:
            break
        kept.append(best)

        b_start = int(best.get("start_time_ms", 0))
        b_end = int(best.get("end_time_ms", b_start + int(best.get("duration_ms", 1000))))

        surviving: list[dict] = []
        for cand in pool:
            c_start = int(cand.get("start_time_ms", 0))
            c_end = int(cand.get("end_time_ms", c_start + int(cand.get("duration_ms", 1000))))
            inter = max(0, min(b_end, c_end) - max(b_start, c_start))
            if inter > 0:
                union = max(1, max(b_end, c_end) - min(b_start, c_start))
                tiou = float(inter) / float(union)
                decay = math.exp(-(tiou * tiou) / eff_sigma)
                new_score = round(float(cand.get("composite_score", 0.0)) * decay, 3)
                cand["composite_score"] = new_score
            if float(cand.get("composite_score", 0.0)) >= score_threshold:
                surviving.append(cand)
        pool = surviving

    kept.sort(key=lambda c: (float(c.get("composite_score", 0.0)), float(c.get("confidence", 0.0))), reverse=True)
    return kept


def build_structured_rationale(clip: dict) -> str:
    """Build or update a structured JSON rationale preserving OCR, visual_state,
    and telemetry_events even when Ollama is offline."""
    raw = clip.get("rationale")
    payload: dict[str, Any] = {}
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                payload = parsed
        except Exception:
            payload = {"summary": raw}
    elif isinstance(raw, dict):
        payload = dict(raw)

    telemetry = clip.get("telemetry_events") or []
    medal_events = [
        ev for ev in telemetry
        if isinstance(ev, dict) and str(ev.get("source") or "").lower() == "medal"
    ]

    payload.setdefault("source", "offline_heuristic")
    if clip.get("signal_summary") and "signal_summary" not in payload:
        payload["signal_summary"] = clip["signal_summary"]
    payload["ocr_text"] = str(clip.get("ocr_text") or payload.get("ocr_text") or "")
    payload["ocr_flags"] = clip.get("ocr_flags") if isinstance(clip.get("ocr_flags"), dict) else (payload.get("ocr_flags") or {})
    payload["visual_state"] = clip.get("visual_state") if isinstance(clip.get("visual_state"), dict) else (payload.get("visual_state") or {})
    payload["telemetry_events"] = telemetry if telemetry else (payload.get("telemetry_events") or [])
    if medal_events or "medal_events" not in payload:
        payload["medal_events"] = medal_events
    return json.dumps(payload)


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


def _extract_extended_transcript_context(
    segments: list[dict],
    start_ms: int,
    end_ms: int,
    lookback_ms: int = 20000,
    lookahead_ms: int = 25000,
) -> str:
    """Format timestamped lines covering [start_ms - lookback_ms, end_ms + lookahead_ms]
    with BEFORE / IN CLIP / AFTER markers so the LLM can pick natural cut boundaries."""
    if not segments:
        return ""
    win_start_s = max(0.0, (start_ms - lookback_ms) / 1000.0)
    win_end_s = (end_ms + lookahead_ms) / 1000.0
    clip_start_s = start_ms / 1000.0
    clip_end_s = end_ms / 1000.0
    lines: list[str] = []
    for seg in segments:
        s0 = float(seg.get("start", 0.0))
        s1 = float(seg.get("end", 0.0))
        if s1 < win_start_s or s0 > win_end_s:
            continue
        txt = str(seg.get("text", "")).strip()
        if not txt:
            continue
        if s1 < clip_start_s:
            tag = "BEFORE"
        elif s0 > clip_end_s:
            tag = "AFTER"
        else:
            tag = "IN CLIP"
        spk = str(seg.get("speaker_id") or "").strip()
        prefix = f"{spk}: " if spk else ""
        lines.append(f"[{_fmt_time(int(round(s0 * 1000)))} | {s0:.1f}s] [{tag}] {prefix}{txt}")
    return "\n".join(lines)


def compute_clip_visual_metrics(
    video_path: Optional[str],
    start_ms: int,
    end_ms: int,
) -> tuple[float, float]:
    """Estimate (motion_score, static_ratio) across the clip window.

    Uses a robust median + 75th-percentile blend so a single lobby->loading cut cannot
    fake high gameplay motion, and reports static_ratio (fraction of adjacent frame pairs
    with mean abs diff < 2.5) to flag loading screens / menus.
    """
    if not video_path:
        return 0.45, 0.0
    try:
        import cv2
        import numpy as np

        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return 0.45, 0.0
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
                return 0.45, 0.0
            arr = np.array(diffs, dtype=np.float32)
            median_diff = float(np.median(arr))
            p75_diff = float(np.percentile(arr, 75))
            robust_diff = 0.7 * median_diff + 0.3 * p75_diff
            static_ratio = round(sum(1 for d in diffs if d < 2.5) / len(diffs), 3)
            # Typical idle/loading screen diff ~0-2.5; active teamfight/combat diff ~14-35+
            motion_score = round(min(1.0, max(0.1, (robust_diff - 3.0) / 25.0)), 3)
            return motion_score, static_ratio
        finally:
            cap.release()
    except Exception:
        return 0.45, 0.0


def compute_clip_motion_score(video_path: Optional[str], start_ms: int, end_ms: int) -> float:
    """Estimate gameplay visual action intensity (0.0..1.0) by sampling frames across the clip window."""
    return compute_clip_visual_metrics(video_path, start_ms, end_ms)[0]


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
    static_ratio: float = 0.0,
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

    meaningful_speech = has_meaningful_speech(transcript)
    is_loading_screen = (
        static_ratio >= 0.70
        and motion_score < 0.25
        and not meaningful_speech
        and not has_telemetry
    )

    if is_loading_screen:
        skill = min(32, skill)
        funny = min(32, funny)
        montage = min(32, montage)
        viral = min(32, viral)
    elif not meaningful_speech and not has_telemetry and motion_score < 0.35:
        skill = max(14, skill - 18)
        funny = max(14, funny - 18)
        montage = max(14, montage - 18)
        viral = max(14, viral - 18)
    elif not transcript and whisper_val == 0.0 and not has_telemetry:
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

    if is_loading_screen:
        fmt_rec = "skip"
        theme = "Loading / Menu"
    elif composite >= standalone_bar and (distinct_signals >= 2 or has_telemetry) and motion_ok:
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
        "static_ratio": static_ratio,
    }


def _describe_signal_summary(cluster: list[dict], motion_score: float, static_ratio: float = 0.0) -> str:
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
    if static_ratio >= 0.65:
        parts.append(f"WARNING: {int(round(static_ratio * 100))}% static/loading frames detected")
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
    max_clip_ms: int = 75000,
    max_clips: int = 16,
    game_skill: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
    audio_1hz: Optional[dict] = None,
    target_format: Optional[str] = None,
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

    if not combined_raw and not audio_1hz:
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
        ext_transcript = _extract_extended_transcript_context(segments, start_ms, end_ms)
        motion_score, static_ratio = compute_clip_visual_metrics(video_path, start_ms, end_ms)
        scoring = _compute_baseline_scores(
            cluster,
            transcript,
            motion_score,
            feedback_context,
            game_skill=game_skill,
            static_ratio=static_ratio,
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

        clip_ocr_text = next((str(c.get("ocr_text")) for c in cluster if c.get("ocr_text")), "")
        clip_ocr_flags = next((c.get("ocr_flags") for c in cluster if isinstance(c.get("ocr_flags"), dict)), {})
        clip_visual_state = next((c.get("visual_state") for c in cluster if isinstance(c.get("visual_state"), dict)), {})

        clip_entry = {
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
            "static_ratio": static_ratio,
            "transcript": transcript or None,
            "transcript_segments": win_segments,
            "extended_transcript": ext_transcript or None,
            "telemetry_events": clip_telemetry,
            "ocr_text": clip_ocr_text,
            "ocr_flags": clip_ocr_flags,
            "visual_state": clip_visual_state,
            "signal": "+".join(sorted(distinct_signals)) or "composite",
            "signal_summary": _describe_signal_summary(cluster, motion_score, static_ratio=static_ratio),
            "signals": signals_list,
        }
        clip_entry["rationale"] = build_structured_rationale(clip_entry)
        merged.append(clip_entry)

    if not merged and clusters and not audio_1hz:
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
            audio_1hz=None,
            target_format=target_format,
        )

    if audio_1hz is not None:
        from detection.format_profiles import detect_format_candidates

        dur_s = (
            float(duration_ms) / 1000.0
            if duration_ms > 0
            else float(audio_1hz.get("duration_s") or len(audio_1hz.get("rms_1hz") or []))
        )
        audio_peaks = [c for c in combined_raw if c.get("signal") == "audio"]
        scene_cuts = [c for c in combined_raw if c.get("signal") == "scene"]
        fmt_cands = detect_format_candidates(
            audio_1hz=audio_1hz,
            duration_s=dur_s,
            audio_peaks=audio_peaks,
            scene_cuts=scene_cuts,
            target_format=target_format,
            game_skill=game_skill,
        )
        if fmt_cands:
            merged = soft_nms_clips(merged + fmt_cands, sigma=0.65, score_threshold=10.0)
            return merged[:eff_max_clips]

    merged.sort(key=lambda c: (c["composite_score"], c["confidence"], len(c["signals"])), reverse=True)
    return merged[:eff_max_clips]


def chain_adjacent_clips(
    clips: list[dict],
    transcript_segments: Optional[list[dict]] = None,
    duration_ms: int = 0,
    max_gap_ms: int = 12000,
    max_chained_ms: int = 110000,
) -> list[dict]:
    """Merge consecutive non-skip clips that are adjacent or flagged with chain_with_next.

    Preserves skip clips untouched (filtering is handled by the caller) and returns clips
    sorted by (composite_score, confidence) descending.
    """
    if not clips:
        return []

    non_skip = [dict(c) for c in clips if str(c.get("format_recommendation") or "").lower() != "skip"]
    skipped = [dict(c) for c in clips if str(c.get("format_recommendation") or "").lower() == "skip"]

    if len(non_skip) <= 1:
        combined = non_skip + skipped
        combined.sort(key=lambda c: (float(c.get("composite_score", 0.0)), float(c.get("confidence", 0.0))), reverse=True)
        return combined

    non_skip.sort(key=lambda c: (int(c.get("start_time_ms", 0)), int(c.get("end_time_ms", 0))))
    chained: list[dict] = [non_skip[0]]

    for nxt in non_skip[1:]:
        prev = chained[-1]
        prev_start = int(prev.get("start_time_ms", 0))
        prev_end = int(prev.get("end_time_ms", prev_start + int(prev.get("duration_ms", 10000))))
        nxt_start = int(nxt.get("start_time_ms", 0))
        nxt_end = int(nxt.get("end_time_ms", nxt_start + int(nxt.get("duration_ms", 10000))))

        gap = nxt_start - prev_end
        new_start = min(prev_start, nxt_start)
        new_end = max(prev_end, nxt_end)
        if duration_ms > 0:
            new_end = min(duration_ms, new_end)
        combined_dur = new_end - new_start

        should_chain = (
            combined_dur <= max_chained_ms
            and (
                gap <= max_gap_ms
                or (bool(prev.get("chain_with_next")) and gap <= 20000)
            )
        )
        if not should_chain:
            chained.append(nxt)
            continue

        prev_rank = (float(prev.get("composite_score", 0.0)), float(prev.get("confidence", 0.0)))
        nxt_rank = (float(nxt.get("composite_score", 0.0)), float(nxt.get("confidence", 0.0)))
        primary = dict(prev) if prev_rank >= nxt_rank else dict(nxt)

        prev_moods = prev.get("mood_scores") or {}
        nxt_moods = nxt.get("mood_scores") or {}
        merged_moods = {
            k: int(max(int(prev_moods.get(k, 0)), int(nxt_moods.get(k, 0))))
            for k in ("skill", "funny", "montage", "viral")
        }
        best_composite = max(
            float(prev.get("composite_score", 0.0)),
            float(nxt.get("composite_score", 0.0)),
            float(max(merged_moods.values())),
        )

        # Combine & dedupe signals
        merged_signals: list[dict] = []
        seen_sig: set[tuple[str, int, str]] = set()
        for src_clip in (prev, nxt):
            for s in src_clip.get("signals") or []:
                if not isinstance(s, dict):
                    continue
                key = (
                    str(s.get("signal_type") or ""),
                    int(s.get("timestamp_ms", 0)),
                    str(s.get("signal_data") or ""),
                )
                if key not in seen_sig:
                    seen_sig.add(key)
                    merged_signals.append(s)
        merged_signals.sort(key=lambda s: int(s.get("timestamp_ms", 0)))

        # Combine & dedupe telemetry events
        merged_telemetry: list[dict] = []
        seen_tel: set[tuple[int, str, str]] = set()
        for src_clip in (prev, nxt):
            for ev in src_clip.get("telemetry_events") or []:
                if not isinstance(ev, dict):
                    continue
                key = (
                    int(ev.get("timestamp_ms", 0)),
                    str(ev.get("event_type") or ev.get("type") or ""),
                    str(ev.get("label") or ""),
                )
                if key not in seen_tel:
                    seen_tel.add(key)
                    merged_telemetry.append(ev)

        # Re-extract transcript & segments over the full chained window
        if transcript_segments is not None:
            merged_txt, merged_segs = _extract_transcript_window(transcript_segments, new_start, new_end)
        else:
            seen_segs: set[tuple[float, float, str]] = set()
            merged_segs = []
            for src_clip in (prev, nxt):
                for seg in src_clip.get("transcript_segments") or []:
                    if not isinstance(seg, dict):
                        continue
                    s_key = (
                        round(float(seg.get("start", 0.0)), 2),
                        round(float(seg.get("end", 0.0)), 2),
                        str(seg.get("text", "")).strip(),
                    )
                    if s_key[2] and s_key not in seen_segs:
                        seen_segs.add(s_key)
                        merged_segs.append(dict(seg))
            merged_segs.sort(key=lambda seg: float(seg.get("start", 0.0)))
            if merged_segs:
                merged_txt = " ".join(str(seg.get("text", "")).strip() for seg in merged_segs if seg.get("text")).strip()
            else:
                parts = [str(p).strip() for p in (prev.get("transcript"), nxt.get("transcript")) if p and str(p).strip()]
                merged_txt = " ".join(parts).strip()

        sig_tokens: set[str] = set()
        for src_clip in (prev, nxt):
            for tok in str(src_clip.get("signal") or "").split("+"):
                tok = tok.strip()
                if tok:
                    sig_tokens.add(tok)

        fmt_rec = (
            "standalone"
            if ("standalone" in (prev.get("format_recommendation"), nxt.get("format_recommendation")))
            else primary.get("format_recommendation")
        )

        primary["start_time_ms"] = int(new_start)
        primary["end_time_ms"] = int(new_end)
        primary["duration_ms"] = int(max(1000, new_end - new_start))
        primary["mood_scores"] = merged_moods
        primary["composite_score"] = best_composite
        primary["confidence"] = max(float(prev.get("confidence", 0.0)), float(nxt.get("confidence", 0.0)))
        primary["motion_score"] = max(float(prev.get("motion_score", 0.0)), float(nxt.get("motion_score", 0.0)))
        primary["format_recommendation"] = fmt_rec
        primary["signals"] = merged_signals
        primary["telemetry_events"] = merged_telemetry
        if not primary.get("ocr_text"):
            primary["ocr_text"] = next((str(c.get("ocr_text")) for c in (prev, nxt) if c.get("ocr_text")), "")
        if not primary.get("ocr_flags"):
            primary["ocr_flags"] = next((c.get("ocr_flags") for c in (prev, nxt) if isinstance(c.get("ocr_flags"), dict) and c.get("ocr_flags")), {})
        if not primary.get("visual_state"):
            primary["visual_state"] = next((c.get("visual_state") for c in (prev, nxt) if isinstance(c.get("visual_state"), dict) and c.get("visual_state")), {})
        primary["rationale"] = build_structured_rationale(primary)
        primary["signal"] = "+".join(sorted(sig_tokens)) or primary.get("signal") or "composite"
        primary["transcript"] = merged_txt or None
        primary["transcript_segments"] = merged_segs
        primary["chain_with_next"] = bool(nxt.get("chain_with_next", False))
        primary["chained"] = True

        chained[-1] = primary

    combined = chained + skipped
    combined.sort(key=lambda c: (float(c.get("composite_score", 0.0)), float(c.get("confidence", 0.0))), reverse=True)
    return combined
