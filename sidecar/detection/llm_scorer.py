"""Local Ollama (Qwen3) highlight scoring, titling, and rationale generation."""
from __future__ import annotations

import json
import threading
import urllib.request
from typing import Callable, Optional

_GAME_DISPLAY_NAMES: dict[str, str] = {
    "league": "League of Legends",
    "valorant": "Valorant",
    "cs2": "Counter-Strike 2",
    "fortnite": "Fortnite",
    "apex": "Apex Legends",
    "overwatch": "Overwatch 2",
    "minecraft": "Minecraft",
    "tarkov": "Escape from Tarkov",
    "poe": "Path of Exile",
    "runescape": "RuneScape",
    "cod": "Call of Duty",
}


def _check_ollama_model(ollama_url: str, preferred_model: str) -> Optional[str]:
    """Return an installed Ollama model name if reachable, or None."""
    base = ollama_url.rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        if not models:
            return None
        if preferred_model in models:
            return preferred_model
        for m in models:
            if m.startswith(preferred_model.split(":")[0]):
                return m
        return models[0]
    except Exception:
        return None


def _clamp_score(val: object, fallback: int) -> int:
    try:
        num = float(val)  # type: ignore[arg-type]
        if num <= 1.0 and num > 0.0:
            num *= 100.0
        return int(round(max(0.0, min(100.0, num))))
    except (TypeError, ValueError):
        return fallback


def _score_single_clip_ollama(
    ollama_url: str,
    model_name: str,
    clip: dict,
    game_label: str,
) -> Optional[dict]:
    base = ollama_url.rstrip("/")
    dur_s = round(clip.get("duration_ms", 10000) / 1000.0, 1)
    start_s = int(clip.get("start_time_ms", 0) // 1000)
    ts_str = f"{start_s // 60:02d}:{start_s % 60:02d}"
    transcript = (clip.get("transcript") or "").strip()
    signal_summary = clip.get("signal_summary") or clip.get("signal") or "audio/video highlight"

    prompt = (
        f"You are a gaming highlight editor evaluating a candidate clip from {game_label}.\n"
        f"Timestamp: {ts_str} ({dur_s}s duration)\n"
        f"Detected signals: {signal_summary}\n"
        f"Spoken voice transcript: {transcript if transcript else '(no clear speech detected)'}\n\n"
        "Respond ONLY with valid JSON matching this exact schema:\n"
        "{\n"
        '  "title": "Punchy 3-7 word clip title grounded in what happened",\n'
        '  "skill": 0-100 integer,\n'
        '  "funny": 0-100 integer,\n'
        '  "montage": 0-100 integer,\n'
        '  "viral": 0-100 integer,\n'
        '  "what_happened": "1-2 concise sentences based strictly on the transcript and signals (never invent kills not supported by evidence)",\n'
        '  "why_scored": "1 sentence explaining why this clip scored high or low",\n'
        '  "mood_fit": {"skill": "short note", "funny": "short note", "montage": "short note", "viral": "short note"},\n'
        '  "edit_suggestion": "1 concrete editing tip (captions, zoom, trim, or SFX)",\n'
        '  "trending_fit": "Short-form platform fit (TikTok / Shorts / Reels)"\n'
        "}"
    )

    payload = json.dumps({
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "format": "json",
        "options": {
            "temperature": 0.3,
            "num_predict": 512,
        },
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    content = raw.get("message", {}).get("content", "")
    if not content:
        return None
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        return None
    return parsed


def score_clips_with_ollama(
    clips: list[dict],
    game_id: Optional[str] = None,
    ollama_url: str = "http://localhost:11434",
    preferred_model: str = "qwen3:8b",
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[list[dict], bool]:
    """Enrich merged highlight clips with Qwen3 titles, mood scores, and AI rationale.

    Returns (clips, used_llm). Falls back gracefully to deterministic baseline scores
    if Ollama is unavailable or times out.
    """
    if not clips:
        return clips, False

    model_name = _check_ollama_model(ollama_url, preferred_model)
    if not model_name:
        if progress_cb:
            progress_cb(1.0, "Scored clips with multi-signal engine (Ollama offline)")
        return clips, False

    game_label = _GAME_DISPLAY_NAMES.get((game_id or "").lower(), game_id or "Gaming")
    scored_count = 0
    total = len(clips)

    for idx, clip in enumerate(clips):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        if progress_cb:
            progress_cb(
                idx / max(1, total),
                f"Scoring clip {idx + 1} / {total} with {model_name}...",
            )

        try:
            llm = _score_single_clip_ollama(ollama_url, model_name, clip, game_label)
            if not llm:
                continue

            base_moods = clip.get("mood_scores") or {"skill": 50, "funny": 50, "montage": 50, "viral": 50}
            blended_moods: dict[str, int] = {}
            for key in ("skill", "funny", "montage", "viral"):
                llm_val = _clamp_score(llm.get(key), base_moods[key])
                # Blend 65% LLM judgment + 35% measured audio/whisper/scene signal strength
                blended_moods[key] = int(round(0.65 * llm_val + 0.35 * base_moods[key]))

            title = str(llm.get("title") or "").strip().strip('"')
            if 2 <= len(title) <= 90:
                clip["title"] = title
                clip["label"] = title

            clip["mood_scores"] = blended_moods
            clip["composite_score"] = float(max(blended_moods.values()))
            clip["scored_by"] = model_name

            mood_fit_raw = llm.get("mood_fit")
            mood_fit = mood_fit_raw if isinstance(mood_fit_raw, dict) else {}
            rationale_obj = {
                "what_happened": str(llm.get("what_happened") or "").strip(),
                "why_scored": str(llm.get("why_scored") or "").strip(),
                "mood_fit": {
                    k: str(mood_fit.get(k, "")).strip()
                    for k in ("skill", "funny", "montage", "viral")
                },
                "edit_suggestion": str(llm.get("edit_suggestion") or "").strip(),
                "trending_fit": str(llm.get("trending_fit") or "").strip(),
            }
            clip["rationale"] = json.dumps(rationale_obj)
            scored_count += 1
        except Exception:
            # Keep deterministic baseline scores for this clip and continue
            continue

    clips.sort(key=lambda c: (c.get("composite_score", 0.0), c.get("confidence", 0.0)), reverse=True)
    if progress_cb:
        progress_cb(1.0, f"Scored {scored_count} / {total} clips with {model_name}")
    return clips, scored_count > 0
