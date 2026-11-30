"""Local Ollama (Qwen3) calibrated highlight scoring, standalone vs compilation classification,
continuous user feedback injection, and structured AI edit-plan generation."""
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
        if 0.0 < num <= 1.0:
            num *= 100.0
        return int(round(max(0.0, min(100.0, num))))
    except (TypeError, ValueError):
        return fallback


def _format_feedback_block(feedback_context: Optional[dict]) -> str:
    if not feedback_context:
        return ""
    lines: list[str] = []
    rejected = feedback_context.get("rejected_examples") or []
    approved = feedback_context.get("approved_examples") or []

    if rejected:
        lines.append("User's past critiques / rejected clips (STRICTLY calibrate against these):")
        for item in rejected[:6]:
            title = item.get("title") or "Clip"
            reason = item.get("written_reason") or "User rejected or disagreed with high score"
            lines.append(f"  - REJECTED '{title}': {reason}")
    if approved:
        lines.append("User's past approved clips (what this creator actually likes):")
        for item in approved[:4]:
            title = item.get("title") or "Clip"
            reason = item.get("written_reason") or "Approved as worthy"
            lines.append(f"  - APPROVED '{title}': {reason}")

    return ("\n" + "\n".join(lines) + "\n") if lines else ""


def unload_ollama_model(ollama_url: str, model_name: Optional[str] = None) -> list[str]:
    """Tell Ollama to immediately unload model(s) from RAM/VRAM (keep_alive=0)."""
    base = ollama_url.rstrip("/")
    targets: list[str] = []
    if model_name:
        targets.append(model_name)
    else:
        try:
            with urllib.request.urlopen(f"{base}/api/ps", timeout=2.5) as resp:
                ps = json.loads(resp.read().decode("utf-8"))
            for m in ps.get("models", []):
                name = m.get("name") or m.get("model")
                if name:
                    targets.append(name)
        except Exception:
            pass

    unloaded: list[str] = []
    for name in targets:
        try:
            payload = json.dumps({
                "model": name,
                "messages": [],
                "keep_alive": 0,
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{base}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                resp.read()
            unloaded.append(name)
        except Exception:
            continue
    return unloaded


def _urlopen_cancellable(
    req: urllib.request.Request,
    timeout_s: int,
    cancel_event: Optional[threading.Event] = None,
) -> bytes:
    """Execute urllib.request.urlopen while checking cancel_event every 0.2s."""
    if cancel_event is None:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read()

    if cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    result: dict = {}
    done = threading.Event()

    def _worker() -> None:
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                result["data"] = resp.read()
        except Exception as exc:
            result["error"] = exc
        finally:
            done.set()

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    while not done.wait(timeout=0.2):
        if cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

    if cancel_event.is_set():
        raise InterruptedError("Cancelled by user")
    if "error" in result:
        raise result["error"]
    return result.get("data", b"")


def _score_single_clip_ollama(
    ollama_url: str,
    model_name: str,
    clip: dict,
    game_label: str,
    feedback_block: str,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
    timeout_s: int = 45,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[Optional[dict], str, str]:
    base = ollama_url.rstrip("/")
    dur_s = round(clip.get("duration_ms", 10000) / 1000.0, 1)
    start_s = int(clip.get("start_time_ms", 0) // 1000)
    ts_str = f"{start_s // 60:02d}:{start_s % 60:02d}"
    transcript = (clip.get("transcript") or "").strip()
    signal_summary = clip.get("signal_summary") or clip.get("signal") or "audio/video highlight"
    skill_block = ""
    if skill_prompt and skill_prompt.strip():
        skill_block = (
            f"\nACTIVE PROCESSING SKILL ({skill_name or 'Custom Skill'}):\n"
            f"{skill_prompt.strip()[:1600]}\n"
        )

    prompt = (
        f"You are a strict, seasoned gaming clip editor grading a candidate clip from {game_label}.\n"
        "SCORING RUBRIC (DO NOT INFLATE SCORES):\n"
        "- A loud audio peak or swearing alone is NOT viral (score 45-68 max unless there is real gameplay payoff, mechanics, clutch, or an unforgettable joke).\n"
        "- 88-100: Rare extraordinary STANDALONE clip where gameplay skill/action, scene, and reaction ALL converge.\n"
        "- 72-87: Solid clip with clear entertainment or mechanical value.\n"
        "- 50-71: Situational moment (frustration, quick laugh, brief skirmish) that is weak alone and belongs in a themed COMPILATION or MONTAGE.\n"
        "- 0-49: Filler / unwatchable / skip.\n"
        f"{skill_block}"
        f"{feedback_block}\n"
        f"Clip timestamp: {ts_str} ({dur_s}s duration)\n"
        f"Measured signals: {signal_summary}\n"
        f"Spoken voice transcript: {transcript if transcript else '(no clear speech detected)'}\n\n"
        "Respond ONLY with valid JSON matching this exact schema:\n"
        "{\n"
        '  "title": "Punchy 3-7 word clip title grounded strictly in what happened",\n'
        '  "skill": 0-100 integer,\n'
        '  "funny": 0-100 integer,\n'
        '  "montage": 0-100 integer,\n'
        '  "viral": 0-100 integer,\n'
        '  "format_recommendation": "standalone" | "montage" | "compilation" | "skip",\n'
        '  "collection_theme": "Short theme if montage/compilation (e.g. Frustrating Moments, Teamfight Chaos, Clutch Plays, Funny Comms)",\n'
        '  "what_happened": "1-2 concise sentences grounded strictly in transcript and signals",\n'
        '  "why_scored": "1 honest sentence explaining why it scored high or low and whether it stands alone or needs a compilation",\n'
        '  "mood_fit": {"skill": "short note", "funny": "short note", "montage": "short note", "viral": "short note"},\n'
        '  "edit_suggestion": "1 concrete edit recommendation",\n'
        '  "trending_fit": "Short-form fit (Standalone TikTok/Shorts vs Themed Compilation/Montage)",\n'
        '  "edit_plan": {\n'
        '    "captions_on": true,\n'
        '    "caption_style": "bold" | "bar" | "karaoke" | "hormozi",\n'
        '    "transition": "cut" | "fade" | "zoom" | "glitch",\n'
        '    "zoom_peak": true | false,\n'
        '    "vertical_crop": false,\n'
        '    "voice_mod": "none"\n'
        "  }\n"
        "}"
    )

    payload = json.dumps({
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "format": "json",
        "keep_alive": "2m",
        "options": {
            "temperature": 0.25,
            "num_predict": 450,
        },
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    body = _urlopen_cancellable(req, timeout_s=timeout_s, cancel_event=cancel_event)
    raw = json.loads(body.decode("utf-8"))

    content = raw.get("message", {}).get("content", "")
    if not content:
        return None, prompt, ""
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        return None, prompt, content
    return parsed, prompt, content


def score_clips_with_ollama(
    clips: list[dict],
    game_id: Optional[str] = None,
    ollama_url: str = "http://localhost:11434",
    preferred_model: str = "qwen3:8b",
    feedback_context: Optional[dict] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
    unload_on_exit: bool = True,
) -> tuple[list[dict], bool]:
    """Enrich merged clips with calibrated Qwen3 scores, standalone/compilation tags, rationale, and edit plan.

    Serializes GPU access via gpu_gate so Whisper is evicted before Qwen3 loads (no VRAM paging).
    """
    from .gpu_gate import acquire_gpu_stage

    if not clips:
        return clips, False

    model_name = _check_ollama_model(ollama_url, preferred_model)
    if not model_name:
        if progress_cb:
            progress_cb(1.0, "Scored clips with multi-signal engine (Ollama offline)")
        return clips, False

    game_label = _GAME_DISPLAY_NAMES.get((game_id or "").lower(), game_id or "Gaming")
    feedback_block = _format_feedback_block(feedback_context)
    scored_count = 0
    total = len(clips)

    wait_cb = (lambda msg: progress_cb(0.0, msg)) if progress_cb else None
    with acquire_gpu_stage("ollama", ollama_url=ollama_url, cancel_event=cancel_event, wait_cb=wait_cb):
        try:
            for idx, clip in enumerate(clips):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Cancelled by user")

                if progress_cb:
                    progress_cb(
                        idx / max(1, total),
                        f"Scoring clip {idx + 1} / {total} with {model_name}...",
                    )

                try:
                    call_timeout = 95 if idx == 0 else 45
                    try:
                        llm, sent_prompt, raw_output = _score_single_clip_ollama(
                            ollama_url, model_name, clip, game_label, feedback_block,
                            skill_name=skill_name, skill_prompt=skill_prompt,
                            timeout_s=call_timeout, cancel_event=cancel_event,
                        )
                    except InterruptedError:
                        raise
                    except Exception:
                        if cancel_event and cancel_event.is_set():
                            raise InterruptedError("Cancelled by user")
                        # Retry once on transient cold-load timeout or malformed JSON
                        llm, sent_prompt, raw_output = _score_single_clip_ollama(
                            ollama_url, model_name, clip, game_label, feedback_block,
                            skill_name=skill_name, skill_prompt=skill_prompt,
                            timeout_s=60, cancel_event=cancel_event,
                        )
                    if not llm:
                        continue

                    base_moods = clip.get("mood_scores") or {"skill": 45, "funny": 45, "montage": 45, "viral": 45}
                    blended_moods: dict[str, int] = {}
                    for key in ("skill", "funny", "montage", "viral"):
                        llm_val = _clamp_score(llm.get(key), base_moods[key])
                        blended_moods[key] = int(round(0.60 * llm_val + 0.40 * base_moods[key]))

                    fmt_rec = str(llm.get("format_recommendation") or clip.get("format_recommendation") or "compilation").lower().strip()
                    if fmt_rec not in ("standalone", "montage", "compilation", "skip"):
                        fmt_rec = "standalone" if max(blended_moods.values()) >= 75 else "compilation"

                    # Prevent montage/compilation/skip clips from being over-scored as 90+ standalone viral
                    if fmt_rec in ("compilation", "montage"):
                        blended_moods["viral"] = min(blended_moods["viral"], 74)
                    elif fmt_rec == "skip":
                        for k in blended_moods:
                            blended_moods[k] = min(blended_moods[k], 48)

                    theme = str(llm.get("collection_theme") or clip.get("collection_theme") or "").strip()[:48]
                    clip["format_recommendation"] = fmt_rec
                    clip["collection_theme"] = theme or None

                    title = str(llm.get("title") or "").strip().strip('"')
                    if 2 <= len(title) <= 90:
                        clip["title"] = title
                        clip["label"] = title

                    clip["mood_scores"] = blended_moods
                    clip["composite_score"] = float(max(blended_moods.values()))
                    clip["scored_by"] = model_name

                    raw_plan = llm.get("edit_plan")
                    edit_plan = raw_plan if isinstance(raw_plan, dict) else {}
                    normalized_plan = {
                        "captions_on": bool(edit_plan.get("captions_on", bool(clip.get("transcript")))),
                        "caption_style": str(edit_plan.get("caption_style") or "bold") if str(edit_plan.get("caption_style") or "bold") in ("bold", "bar", "karaoke", "hormozi") else "bold",
                        "transition": str(edit_plan.get("transition") or "fade") if str(edit_plan.get("transition") or "fade") in ("cut", "fade", "zoom", "glitch", "wipe") else "fade",
                        "zoom_peak": bool(edit_plan.get("zoom_peak", True)),
                        "vertical_crop": bool(edit_plan.get("vertical_crop", False)),
                        "voice_mod": str(edit_plan.get("voice_mod") or "none") if str(edit_plan.get("voice_mod") or "none") in ("none", "deep", "chipmunk", "echo", "reverb", "slowmo") else "none",
                    }
                    clip["edit_plan"] = normalized_plan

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
                        "format_recommendation": fmt_rec,
                        "collection_theme": theme,
                        "edit_plan": normalized_plan,
                        "llm_model": model_name,
                        "skill_name": skill_name or "Default Gaming",
                        "llm_prompt": sent_prompt,
                        "llm_raw_output": raw_output,
                    }
                    clip["rationale"] = json.dumps(rationale_obj)
                    scored_count += 1
                except InterruptedError:
                    raise
                except Exception:
                    continue
        finally:
            if unload_on_exit:
                unload_ollama_model(ollama_url, model_name)

    clips.sort(key=lambda c: (c.get("composite_score", 0.0), c.get("confidence", 0.0)), reverse=True)
    if progress_cb:
        progress_cb(1.0, f"Scored {scored_count} / {total} clips with {model_name}")
    return clips, scored_count > 0
