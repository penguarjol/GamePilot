"""Local Ollama (Qwen3 + optional local Vision-LLM) calibrated highlight scoring,
Game Skill + Playstyle composition, telemetry & viral benchmark injection, and edit plans."""
from __future__ import annotations

import base64
import json
import threading
import urllib.request
from typing import Callable, Optional

_GAME_DISPLAY_NAMES: dict[str, str] = {
    "league": "League of Legends",
    "tft": "Teamfight Tactics",
    "pubg": "PUBG: Battlegrounds",
    "warzone": "Call of Duty: Warzone",
    "valorant": "Valorant",
    "cs2": "Counter-Strike 2",
    "fortnite": "Fortnite",
    "apex": "Apex Legends",
    "overwatch": "Overwatch 2",
    "minecraft": "Minecraft",
    "tarkov": "Escape from Tarkov",
    "arc-raiders": "ARC Raiders",
    "project-zomboid": "Project Zomboid",
    "peak": "PEAK",
    "roblox": "Roblox",
    "poe": "Path of Exile",
    "runescape": "RuneScape",
    "cod": "Call of Duty",
}

_VISION_MODEL_PREFIXES = (
    "qwen3-vl",
    "qwen2.5vl",
    "qwen2-vl",
    "minicpm-v",
    "llama3.2-vision",
    "llava",
)

_VALID_SFX_CUES = (
    "none",
    "vine_boom",
    "airhorn",
    "sad_violin",
    "bruh",
    "mlg_hitmarker",
    "ding",
)

_VALID_MONTAGE_ROLES = (
    "opener",
    "beat_drop",
    "rapid_cut",
    "closer",
)


def _list_ollama_models(ollama_url: str) -> list[str]:
    base = ollama_url.rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def _check_ollama_model(ollama_url: str, preferred_model: str) -> Optional[str]:
    models = _list_ollama_models(ollama_url)
    if not models:
        return None
    if preferred_model in models:
        return preferred_model
    for m in models:
        if m.startswith(preferred_model.split(":")[0]):
            return m
    return models[0]


def _detect_vision_model(
    ollama_url: str,
    preferred_vision_model: Optional[str] = None,
) -> Optional[str]:
    """Check Ollama /api/tags for an installed local vision model (qwen2.5vl, llama3.2-vision, llava, or explicit)."""
    pref = (preferred_vision_model or "").strip()
    if pref.lower() in ("none", "off", "false", "disabled"):
        return None

    models = _list_ollama_models(ollama_url)
    if not models:
        return None

    if pref and pref.lower() != "auto":
        if pref in models:
            return pref
        pref_base = pref.split(":")[0].lower()
        for m in models:
            if m.lower().startswith(pref_base):
                return m

    for prefix in _VISION_MODEL_PREFIXES:
        for m in models:
            if m.lower().startswith(prefix):
                return m
    return None


def check_ollama_gpu_fit(ollama_url: str, model_name: str) -> dict:
    """Query Ollama GET /api/ps to verify whether a model is loaded 100% in VRAM or spilling to CPU."""
    base = (ollama_url or "").rstrip("/")
    target = (model_name or "").strip().lower()
    target_base = target.split(":")[0] if target else ""
    default = {
        "loaded": False,
        "size_bytes": 0,
        "size_vram": 0,
        "cpu_spill_pct": 0.0,
    }
    if not base:
        return default
    try:
        with urllib.request.urlopen(f"{base}/api/ps", timeout=2.5) as resp:
            ps = json.loads(resp.read().decode("utf-8"))
        models = ps.get("models") if isinstance(ps, dict) else []
        if not isinstance(models, list):
            return default
        matched = None
        for m in models:
            if not isinstance(m, dict):
                continue
            name = str(m.get("name") or m.get("model") or "").strip().lower()
            if not name:
                continue
            if not target or name == target or (target_base and name.split(":")[0] == target_base):
                matched = m
                break
        if matched is None:
            return default
        size_bytes = max(0, int(matched.get("size") or 0))
        size_vram = max(0, int(matched.get("size_vram") or 0))
        if size_bytes > 0:
            cpu_bytes = max(0, size_bytes - size_vram)
            cpu_spill_pct = round((cpu_bytes / float(size_bytes)) * 100.0, 2)
        else:
            cpu_spill_pct = 0.0
        return {
            "loaded": True,
            "size_bytes": size_bytes,
            "size_vram": size_vram,
            "cpu_spill_pct": cpu_spill_pct,
        }
    except Exception:
        return default


def _extract_clip_keyframes_b64(
    video_path: str,
    start_ms: int,
    peak_ms: int,
    end_ms: int,
    max_width: int = 1024,
    jpeg_quality: int = 82,
) -> list[str]:
    """Extract up to 3 legible 1024px JPEG keyframes (start, peak, end) as base64 strings."""
    if not video_path:
        return []
    try:
        import cv2

        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return []
        try:
            dur = max(1000, int(end_ms) - int(start_ms))
            t_start = int(start_ms) + min(1500, int(dur * 0.15))
            t_peak = max(int(start_ms), min(int(end_ms), int(peak_ms)))
            t_end = max(t_start, int(end_ms) - min(1500, int(dur * 0.15)))

            timestamps: list[int] = []
            for t in (t_start, t_peak, t_end):
                if all(abs(t - prev) >= 300 for prev in timestamps):
                    timestamps.append(t)

            images: list[str] = []
            for ts in timestamps[:3]:
                cap.set(cv2.CAP_PROP_POS_MSEC, float(ts))
                ret, frame = cap.read()
                if not ret or frame is None:
                    continue
                h, w = frame.shape[:2]
                if w > max_width and w > 0:
                    scale = max_width / float(w)
                    frame = cv2.resize(frame, (max_width, max(1, int(round(h * scale)))))
                ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)])
                if ok and buf is not None:
                    images.append(base64.b64encode(buf.tobytes()).decode("ascii"))
            return images
        finally:
            cap.release()
    except Exception:
        return []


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

    sw = feedback_context.get("signal_weights")
    if isinstance(sw, dict) and sw:
        parts: list[str] = []
        for k, label in (
            ("audio_scale", "Audio"),
            ("motion_scale", "Motion"),
            ("scene_scale", "Scene"),
            ("reaction_scale", "Reaction"),
        ):
            if k in sw:
                try:
                    parts.append(f"{label} {float(sw[k]):.2f}x")
                except (TypeError, ValueError):
                    pass
        if "score_bias" in sw:
            try:
                parts.append(f"Score bias {float(sw['score_bias']):+.1f}")
            except (TypeError, ValueError):
                pass
        if "standalone_bar_shift" in sw:
            try:
                parts.append(f"Standalone bar {float(sw['standalone_bar_shift']):+.1f}")
            except (TypeError, ValueError):
                pass
        if parts:
            lines.append("Learned creator signal calibration: " + ", ".join(parts))

    rejected = feedback_context.get("rejected_examples") or []
    approved = feedback_context.get("approved_examples") or []

    # Gold-set few-shot anchoring (up to 2 real approved + 2 rejected examples)
    gold_approved = [item for item in approved if isinstance(item, dict)][:2]
    gold_rejected = [item for item in rejected if isinstance(item, dict)][:2]
    if gold_approved or gold_rejected:
        lines.append("GOLD-SET FEW-SHOT ANCHOR EXAMPLES (calibrate your rubric tiers strictly against these):")
        for item in gold_approved:
            title = item.get("title") or "Clip"
            reason = item.get("written_reason") or "Approved as worthy"
            transcript = str(item.get("transcript") or "").strip()[:120]
            tx_part = f' | transcript="{transcript}"' if transcript else ""
            lines.append(f"  - [GOLD APPROVED] '{title}': {reason}{tx_part}")
        for item in gold_rejected:
            title = item.get("title") or "Clip"
            reason = item.get("written_reason") or "User rejected or disagreed with high score"
            transcript = str(item.get("transcript") or "").strip()[:120]
            tx_part = f' | transcript="{transcript}"' if transcript else ""
            lines.append(f"  - [GOLD REJECTED] '{title}': {reason}{tx_part}")

    if rejected[2:]:
        lines.append("Additional past critiques / rejected clips:")
        for item in rejected[2:6]:
            if isinstance(item, dict):
                title = item.get("title") or "Clip"
                reason = item.get("written_reason") or "User rejected or disagreed with high score"
                lines.append(f"  - REJECTED '{title}': {reason}")
    if approved[2:]:
        lines.append("Additional past approved clips:")
        for item in approved[2:4]:
            if isinstance(item, dict):
                title = item.get("title") or "Clip"
                reason = item.get("written_reason") or "Approved as worthy"
                lines.append(f"  - APPROVED '{title}': {reason}")

    return ("\n" + "\n".join(lines) + "\n") if lines else ""


def _format_viral_benchmark_block(viral_benchmark: Optional[dict]) -> str:
    if not viral_benchmark or not isinstance(viral_benchmark, dict):
        return ""
    lines: list[str] = []
    median_dur = viral_benchmark.get("median_duration_s")
    if median_dur:
        try:
            lines.append(f"- Winning viral clip duration for this game: ~{float(median_dur):.0f}s")
        except (TypeError, ValueError):
            pass
    hooks = viral_benchmark.get("top_hooks") or viral_benchmark.get("opening_hooks") or []
    if hooks:
        cleaned = [str(h).strip() for h in hooks[:5] if str(h).strip()]
        if cleaned:
            lines.append("- Top opening hooks: " + "; ".join(cleaned))
    hashtags = viral_benchmark.get("hashtags") or viral_benchmark.get("trending_hashtags") or []
    if hashtags:
        cleaned_tags = [str(h).strip() for h in hashtags[:8] if str(h).strip()]
        if cleaned_tags:
            lines.append("- Active trending hashtags: " + ", ".join(cleaned_tags))
    summary = str(viral_benchmark.get("summary") or "").strip()
    if summary:
        lines.append(f"- Community pulse: {summary[:300]}")
    if not lines:
        return ""
    return "\nLIVE VIRAL BENCHMARK PULSE:\n" + "\n".join(lines) + "\n"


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


def _build_system_prompt(
    game_label: str,
    feedback_block: str,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
    game_skill: Optional[dict] = None,
    viral_benchmark: Optional[dict] = None,
) -> str:
    """Shared system prompt composing Game Skill + Playstyle Skill + Viral Pulse + Feedback."""
    game_skill_block = ""
    if game_skill and isinstance(game_skill, dict):
        body = str(game_skill.get("body") or "").strip()
        if body:
            ver = game_skill.get("version", 1)
            genre = game_skill.get("genre", "generic")
            game_skill_block = (
                f"\nGAME SKILL RUBRIC ({game_label}, genre={genre}, v{ver}):\n"
                f"{body[:1800]}\n"
            )

    skill_block = ""
    if skill_prompt and skill_prompt.strip():
        skill_block = (
            f"\nACTIVE PLAYSTYLE SKILL ({skill_name or 'Custom Skill'}):\n"
            f"{skill_prompt.strip()[:1600]}\n"
        )

    viral_block = _format_viral_benchmark_block(viral_benchmark)

    return (
        f"You are a strict, seasoned gaming clip editor grading candidate clips from {game_label}.\n"
        "SCORING RUBRIC (DO NOT INFLATE SCORES):\n"
        "- A loud audio peak or swearing alone is NOT viral (score 45-68 max unless there is real gameplay payoff, mechanics, clutch, or an unforgettable joke).\n"
        "- 88-100: Rare extraordinary STANDALONE clip where gameplay skill/action, scene, and reaction ALL converge.\n"
        "- 72-87: Solid clip with clear entertainment or mechanical value.\n"
        "- 50-71: Situational moment (frustration, quick laugh, brief skirmish) that is weak alone and belongs in a themed COMPILATION or MONTAGE.\n"
        "- 0-49: Filler / unwatchable / skip.\n"
        "ANTI-LOADING-SCREEN & SCRIPT/NARRATIVE INTERPRETATION:\n"
        "- Interpret the spoken script and narrative carefully (story, joke, banter, callout, stakes, comedic timing) to judge whether the speech actually has meaning and matches the gameplay moment.\n"
        "- Loading screens, queues, lobbies, menus, dead air, or clips with no meaningful speech (or only filler/hallucinated 'thank you' / 'thanks for watching' / music) MUST score 0-35 with format_recommendation: \"skip\".\n"
        "DYNAMIC BOUNDARIES & CLIP CHAINING:\n"
        "- Use the extended surrounding transcript (BEFORE / IN CLIP / AFTER) to recommend natural recommended_start_s and recommended_end_s (absolute seconds in source video) so clips finish complete sentences, jokes, or plays instead of cutting abruptly mid-thought.\n"
        "- Set chain_with_next: true if the conversation, joke, or gameplay play clearly continues immediately after the clip ends.\n"
        "BEAT-SYNCED MONTAGE RUBRIC:\n"
        "- A high Montage clip (75-100) has a crisp kinetic impact moment (kill shot, sniper headshot, clutch finish, pentakill hit) with a clean visual build-up and low dependence on long dialogue — ideal for syncing to a song's bass drops with fast-forward lead-in and slow-motion impact.\n"
        "- Estimate impact_offset_s (seconds from clip start where the main kill/impact hit lands) and montage_role (opener, beat_drop, rapid_cut, or closer) for beat-synced editing.\n"
        f"{game_skill_block}"
        f"{skill_block}"
        f"{viral_block}"
        f"{feedback_block}"
        "Respond ONLY with valid JSON."
    )


def _overlapping_telemetry_labels(
    clip: dict,
    telemetry_events: Optional[list[dict]] = None,
) -> list[str]:
    start_ms = int(clip.get("start_time_ms", 0)) - 2000
    end_ms = int(clip.get("end_time_ms", start_ms + int(clip.get("duration_ms", 10000)))) + 2000
    labels: list[str] = []
    seen: set[str] = set()

    sources: list[dict] = []
    if isinstance(clip.get("telemetry_events"), list):
        sources.extend(e for e in clip["telemetry_events"] if isinstance(e, dict))
    if telemetry_events:
        for ev in telemetry_events:
            if not isinstance(ev, dict) or ev.get("timestamp_ms") is None:
                continue
            ts = int(ev["timestamp_ms"])
            if start_ms <= ts <= end_ms:
                sources.append(ev)

    for ev in sources:
        lbl = str(ev.get("label") or ev.get("event_type") or "").strip()
        if lbl and lbl.lower() not in seen:
            seen.add(lbl.lower())
            labels.append(lbl)
    return labels


def _format_clip_spec(clip: dict, telemetry_events: Optional[list[dict]] = None) -> str:
    start_ms = int(clip.get("start_time_ms", 0))
    end_ms = int(clip.get("end_time_ms", start_ms + int(clip.get("duration_ms", 10000))))
    dur_s = round(clip.get("duration_ms", max(1000, end_ms - start_ms)) / 1000.0, 1)
    start_s_int = int(start_ms // 1000)
    ts_str = f"{start_s_int // 60:02d}:{start_s_int % 60:02d}"
    transcript = (clip.get("transcript") or "").strip()
    ext_transcript = (clip.get("extended_transcript") or "").strip()
    signal_summary = clip.get("signal_summary") or clip.get("signal") or "audio/video highlight"
    lines = [
        f"Clip timestamp: {ts_str} ({start_ms / 1000.0:.1f}s - {end_ms / 1000.0:.1f}s, {dur_s}s duration)",
        f"Measured signals: {signal_summary}",
    ]
    tel_labels = _overlapping_telemetry_labels(clip, telemetry_events)
    if tel_labels:
        lines.append(f"Verified game telemetry: {', '.join(tel_labels[:6])}")
    ocr_text = str(clip.get("ocr_text") or "").strip()
    if ocr_text:
        lines.append(f"On-screen HUD OCR text: {ocr_text[:300]}")
    hook_audit = clip.get("hook_audit")
    if isinstance(hook_audit, dict) and hook_audit.get("ok"):
        try:
            from .hook_audit import format_hook_audit_tag
            tag = format_hook_audit_tag(hook_audit)
            if tag:
                lines.append(tag)
        except Exception:
            pass
    visual_state = clip.get("visual_state")
    if isinstance(visual_state, dict) and visual_state:
        vs_parts: list[str] = []
        if "is_death_screen" in visual_state:
            vs_parts.append(f"is_death_screen={bool(visual_state['is_death_screen'])}")
        if "gray_death_ratio" in visual_state:
            try:
                vs_parts.append(f"gray_death_ratio={float(visual_state['gray_death_ratio']):.2f}")
            except (TypeError, ValueError):
                pass
        if "static_lobby_ratio" in visual_state:
            try:
                vs_parts.append(f"static_lobby_ratio={float(visual_state['static_lobby_ratio']):.2f}")
            except (TypeError, ValueError):
                pass
        if "center_motion_score" in visual_state:
            try:
                vs_parts.append(f"center_motion_score={float(visual_state['center_motion_score']):.2f}")
            except (TypeError, ValueError):
                pass
        if vs_parts:
            lines.append("Deterministic visual state: " + ", ".join(vs_parts))
    prosody = clip.get("prosody")
    if isinstance(prosody, dict) and prosody:
        p_parts: list[str] = []
        for k in ("excitement_score", "laughter_prob", "speech_rate_wps"):
            if k in prosody:
                try:
                    p_parts.append(f"{k}={float(prosody[k]):.2f}")
                except (TypeError, ValueError):
                    pass
        if p_parts:
            lines.append("Vocal prosody: " + ", ".join(p_parts))
    lines.append(f"Spoken voice transcript: {transcript if transcript else '(no clear speech detected)'}")
    if ext_transcript:
        lines.append(f"Extended surrounding transcript (for cut timing & context):\n{ext_transcript}")
    return "\n".join(lines)


_CLIP_JSON_SCHEMA = (
    "{\n"
    '  "title": "Punchy 3-7 word clip title grounded strictly in what happened",\n'
    '  "skill": 0-100 integer,\n'
    '  "funny": 0-100 integer,\n'
    '  "montage": 0-100 integer,\n'
    '  "viral": 0-100 integer,\n'
    '  "player_is_actor": true | false (true if the local player performed the play, false if observing/killed),\n'
    '  "is_player_dead_or_spectating": true | false (true if gray death screen, dead, or spectating),\n'
    '  "action_tier": 0 | 1 | 2 | 3 (0=none/idle, 1=routine, 2=strong play, 3=extraordinary multi-kill/clutch),\n'
    '  "humor_tier": 0 | 1 | 2 | 3 (0=none, 1=mild chuckle, 2=funny banter/fail, 3=hilarious viral moment),\n'
    '  "clutch_tier": 0 | 1 | 2 | 3 (0=none, 1=minor turn, 2=decisive clutch, 3=insane 1vX/steal),\n'
    '  "narrative_completeness": 0 | 1 | 2 | 3 (0=fragment/cutoff, 1=partial, 2=clear setup+payoff, 3=complete arc),\n'
    '  "format_recommendation": "standalone" | "montage" | "compilation" | "skip",\n'
    '  "collection_theme": "Short theme if montage/compilation (e.g. Frustrating Moments, Teamfight Chaos, Clutch Plays, Funny Comms)",\n'
    '  "recommended_start_s": float absolute seconds in source video (or null to keep current),\n'
    '  "recommended_end_s": float absolute seconds in source video (or null to keep current),\n'
    '  "chain_with_next": true | false (true if the conversation/play clearly continues past the end of the clip),\n'
    '  "impact_offset_s": float seconds from clip start where the main kill/impact hit lands,\n'
    '  "montage_role": "opener" | "beat_drop" | "rapid_cut" | "closer",\n'
    '  "what_happened": "1-2 concise sentences grounded strictly in transcript, visuals, and signals",\n'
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
    '    "voice_mod": "none",\n'
    '    "meme_text": "Optional 1-3 word punchline (e.g. COOKED, CLUTCH, NO WAY) or null",\n'
    '    "meme_sticker_query": "Optional short reaction sticker search term or null",\n'
    '    "sfx_cue": "none" | "vine_boom" | "airhorn" | "sad_violin" | "bruh" | "mlg_hitmarker" | "ding"\n'
    "  }\n"
    "}"
)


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
    game_skill: Optional[dict] = None,
    viral_benchmark: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
    images_b64: Optional[list[str]] = None,
) -> tuple[Optional[dict], str, str]:
    base = ollama_url.rstrip("/")
    sys_prompt = _build_system_prompt(
        game_label,
        feedback_block,
        skill_name,
        skill_prompt,
        game_skill=game_skill,
        viral_benchmark=viral_benchmark,
    )
    vision_note = (
        "\nKeyframes attached (start, peak, end): verify whether real gameplay/action is visible "
        "rather than lobby/menu/grey death screen.\n"
        if images_b64
        else ""
    )
    user_prompt = (
        f"{_format_clip_spec(clip, telemetry_events=telemetry_events)}\n"
        f"{vision_note}\n"
        f"Return valid JSON matching this exact schema:\n{_CLIP_JSON_SCHEMA}"
    )
    full_prompt_log = f"[SYSTEM]\n{sys_prompt}\n\n[USER]\n{user_prompt}"

    user_msg: dict = {"role": "user", "content": user_prompt}
    if images_b64:
        user_msg["images"] = list(images_b64[:3])

    payload = json.dumps({
        "model": model_name,
        "messages": [
            {"role": "system", "content": sys_prompt},
            user_msg,
        ],
        "stream": False,
        "think": False,
        "format": "json",
        "keep_alive": "2m",
        "options": {
            "num_ctx": 4096,
            "temperature": 0.25,
            "num_predict": 580,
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
        return None, full_prompt_log, ""
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        return None, full_prompt_log, content
    return parsed, full_prompt_log, content


def _score_batch_clips_ollama(
    ollama_url: str,
    model_name: str,
    batch: list[dict],
    game_label: str,
    feedback_block: str,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
    timeout_s: int = 110,
    cancel_event: Optional[threading.Event] = None,
    game_skill: Optional[dict] = None,
    viral_benchmark: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
) -> tuple[dict[int, dict], str, str]:
    """Score up to 4 clips in one KV-cached Ollama request to cut HTTP & prompt overhead ~3x."""
    base = ollama_url.rstrip("/")
    sys_prompt = _build_system_prompt(
        game_label,
        feedback_block,
        skill_name,
        skill_prompt,
        game_skill=game_skill,
        viral_benchmark=viral_benchmark,
    )
    items_txt = []
    for i, clip in enumerate(batch):
        items_txt.append(f"--- CLIP index={i} ---\n{_format_clip_spec(clip, telemetry_events=telemetry_events)}")
    user_prompt = (
        f"Grade all {len(batch)} clips below independently.\n\n"
        + "\n\n".join(items_txt)
        + "\n\nRespond ONLY with valid JSON object {\"clips\": [...]} where each item includes "
        '"index": 0..N-1 plus every field of:\n'
        + _CLIP_JSON_SCHEMA
    )
    full_prompt_log = f"[SYSTEM]\n{sys_prompt}\n\n[USER]\n{user_prompt}"

    payload = json.dumps({
        "model": model_name,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "think": False,
        "format": "json",
        "keep_alive": "2m",
        "options": {
            "num_ctx": 8192,
            "temperature": 0.25,
            "num_predict": min(2800, 600 * len(batch)),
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
        return {}, full_prompt_log, ""

    parsed = json.loads(content)
    items = parsed.get("clips") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    by_idx: dict[int, dict] = {}
    if isinstance(items, list):
        for pos, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            raw_idx = item.get("index")
            try:
                idx_int = int(raw_idx) if raw_idx is not None else pos
            except (TypeError, ValueError):
                idx_int = pos
            if 0 <= idx_int < len(batch) and idx_int not in by_idx:
                by_idx[idx_int] = item
    return by_idx, full_prompt_log, content


def _clean_short_optional(val: object, max_len: int = 28, max_words: int = 4) -> Optional[str]:
    if val is None:
        return None
    txt = str(val).strip().strip("\"'")
    if not txt or txt.lower() in ("none", "null", "n/a", "nil"):
        return None
    words = txt.split()[:max_words]
    out = " ".join(words)[:max_len].strip()
    return out or None


def _parse_optional_finite_float(val: object) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)  # type: ignore[arg-type]
        if num == num and abs(num) != float("inf"):
            return num
    except (TypeError, ValueError):
        pass
    return None


def compute_viral_fit_score(clip: dict, viral_benchmark: Optional[dict]) -> dict:
    """Compare a clip's pacing, score, prosody, visuals, OCR, and keywords against a viral benchmark."""
    bench = viral_benchmark if isinstance(viral_benchmark, dict) else {}
    has_bench = bool(bench)
    benchmark_source = (
        str(bench.get("source") or bench.get("benchmark_source") or "viral_benchmark").strip()
        if has_bench
        else "default_heuristic"
    )

    dur_ms = clip.get("duration_ms")
    if dur_ms is None:
        s_ms = int(clip.get("start_time_ms", 0) or 0)
        e_ms = int(clip.get("end_time_ms", s_ms + 15000) or (s_ms + 15000))
        dur_ms = max(1000, e_ms - s_ms)
    duration_s = max(0.5, float(dur_ms) / 1000.0)

    median_dur_s = 18.0
    raw_median = bench.get("median_duration_s")
    if raw_median is not None:
        try:
            parsed_m = float(raw_median)
            if parsed_m > 1.0:
                median_dur_s = parsed_m
        except (TypeError, ValueError):
            pass

    low_bound_s = max(4.0, median_dur_s * 0.55)
    high_bound_s = max(median_dur_s + 8.0, median_dur_s * 1.55)

    base_raw = clip.get("calibrated_score")
    if base_raw is None:
        base_raw = clip.get("composite_score", 50.0)
    try:
        score = float(base_raw)
        if 0.0 < score <= 1.0:
            score *= 100.0
    except (TypeError, ValueError):
        score = 50.0

    reasons: list[str] = []

    if duration_s < low_bound_s:
        duration_fit = "too_short"
        score -= 14.0
        reasons.append(f"Too short ({duration_s:.0f}s vs ~{median_dur_s:.0f}s viral median)")
    elif duration_s > high_bound_s:
        duration_fit = "too_long"
        score -= 18.0
        reasons.append(f"Runs long ({duration_s:.0f}s vs ~{median_dur_s:.0f}s viral median)")
    else:
        duration_fit = "ideal"
        score += 10.0
        reasons.append(f"Ideal pacing ({duration_s:.0f}s matches ~{median_dur_s:.0f}s viral median)")

    raw_montage_cut = bench.get("montage_cut_len_s")
    if raw_montage_cut is not None:
        try:
            cut_s = float(raw_montage_cut)
            if cut_s > 0.5 and str(clip.get("format_recommendation") or "").lower() == "montage":
                if abs(duration_s - cut_s) <= max(2.5, cut_s * 0.6):
                    score += 5.0
                    reasons.append(f"Fits montage cut pacing (~{cut_s:.1f}s)")
        except (TypeError, ValueError):
            pass

    prosody = clip.get("prosody") if isinstance(clip.get("prosody"), dict) else {}
    raw_exc = prosody.get("excitement_score")
    if raw_exc is not None:
        try:
            exc = float(raw_exc)
            if exc >= 0.65:
                score += 8.0
                reasons.append("High vocal excitement")
            elif exc <= 0.20:
                score -= 5.0
                reasons.append("Low vocal energy")
        except (TypeError, ValueError):
            pass

    visual_state = clip.get("visual_state") if isinstance(clip.get("visual_state"), dict) else {}
    is_death = bool(visual_state.get("is_death_screen"))
    if is_death:
        score -= 32.0
        reasons.append("Death screen detected")
    else:
        raw_lobby = visual_state.get("static_lobby_ratio")
        if raw_lobby is not None:
            try:
                if float(raw_lobby) >= 0.55:
                    score -= 20.0
                    reasons.append("Static lobby/menu screen")
            except (TypeError, ValueError):
                pass

    ocr_flags = clip.get("ocr_flags") if isinstance(clip.get("ocr_flags"), dict) else {}
    pos_ocr_keys = ("kill", "kill_feed", "victory", "clutch", "ace", "multikill", "headshot", "objective", "has_kill_feed")
    neg_ocr_keys = ("is_loading", "is_menu", "is_lobby", "is_death", "death_screen")
    if any(bool(ocr_flags.get(k)) for k in pos_ocr_keys):
        score += 8.0
        reasons.append("HUD kill/objective confirmation")
    if any(bool(ocr_flags.get(k)) for k in neg_ocr_keys):
        score -= 18.0
        reasons.append("HUD indicates menu/loading/death")

    haystack = " ".join(
        str(clip.get(k) or "") for k in ("title", "label", "transcript")
    ).lower()
    if haystack.strip() and has_bench:
        bench_terms: list[str] = []
        for field in ("top_hooks", "opening_hooks", "trending_topics", "hashtags", "trending_hashtags"):
            vals = bench.get(field)
            if isinstance(vals, list):
                for v in vals[:12]:
                    txt = str(v or "").strip().lstrip("#").lower()
                    if txt:
                        bench_terms.append(txt)
        matched_terms: list[str] = []
        for term in bench_terms:
            if len(term) >= 3 and term in haystack:
                if term not in matched_terms:
                    matched_terms.append(term)
            else:
                for tok in term.split():
                    tok_clean = tok.strip(".,!?\"'()[]{}")
                    if len(tok_clean) >= 4 and tok_clean in haystack and tok_clean not in matched_terms:
                        matched_terms.append(tok_clean)
        if matched_terms:
            bonus = min(12.0, 6.0 + 3.0 * (len(matched_terms) - 1))
            score += bonus
            reasons.append(f"Matches trending hook/topic: {', '.join(matched_terms[:3])}")

    if is_death:
        score = min(score, 42.0)

    viral_fit_score = int(round(max(0.0, min(100.0, score))))
    if not reasons:
        reasons.append(f"Scored {viral_fit_score}/100 against {benchmark_source}")

    return {
        "viral_fit_score": viral_fit_score,
        "duration_fit": duration_fit,
        "benchmark_source": benchmark_source,
        "reasons": reasons[:5],
    }


def _apply_llm_result_to_clip(
    clip: dict,
    llm: dict,
    model_name: str,
    skill_name: Optional[str],
    sent_prompt: str,
    raw_output: str,
    all_transcript_segments: Optional[list[dict]] = None,
    viral_benchmark: Optional[dict] = None,
) -> None:
    base_moods = clip.get("mood_scores") or {"skill": 45, "funny": 45, "montage": 45, "viral": 45}
    llm_moods: dict[str, int] = {
        key: _clamp_score(llm.get(key), base_moods[key])
        for key in ("skill", "funny", "montage", "viral")
    }

    raw_fmt = str(llm.get("format_recommendation") or clip.get("format_recommendation") or "compilation").lower().strip()
    heavy_llm_override = raw_fmt == "skip" or max(llm_moods.values()) <= 42

    blended_moods: dict[str, int] = {}
    for key in ("skill", "funny", "montage", "viral"):
        if heavy_llm_override:
            val = int(round(0.85 * llm_moods[key] + 0.15 * base_moods[key]))
            cap = 38 if raw_fmt == "skip" else 42
            blended_moods[key] = min(val, cap)
        else:
            blended_moods[key] = int(round(0.60 * llm_moods[key] + 0.40 * base_moods[key]))

    fmt_rec = raw_fmt
    if fmt_rec not in ("standalone", "montage", "compilation", "skip"):
        fmt_rec = "standalone" if max(blended_moods.values()) >= 75 else "compilation"

    if fmt_rec in ("compilation", "montage"):
        blended_moods["viral"] = min(blended_moods["viral"], 74)
    elif fmt_rec == "skip":
        for k in blended_moods:
            blended_moods[k] = min(blended_moods[k], 38)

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
    clip["chain_with_next"] = bool(llm.get("chain_with_next", False))

    # Apply LLM-recommended dynamic clip boundaries when valid and within safe lookback/lookahead bounds
    cur_start_ms = int(clip.get("start_time_ms", 0))
    cur_end_ms = int(clip.get("end_time_ms", cur_start_ms + int(clip.get("duration_ms", 10000))))
    cur_start_s = cur_start_ms / 1000.0
    cur_end_s = cur_end_ms / 1000.0
    min_bound_s = max(0.0, cur_start_s - 20.0)
    max_bound_s = cur_end_s + 25.0

    rec_start_s = _parse_optional_finite_float(llm.get("recommended_start_s"))
    rec_end_s = _parse_optional_finite_float(llm.get("recommended_end_s"))
    if rec_start_s is not None or rec_end_s is not None:
        cand_start_s = rec_start_s if (rec_start_s is not None and min_bound_s <= rec_start_s <= max_bound_s) else cur_start_s
        cand_end_s = rec_end_s if (rec_end_s is not None and min_bound_s <= rec_end_s <= max_bound_s) else cur_end_s
        cand_dur_s = cand_end_s - cand_start_s
        if 6.0 <= cand_dur_s <= 90.0 and (
            (rec_start_s is None or min_bound_s <= rec_start_s <= max_bound_s)
            and (rec_end_s is None or min_bound_s <= rec_end_s <= max_bound_s)
        ):
            new_start_ms = int(round(cand_start_s * 1000.0))
            new_end_ms = int(round(cand_end_s * 1000.0))
            clip["start_time_ms"] = new_start_ms
            clip["end_time_ms"] = new_end_ms
            clip["duration_ms"] = max(1000, new_end_ms - new_start_ms)
            if all_transcript_segments is not None:
                from .clustering import _extract_transcript_window
                new_txt, new_segs = _extract_transcript_window(all_transcript_segments, new_start_ms, new_end_ms)
                clip["transcript"] = new_txt or None
                clip["transcript_segments"] = new_segs

    start_ms = int(clip.get("start_time_ms", 0))
    end_ms = int(clip.get("end_time_ms", start_ms + int(clip.get("duration_ms", 10000))))
    duration_ms = max(1000, int(clip.get("duration_ms") or (end_ms - start_ms)))
    duration_s = duration_ms / 1000.0
    min_impact_s = min(0.5, duration_s * 0.5)
    max_impact_s = max(min_impact_s, duration_s - 0.5)

    impact_s: Optional[float] = None
    raw_impact = llm.get("impact_offset_s")
    if raw_impact is not None and not isinstance(raw_impact, bool):
        try:
            parsed_impact = float(raw_impact)
            if parsed_impact == parsed_impact and abs(parsed_impact) != float("inf"):
                impact_s = max(min_impact_s, min(max_impact_s, parsed_impact))
        except (TypeError, ValueError):
            pass

    if impact_s is None:
        existing_ms = clip.get("impact_offset_ms")
        if isinstance(existing_ms, (int, float)) and not isinstance(existing_ms, bool):
            impact_s = max(min_impact_s, min(max_impact_s, float(existing_ms) / 1000.0))
        elif clip.get("timestamp_ms") is not None:
            rel_s = (int(clip["timestamp_ms"]) - start_ms) / 1000.0
            impact_s = max(min_impact_s, min(max_impact_s, rel_s))
        else:
            impact_s = max(min_impact_s, min(max_impact_s, duration_s * 0.5))

    impact_offset_ms = int(round(impact_s * 1000.0))
    clip["impact_offset_ms"] = impact_offset_ms

    raw_role = str(llm.get("montage_role") or clip.get("montage_role") or "").lower().strip()
    if raw_role in _VALID_MONTAGE_ROLES:
        montage_role = raw_role
    else:
        montage_role = "beat_drop" if (blended_moods["montage"] >= 72 or fmt_rec == "montage") else "rapid_cut"
    clip["montage_role"] = montage_role

    raw_plan = llm.get("edit_plan")
    edit_plan = raw_plan if isinstance(raw_plan, dict) else {}
    raw_sfx = str(edit_plan.get("sfx_cue") or "none").lower().strip()
    normalized_plan = {
        "captions_on": bool(edit_plan.get("captions_on", bool(clip.get("transcript")))),
        "caption_style": str(edit_plan.get("caption_style") or "bold") if str(edit_plan.get("caption_style") or "bold") in ("bold", "bar", "karaoke", "hormozi") else "bold",
        "transition": str(edit_plan.get("transition") or "fade") if str(edit_plan.get("transition") or "fade") in ("cut", "fade", "zoom", "glitch", "wipe") else "fade",
        "zoom_peak": bool(edit_plan.get("zoom_peak", True)),
        "vertical_crop": bool(edit_plan.get("vertical_crop", False)),
        "voice_mod": str(edit_plan.get("voice_mod") or "none") if str(edit_plan.get("voice_mod") or "none") in ("none", "deep", "chipmunk", "echo", "reverb", "slowmo") else "none",
        "meme_text": _clean_short_optional(edit_plan.get("meme_text"), max_len=24, max_words=3),
        "meme_sticker_query": _clean_short_optional(edit_plan.get("meme_sticker_query"), max_len=36, max_words=5),
        "sfx_cue": raw_sfx if raw_sfx in _VALID_SFX_CUES else "none",
    }
    clip["edit_plan"] = normalized_plan

    def _parse_tier(val: object, fallback: int = 1) -> int:
        if val is None or isinstance(val, bool):
            return fallback
        try:
            n = int(round(float(val)))  # type: ignore[arg-type]
            return max(0, min(3, n))
        except (TypeError, ValueError):
            return fallback

    rubric_scores = {
        "player_is_actor": bool(llm.get("player_is_actor", True)),
        "is_player_dead_or_spectating": bool(llm.get("is_player_dead_or_spectating", False)),
        "action_tier": _parse_tier(llm.get("action_tier"), fallback=max(0, min(3, int(round(llm_moods["skill"] / 33.3))))),
        "humor_tier": _parse_tier(llm.get("humor_tier"), fallback=max(0, min(3, int(round(llm_moods["funny"] / 33.3))))),
        "clutch_tier": _parse_tier(llm.get("clutch_tier"), fallback=max(0, min(3, int(round(llm_moods["montage"] / 33.3))))),
        "narrative_completeness": _parse_tier(llm.get("narrative_completeness"), fallback=1),
    }
    clip["rubric_scores"] = rubric_scores

    mood_fit_raw = llm.get("mood_fit")
    mood_fit = mood_fit_raw if isinstance(mood_fit_raw, dict) else {}
    raw_tel = clip.get("telemetry_events")
    medal_events = [
        ev for ev in raw_tel
        if isinstance(ev, dict) and (
            str(ev.get("source") or "").lower() == "medal"
            or str(ev.get("event_type") or "").lower() == "medal_bookmark"
        )
    ] if isinstance(raw_tel, list) else []
    rationale_obj: dict = {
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
        "impact_offset_ms": impact_offset_ms,
        "montage_role": montage_role,
        "chain_with_next": clip["chain_with_next"],
        "edit_plan": normalized_plan,
        "rubric_scores": rubric_scores,
        "ocr_text": str(clip.get("ocr_text") or "").strip(),
        "ocr_flags": clip.get("ocr_flags") if isinstance(clip.get("ocr_flags"), dict) else None,
        "medal_events": medal_events,
        "llm_model": model_name,
        "skill_name": skill_name or "Default Gaming",
        "llm_prompt": sent_prompt,
        "llm_raw_output": raw_output,
    }
    if isinstance(clip.get("visual_state"), dict):
        rationale_obj["visual_state"] = clip["visual_state"]
    if isinstance(clip.get("hook_audit"), dict) and clip["hook_audit"].get("ok"):
        rationale_obj["hook_audit"] = clip["hook_audit"]
    if isinstance(clip.get("prosody"), dict):
        rationale_obj["prosody"] = clip["prosody"]
    if isinstance(clip.get("feature_attributions"), dict):
        rationale_obj["feature_attributions"] = clip["feature_attributions"]
    if isinstance(viral_benchmark, dict) and viral_benchmark:
        viral_fit = compute_viral_fit_score(clip, viral_benchmark)
        clip["viral_fit"] = viral_fit
        rationale_obj["viral_fit"] = viral_fit
    clip["rationale"] = json.dumps(rationale_obj)


def _attach_ranker_prediction(clip: dict, ranker: object, game_id: Optional[str]) -> Optional[float]:
    """Run PersonalizedClipRanker on clip, attach calibrated fields + rationale feature_attributions."""
    if ranker is None or not getattr(ranker, "is_fitted_", False):
        return None
    try:
        pred = ranker.predict_clip(clip, game_id=game_id)  # type: ignore[attr-defined]
        clip["calibrated_score"] = pred["calibrated_score"]
        clip["approve_prob"] = pred["approve_prob"]
        clip["uncertainty_score"] = pred["uncertainty_score"]
        clip["is_borderline"] = pred["is_borderline"]
        clip["feature_attributions"] = pred["feature_attributions"]
        raw_rat = clip.get("rationale")
        if isinstance(raw_rat, str) and raw_rat.strip():
            try:
                rat_obj = json.loads(raw_rat)
                if isinstance(rat_obj, dict):
                    rat_obj["feature_attributions"] = pred["feature_attributions"]
                    rat_obj["calibrated_score"] = pred["calibrated_score"]
                    rat_obj["approve_prob"] = pred["approve_prob"]
                    rat_obj["uncertainty_score"] = pred["uncertainty_score"]
                    clip["rationale"] = json.dumps(rat_obj)
            except Exception:
                pass
        return float(pred["approve_prob"])
    except Exception:
        return None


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
    batch_size: int = 4,
    game_skill: Optional[dict] = None,
    viral_benchmark: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
    video_path: Optional[str] = None,
    vision_model: Optional[str] = None,
    transcript_segments: Optional[list[dict]] = None,
    ranker: Optional[object] = None,
    borderline_only_vision: bool = False,
) -> tuple[list[dict], bool]:
    """Enrich merged clips with calibrated Qwen3 (and selective borderline Vision-LLM) scores.

    Serializes GPU access via gpu_gate so Whisper is evicted before Ollama loads (no VRAM paging).
    """
    from .gpu_gate import acquire_gpu_stage

    if not clips:
        return clips, False

    if not preferred_model or str(preferred_model).strip().lower() in ("auto", "default"):
        preferred_model = resolve_local_ollama_model(ollama_url, "auto") or "qwen3:8b"
    model_name = _check_ollama_model(ollama_url, preferred_model)
    if not model_name:
        if progress_cb:
            progress_cb(1.0, "Scored clips with multi-signal engine (Ollama offline)")
        return clips, False

    active_vision_model: Optional[str] = None
    if vision_model and str(vision_model).strip().lower() not in ("none", "off", "false", "disabled") and video_path:
        active_vision_model = _detect_vision_model(ollama_url, vision_model)

    game_label = (
        (game_skill.get("game_name") if isinstance(game_skill, dict) else None)
        or _GAME_DISPLAY_NAMES.get((game_id or "").lower(), game_id or "Gaming")
    )
    feedback_block = _format_feedback_block(feedback_context)
    scored_count = 0
    total = len(clips)
    # Run fast batched Tier-1 text scoring first; escalate only borderline clips to Vision-LLM
    effective_batch = (
        1 if (active_vision_model and not borderline_only_vision) else max(1, min(6, batch_size))
    )

    extra_kwargs: dict = {}
    if game_skill is not None:
        extra_kwargs["game_skill"] = game_skill
    if viral_benchmark is not None:
        extra_kwargs["viral_benchmark"] = viral_benchmark
    if telemetry_events is not None:
        extra_kwargs["telemetry_events"] = telemetry_events

    wait_cb = (lambda msg: progress_cb(0.0, msg)) if progress_cb else None
    with acquire_gpu_stage("ollama", ollama_url=ollama_url, cancel_event=cancel_event, wait_cb=wait_cb):
        try:
            pos = 0
            while pos < total:
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Cancelled by user")

                batch = clips[pos:pos + effective_batch]
                end_num = pos + len(batch)
                display_model = (
                    active_vision_model
                    if (active_vision_model and not borderline_only_vision)
                    else model_name
                )
                if progress_cb:
                    label = (
                        f"Scoring clips {pos + 1}-{end_num} / {total} with {display_model}..."
                        if len(batch) > 1
                        else f"Scoring clip {pos + 1} / {total} with {display_model}..."
                    )
                    progress_cb((pos / max(1, total)) * (0.85 if active_vision_model else 1.0), label)

                batch_results: dict[int, dict] = {}
                batch_prompt = ""
                batch_raw = ""

                if len(batch) > 1:
                    try:
                        call_timeout = 140 if pos == 0 else 100
                        batch_results, batch_prompt, batch_raw = _score_batch_clips_ollama(
                            ollama_url, model_name, batch, game_label, feedback_block,
                            skill_name=skill_name, skill_prompt=skill_prompt,
                            timeout_s=call_timeout, cancel_event=cancel_event,
                            **extra_kwargs,
                        )
                    except InterruptedError:
                        raise
                    except Exception:
                        batch_results = {}

                for local_idx, clip in enumerate(batch):
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Cancelled by user")

                    llm = batch_results.get(local_idx)
                    if llm is not None:
                        _apply_llm_result_to_clip(
                            clip,
                            llm,
                            model_name,
                            skill_name,
                            batch_prompt,
                            json.dumps(llm),
                            all_transcript_segments=transcript_segments,
                            viral_benchmark=viral_benchmark,
                        )
                        scored_count += 1
                        continue

                    # Non-gated Vision-LLM path (only if caller explicitly disables borderline gating)
                    if active_vision_model and video_path and not borderline_only_vision:
                        try:
                            keyframes = _extract_clip_keyframes_b64(
                                video_path,
                                int(clip.get("start_time_ms", 0)),
                                int(clip.get("timestamp_ms", clip.get("start_time_ms", 0))),
                                int(clip.get("end_time_ms", clip.get("start_time_ms", 0) + 10000)),
                            )
                            if keyframes:
                                v_llm, v_prompt, v_raw = _score_single_clip_ollama(
                                    ollama_url,
                                    active_vision_model,
                                    clip,
                                    game_label,
                                    feedback_block,
                                    skill_name=skill_name,
                                    skill_prompt=skill_prompt,
                                    timeout_s=95 if (pos + local_idx) == 0 else 60,
                                    cancel_event=cancel_event,
                                    images_b64=keyframes,
                                    **extra_kwargs,
                                )
                                if v_llm:
                                    _apply_llm_result_to_clip(
                                        clip,
                                        v_llm,
                                        active_vision_model,
                                        skill_name,
                                        v_prompt,
                                        v_raw,
                                        all_transcript_segments=transcript_segments,
                                        viral_benchmark=viral_benchmark,
                                    )
                                    scored_count += 1
                                    continue
                        except InterruptedError:
                            raise
                        except Exception:
                            pass

                    # Single-clip text path (1-clip batches, batch fallback, or vision fallback)
                    try:
                        call_timeout = 95 if (pos + local_idx) == 0 else 45
                        try:
                            single_llm, sent_prompt, raw_output = _score_single_clip_ollama(
                                ollama_url, model_name, clip, game_label, feedback_block,
                                skill_name=skill_name, skill_prompt=skill_prompt,
                                timeout_s=call_timeout, cancel_event=cancel_event,
                                **extra_kwargs,
                            )
                        except InterruptedError:
                            raise
                        except Exception:
                            if cancel_event and cancel_event.is_set():
                                raise InterruptedError("Cancelled by user")
                            single_llm, sent_prompt, raw_output = _score_single_clip_ollama(
                                ollama_url, model_name, clip, game_label, feedback_block,
                                skill_name=skill_name, skill_prompt=skill_prompt,
                                timeout_s=60, cancel_event=cancel_event,
                                **extra_kwargs,
                            )
                        if single_llm:
                            _apply_llm_result_to_clip(
                                clip,
                                single_llm,
                                model_name,
                                skill_name,
                                sent_prompt,
                                raw_output,
                                all_transcript_segments=transcript_segments,
                                viral_benchmark=viral_benchmark,
                            )
                            scored_count += 1
                    except InterruptedError:
                        raise
                    except Exception:
                        continue

                pos += len(batch)

            # Attach calibrated ranker predictions (if trained ranker provided)
            for clip in clips:
                _attach_ranker_prediction(clip, ranker, game_id)

            # Tier-2 Selective Vision-LLM tie-breaker: strictly borderline clips (0.38 <= P(approve) <= 0.62)
            if active_vision_model and video_path and borderline_only_vision:
                borderline_clips: list[dict] = []
                for clip in clips:
                    prob = clip.get("approve_prob")
                    if prob is None:
                        prob = float(clip.get("composite_score", 50.0)) / 100.0
                    if 0.38 <= float(prob) <= 0.62:
                        borderline_clips.append(clip)

                for b_idx, clip in enumerate(borderline_clips):
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Cancelled by user")
                    if progress_cb:
                        progress_cb(
                            0.85 + (b_idx / max(1, len(borderline_clips))) * 0.14,
                            f"Vision tie-breaker {b_idx + 1} / {len(borderline_clips)} ({active_vision_model})...",
                        )
                    try:
                        keyframes = _extract_clip_keyframes_b64(
                            video_path,
                            int(clip.get("start_time_ms", 0)),
                            int(clip.get("timestamp_ms", clip.get("start_time_ms", 0))),
                            int(clip.get("end_time_ms", clip.get("start_time_ms", 0) + 10000)),
                        )
                        if not keyframes:
                            continue
                        v_llm, v_prompt, v_raw = _score_single_clip_ollama(
                            ollama_url,
                            active_vision_model,
                            clip,
                            game_label,
                            feedback_block,
                            skill_name=skill_name,
                            skill_prompt=skill_prompt,
                            timeout_s=95 if b_idx == 0 else 60,
                            cancel_event=cancel_event,
                            images_b64=keyframes,
                            **extra_kwargs,
                        )
                        if v_llm:
                            _apply_llm_result_to_clip(
                                clip,
                                v_llm,
                                active_vision_model,
                                skill_name,
                                v_prompt,
                                v_raw,
                                all_transcript_segments=transcript_segments,
                                viral_benchmark=viral_benchmark,
                            )
                            _attach_ranker_prediction(clip, ranker, game_id)
                            clip["vision_escalated"] = True
                    except InterruptedError:
                        raise
                    except Exception:
                        continue
        finally:
            if unload_on_exit:
                unload_ollama_model(ollama_url, model_name)
                if active_vision_model and active_vision_model != model_name:
                    unload_ollama_model(ollama_url, active_vision_model)

    clips.sort(
        key=lambda c: (
            c.get("calibrated_score") if c.get("calibrated_score") is not None else c.get("composite_score", 0.0),
            c.get("confidence", 0.0),
        ),
        reverse=True,
    )
    if progress_cb:
        final_model = active_vision_model or model_name
        progress_cb(1.0, f"Scored {scored_count} / {total} clips with {final_model}")
    return clips, scored_count > 0


# ---------------------------------------------------------------------------
# AI provider routing: "local" (Ollama) | "gemini" (Gemini API) | "hybrid"
# ---------------------------------------------------------------------------

AI_PROVIDERS: tuple[str, ...] = ("local", "gemini", "hybrid")
_LEGACY_DEFAULT_LOCAL_MODELS: frozenset[str] = frozenset({"qwen3:8b"})
_AI_PROVIDER_ALIASES: dict[str, str] = {
    "local": "local",
    "ollama": "local",
    "offline": "local",
    "gemini": "gemini",
    "cloud": "gemini",
    "google": "gemini",
    "hybrid": "hybrid",
    "local+gemini": "hybrid",
}


def normalize_ai_provider(ai_provider: Optional[str]) -> str:
    """Normalize a user/settings ai_provider value to "local" | "gemini" | "hybrid" (default "local")."""
    return _AI_PROVIDER_ALIASES.get(str(ai_provider or "").strip().lower(), "local")


def resolve_local_ollama_model(
    ollama_url: Optional[str],
    preferred_model: Optional[str] = "auto",
    auto_upgrade: bool = True,
) -> Optional[str]:
    """Resolve the local Ollama scoring model.

    "auto"/"" (and the legacy hard-coded default "qwen3:8b" when ``auto_upgrade``) resolve to the best
    installed VRAM-safe model (qwen3.5:9b > qwen3:8b > qwen2.5:7b). Explicit other choices are kept.
    Returns None only for "auto" when Ollama is unreachable / has no suitable model.
    """
    pref = str(preferred_model or "").strip()
    is_auto = pref.lower() in ("", "auto", "default")
    if is_auto or (auto_upgrade and pref.lower() in _LEGACY_DEFAULT_LOCAL_MODELS):
        try:
            from .gemini_scorer import detect_best_local_ollama_model

            best = detect_best_local_ollama_model(ollama_url)
        except Exception:
            best = ""
        if best:
            return best
        return None if is_auto else pref
    return pref


def select_hybrid_rerank_candidates(
    clips: list[dict],
    top_k: int = 5,
    max_rerank: int = 8,
    borderline_low: float = 0.38,
    borderline_high: float = 0.62,
) -> list[dict]:
    """Pick the top-K clips plus borderline clips (uncertain P(approve) / 50-71 tier) for Gemini rerank."""
    if not clips or max_rerank <= 0:
        return []

    def _score(c: dict) -> float:
        val = c.get("calibrated_score")
        if val is None:
            val = c.get("composite_score", 0.0)
        try:
            return float(val)
        except (TypeError, ValueError):
            return 0.0

    def _is_borderline(c: dict) -> bool:
        prob = c.get("approve_prob")
        if prob is not None:
            try:
                return borderline_low <= float(prob) <= borderline_high
            except (TypeError, ValueError):
                pass
        if c.get("is_borderline") is True:
            return True
        return 50.0 <= _score(c) < 72.0

    ranked = sorted(clips, key=_score, reverse=True)
    chosen: list[dict] = []
    seen: set[int] = set()
    for c in ranked[:max(0, top_k)]:
        if len(chosen) >= max_rerank:
            break
        chosen.append(c)
        seen.add(id(c))
    for c in ranked:
        if len(chosen) >= max_rerank:
            break
        if id(c) not in seen and _is_borderline(c):
            chosen.append(c)
            seen.add(id(c))
    return chosen


def _sort_clips_by_score(clips: list[dict]) -> None:
    clips.sort(
        key=lambda c: (
            c.get("calibrated_score") if c.get("calibrated_score") is not None else c.get("composite_score", 0.0),
            c.get("confidence", 0.0),
        ),
        reverse=True,
    )


def score_clips_with_provider(
    clips: list[dict],
    game_id: Optional[str] = None,
    ollama_url: Optional[str] = "http://localhost:11434",
    preferred_model: Optional[str] = "auto",
    feedback_context: Optional[dict] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
    unload_on_exit: bool = True,
    batch_size: int = 4,
    game_skill: Optional[dict] = None,
    viral_benchmark: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
    video_path: Optional[str] = None,
    vision_model: Optional[str] = None,
    transcript_segments: Optional[list[dict]] = None,
    ranker: Optional[object] = None,
    borderline_only_vision: bool = False,
    *,
    ai_provider: Optional[str] = "local",
    gemini_api_key: Optional[str] = None,
    gemini_model: str = "gemini-helium",
    use_decision_model: bool = False,
    hybrid_top_k: int = 5,
    hybrid_max_rerank: int = 8,
    auto_upgrade_local_model: bool = True,
    gemini_transport: str = "auto",
) -> tuple[list[dict], bool]:
    """Drop-in superset of ``score_clips_with_ollama`` (same positional args) routing by ``ai_provider``.

    - "local":  Ollama only (auto-resolving qwen3.5:9b > qwen3:8b > qwen2.5:7b when installed).
    - "gemini": Gemini API for every clip; falls back to local Ollama if no key / all calls fail.
    - "hybrid": fast local scoring, then Gemini rerank of top-K + borderline clips (<= hybrid_max_rerank).
    """
    import os

    provider = normalize_ai_provider(ai_provider)
    if not clips:
        return clips, False

    gemini_key = str(gemini_api_key or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()

    def _scaled_cb(lo: float, hi: float) -> Optional[Callable[[float, str], None]]:
        if not progress_cb:
            return None
        return lambda f, msg: progress_cb(lo + max(0.0, min(1.0, float(f))) * (hi - lo), msg)

    def _run_local(cb: Optional[Callable[[float, str], None]]) -> tuple[list[dict], bool]:
        if ollama_url is None:
            return clips, False
        local_model = resolve_local_ollama_model(
            ollama_url, preferred_model, auto_upgrade=auto_upgrade_local_model,
        ) or (preferred_model if str(preferred_model or "").strip().lower() not in ("", "auto", "default") else "qwen3:8b")
        return score_clips_with_ollama(
            clips, game_id, ollama_url, local_model, feedback_context, cb, cancel_event,
            skill_name, skill_prompt, unload_on_exit, batch_size,
            game_skill=game_skill, viral_benchmark=viral_benchmark, telemetry_events=telemetry_events,
            video_path=video_path, vision_model=vision_model, transcript_segments=transcript_segments,
            ranker=ranker, borderline_only_vision=borderline_only_vision,
        )

    def _run_gemini(targets: list[dict], cb: Optional[Callable[[float, str], None]], sort_results: bool) -> bool:
        from .gemini_scorer import score_clips_with_gemini

        _, used = score_clips_with_gemini(
            targets, game_id, gemini_key, gemini_model, game_skill, video_path, use_decision_model,
            feedback_context=feedback_context, skill_name=skill_name, skill_prompt=skill_prompt,
            viral_benchmark=viral_benchmark, telemetry_events=telemetry_events,
            transcript_segments=transcript_segments, ranker=ranker, progress_cb=cb,
            cancel_event=cancel_event, transport=gemini_transport, sort_results=sort_results,
        )
        return used

    if provider == "local":
        out, used = _run_local(progress_cb)
        for c in out:
            c.setdefault("ai_provider", "local")
        return out, used

    if provider == "gemini":
        if gemini_key:
            used_g = _run_gemini(clips, progress_cb, sort_results=True)
            if used_g:
                for c in clips:
                    c["ai_provider"] = "gemini"
                return clips, True
        out, used = _run_local(progress_cb)
        for c in out:
            c.setdefault("ai_provider", "local")
        return out, used

    # hybrid
    _, used_local = _run_local(_scaled_cb(0.0, 0.8) if gemini_key else progress_cb)
    for c in clips:
        c["ai_provider"] = "local" if used_local else c.get("ai_provider", "heuristic")
    if not gemini_key:
        return clips, used_local
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    candidates = select_hybrid_rerank_candidates(clips, top_k=hybrid_top_k, max_rerank=hybrid_max_rerank)
    used_g = False
    if candidates:
        used_g = _run_gemini(candidates, _scaled_cb(0.8, 1.0), sort_results=False)
        for c in candidates:
            if c.get("gemini_score") is not None or c.get("gemini_decision") is not None:
                c["gemini_reranked"] = True
                c["ai_provider"] = "hybrid"
    _sort_clips_by_score(clips)
    if progress_cb:
        n_rr = sum(1 for c in clips if c.get("gemini_reranked"))
        progress_cb(1.0, f"Hybrid scoring complete ({n_rr} clips reranked with Gemini)")
    return clips, bool(used_local or used_g)


def _collect_proofread_vocab(
    game_skill: Optional[dict] = None,
    custom_glossary: Optional[str] = None,
) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()

    def _add(raw: object) -> None:
        txt = " ".join(str(raw or "").strip().strip("\"'").split())
        if not txt:
            return
        low = txt.lower()
        if low not in seen:
            seen.add(low)
            terms.append(txt)

    if custom_glossary and str(custom_glossary).strip():
        import re
        for part in re.split(r"[,;\n|]+", str(custom_glossary)):
            _add(part)

    if isinstance(game_skill, dict):
        for key in ("kill_keywords", "fail_keywords", "hype_keywords"):
            raw_list = game_skill.get(key)
            if isinstance(raw_list, (list, tuple)):
                for item in raw_list[:12]:
                    _add(item)

    return terms[:40]


def _is_valid_proofread_rewrite(orig_text: str, new_text: str) -> bool:
    if not new_text or "\n" in new_text or "\r" in new_text:
        return False
    orig_len = len(orig_text)
    new_len = len(new_text)
    if orig_len == 0:
        return False
    max_len = max(12, int(orig_len * 2.5))
    if new_len > max_len:
        return False
    if orig_len >= 10 and new_len < int(orig_len * 0.3):
        return False
    return True


def proofread_caption_segments(
    segments: list[dict],
    game_label: str,
    ollama_url: str,
    model_name: str = "qwen3:8b",
    game_skill: Optional[dict] = None,
    custom_glossary: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> list[dict]:
    """Proofread Whisper caption lines via local Ollama while strictly locking timestamps and speakers.

    Fixes only misheard gaming slang, homophones, and punctuation/capitalization. Never adds,
    removes, merges, or alters `start`, `end`, or `speaker_id`. Falls back cleanly on errors.
    """
    if not segments:
        return []

    out = [dict(seg) if isinstance(seg, dict) else seg for seg in segments]
    if not ollama_url:
        return out

    resolved_model = _check_ollama_model(ollama_url, model_name)
    if not resolved_model:
        return out

    from .gpu_gate import acquire_gpu_stage

    base = ollama_url.rstrip("/")
    clean_game = str(game_label or "Gaming").strip() or "Gaming"
    vocab = _collect_proofread_vocab(game_skill=game_skill, custom_glossary=custom_glossary)
    vocab_line = f"\nDomain glossary / terms to prefer: {', '.join(vocab)}\n" if vocab else "\n"

    sys_prompt = (
        f"You are a strict timestamp-locked gaming caption proofreader for {clean_game}.\n"
        "RULES:\n"
        "- Fix ONLY misheard gaming slang, homophones, game/character/item/map names, and punctuation/capitalization.\n"
        "- NEVER add, remove, merge, split, or fabricate lines.\n"
        "- NEVER invent extra words, commentary, or explanations.\n"
        "- Keep every line index `i` identical to the input.\n"
        "- If a line is already accurate, return it unchanged.\n"
        f"{vocab_line}"
        'Respond ONLY with valid JSON: {"lines": [{"i": 0, "text": "..."}]}'
    )

    chunk_size = 35
    try:
        with acquire_gpu_stage("ollama", ollama_url=ollama_url, cancel_event=cancel_event):
            for start_idx in range(0, len(out), chunk_size):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Cancelled by user")

                chunk = out[start_idx:start_idx + chunk_size]
                numbered: list[dict] = []
                idx_to_global: dict[int, int] = {}
                for local_i, seg in enumerate(chunk):
                    if not isinstance(seg, dict):
                        continue
                    orig_txt = str(seg.get("text") or "").strip()
                    if not orig_txt:
                        continue
                    numbered.append({"i": local_i, "text": orig_txt})
                    idx_to_global[local_i] = start_idx + local_i

                if not numbered:
                    continue

                user_prompt = (
                    "Proofread these caption lines without changing line count or indices:\n"
                    + json.dumps({"lines": numbered}, ensure_ascii=False)
                )
                payload = json.dumps({
                    "model": resolved_model,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "stream": False,
                    "think": False,
                    "format": "json",
                    "keep_alive": "2m",
                    "options": {
                        "num_ctx": 4096,
                        "temperature": 0.1,
                        "num_predict": min(2048, max(256, 64 * len(numbered))),
                    },
                }).encode("utf-8")

                req = urllib.request.Request(
                    f"{base}/api/chat",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    body = _urlopen_cancellable(req, timeout_s=35, cancel_event=cancel_event)
                    raw = json.loads(body.decode("utf-8"))
                    content = raw.get("message", {}).get("content", "")
                    if not content:
                        continue
                    parsed = json.loads(content)
                except InterruptedError:
                    raise
                except Exception:
                    continue

                lines = parsed.get("lines") if isinstance(parsed, dict) else None
                if not isinstance(lines, list):
                    continue

                seen_local: set[int] = set()
                for item in lines:
                    if not isinstance(item, dict):
                        continue
                    raw_i = item.get("i")
                    if isinstance(raw_i, bool) or raw_i is None:
                        continue
                    try:
                        local_i = int(raw_i)
                    except (TypeError, ValueError):
                        continue
                    if local_i not in idx_to_global or local_i in seen_local:
                        continue
                    seen_local.add(local_i)

                    global_i = idx_to_global[local_i]
                    orig_txt = str(out[global_i].get("text") or "").strip()
                    new_txt = str(item.get("text") or "").strip()
                    if _is_valid_proofread_rewrite(orig_txt, new_txt):
                        out[global_i]["text"] = new_txt
    except InterruptedError:
        raise
    except Exception:
        return out

    return out


def suggest_review_note(
    clip: dict,
    verdict: str = "reject",
    ollama_url: Optional[str] = None,
    ollama_model: str = "qwen3:8b",
) -> dict:
    """Return instant contextual 1-click chips and a crisp 1-sentence approve/reject review note.

    Uses local Ollama (num_ctx=2048, timeout_s=12, think=False, format='json') when reachable to refine
    the 1-sentence note; otherwise falls back instantaneously to a deterministic signal-grounded note.
    """
    c = clip if isinstance(clip, dict) else {}
    raw_v = str(verdict or "reject").strip().lower()
    clean_verdict = "approve" if raw_v in ("approve", "approved", "keep", "up", "like") else "reject"

    visual_state = c.get("visual_state") if isinstance(c.get("visual_state"), dict) else {}
    ocr_flags = c.get("ocr_flags") if isinstance(c.get("ocr_flags"), dict) else {}
    prosody = c.get("prosody") if isinstance(c.get("prosody"), dict) else {}
    transcript = str(c.get("transcript") or "").strip()
    transcript_low = transcript.lower()

    is_death = bool(visual_state.get("is_death_screen")) or float(visual_state.get("gray_death_ratio") or 0.0) >= 0.45
    is_lobby = float(visual_state.get("static_lobby_ratio") or 0.0) >= 0.50 or any(
        bool(ocr_flags.get(k)) for k in ("is_lobby", "is_menu", "is_loading")
    )
    center_motion = float(visual_state.get("center_motion_score") or 0.0)
    excitement = float(prosody.get("excitement_score") or 0.0)
    laughter = float(prosody.get("laughter_prob") or 0.0)

    has_kill_ocr = any(
        bool(ocr_flags.get(k))
        for k in ("kill", "kill_feed", "has_kill_feed", "victory", "clutch", "ace", "multikill", "headshot", "objective")
    )
    has_clutch_words = any(
        w in transcript_low
        for w in ("clutch", "ace", "pentakill", "baron", "insane", "headshot", "1v", "one tap", "lets go", "let's go", "no way")
    )

    dur_ms = c.get("duration_ms")
    if dur_ms is None:
        s_ms = int(c.get("start_time_ms", 0) or 0)
        e_ms = int(c.get("end_time_ms", s_ms + 15000) or (s_ms + 15000))
        dur_ms = max(1000, e_ms - s_ms)
    duration_s = max(0.5, float(dur_ms) / 1000.0)

    chips: list[str] = []

    def _add_chip(tag: str) -> None:
        if tag not in chips and len(chips) < 5:
            chips.append(tag)

    if clean_verdict == "reject":
        if is_death:
            _add_chip("Death screen")
            _add_chip("No active combat")
        if is_lobby:
            _add_chip("Lobby / menu")
        if len(transcript) < 12:
            _add_chip("Dead air / no comms")
        if excitement < 0.30 and center_motion < 0.25:
            _add_chip("Low action")
        if duration_s > 45.0:
            _add_chip("Too long / slow pacing")
        elif duration_s < 6.0:
            _add_chip("Cut off / too short")
        for fallback_tag in ("Routine play", "Weak payoff", "Not standalone"):
            if len(chips) >= 3:
                break
            _add_chip(fallback_tag)

        if is_death:
            suggested_note = "Gray death screen with no active combat — skip"
        elif is_lobby:
            suggested_note = "Static lobby or menu screen with no gameplay action — skip"
        elif len(transcript) < 12 and center_motion < 0.25:
            suggested_note = "Quiet moment with minimal gameplay action or vocal reaction — skip"
        elif duration_s > 45.0:
            suggested_note = "Clip runs too long without a tight standalone payoff — trim or skip"
        else:
            suggested_note = "Routine gameplay moment without a clear standalone hook or payoff — skip"
    else:
        if excitement >= 0.60:
            _add_chip("High hype reaction")
        if laughter >= 0.45:
            _add_chip("Funny banter")
        if has_kill_ocr:
            _add_chip("Verified HUD kill")
        if has_clutch_words:
            _add_chip("Clutch play")
        if center_motion >= 0.45:
            _add_chip("High action")
        if 8.0 <= duration_s <= 35.0:
            _add_chip("Clean pacing")
        for fallback_tag in ("Strong standalone", "Great comms", "Montage material"):
            if len(chips) >= 3:
                break
            _add_chip(fallback_tag)

        if excitement >= 0.60 and (has_clutch_words or has_kill_ocr):
            suggested_note = "High vocal excitement during clutch play — strong standalone clip"
        elif excitement >= 0.60:
            suggested_note = "High vocal excitement and clear reaction — strong standalone clip"
        elif laughter >= 0.45:
            suggested_note = "Genuine laughter and entertaining comms — strong shareable clip"
        elif has_kill_ocr:
            suggested_note = "Verified HUD kill payoff with clean pacing — approve for highlight reel"
        else:
            suggested_note = "Strong gameplay highlight with clear entertainment value — approve"

    source = "deterministic"
    if ollama_url and str(ollama_url).strip():
        resolved_model = _check_ollama_model(str(ollama_url), ollama_model)
        if resolved_model:
            base = str(ollama_url).rstrip("/")
            sys_prompt = (
                "You write one crisp, specific review note sentence (max 120 chars) for a gaming clip reviewer.\n"
                "Ground the sentence strictly in the clip signals provided. No fluff or filler.\n"
                'Respond ONLY with valid JSON: {"suggested_note": "..."}'
            )
            user_prompt = (
                f"Verdict: {clean_verdict}\n"
                f"Contextual tags: {', '.join(chips)}\n"
                f"{_format_clip_spec(c)}\n"
                f"Draft note: {suggested_note}"
            )
            payload = json.dumps({
                "model": resolved_model,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "stream": False,
                "think": False,
                "format": "json",
                "keep_alive": "2m",
                "options": {
                    "num_ctx": 2048,
                    "temperature": 0.2,
                    "num_predict": 120,
                },
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{base}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                body = _urlopen_cancellable(req, timeout_s=12)
                raw = json.loads(body.decode("utf-8"))
                content = raw.get("message", {}).get("content", "")
                if content:
                    parsed = json.loads(content)
                    if isinstance(parsed, dict):
                        cand = " ".join(str(parsed.get("suggested_note") or "").strip().split())
                        if 6 <= len(cand) <= 200:
                            suggested_note = cand
                            source = "ollama"
            except Exception:
                pass

    return {
        "verdict": clean_verdict,
        "suggested_note": suggested_note,
        "suggested_chips": chips[:5],
        "source": source,
    }
