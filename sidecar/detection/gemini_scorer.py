"""Gemini API clip scoring (Interactions + Decisions on v1beta) and local Ollama model auto-selection.

Transport strategy:
- Prefer the current ``google-genai`` SDK (``from google import genai``) with
  ``client.interactions.create(...)`` for generative scoring and
  ``client.decisions.create(model="gemini-decision-2", ...)`` for calibrated virality.
- Fall back to plain REST (``urllib.request``) against
  ``https://generativelanguage.googleapis.com/v1beta/{interactions,decisions}`` when the SDK
  is not installed (CI / slim sidecar builds).

Supported models: ``gemini-helium`` (fast default), ``gemini-4-neon`` (frontier multimodal),
``gemini-decision-2`` (calibrated ``[0, 1]`` decisions). Deprecated model ids
(``gemini-2.5-*``, ``gemini-2.0-*``, ``gemini-1.5-*``, ``gemini-4-argon``) are substituted with
``gemini-helium``.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

GEMINI_DEFAULT_MODEL = "gemini-helium"
GEMINI_FRONTIER_MODEL = "gemini-4-neon"
GEMINI_DECISION_MODEL = "gemini-decision-2"
SUPPORTED_GEMINI_MODELS: tuple[str, ...] = (
    GEMINI_DEFAULT_MODEL,
    GEMINI_FRONTIER_MODEL,
    GEMINI_DECISION_MODEL,
)
_DEPRECATED_MODEL_PREFIXES: tuple[str, ...] = (
    "gemini-2.5",
    "gemini-2.0",
    "gemini-1.5",
    "gemini-1.0",
    "gemini-pro",
    "gemini-4-argon",
)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_API_REVISION = "2026-05-20"

DEFAULT_OLLAMA_URL = "http://localhost:11434"
LOCAL_MODEL_PREFERENCE: tuple[str, ...] = ("qwen3.5:9b", "qwen3:8b", "qwen2.5:7b")
# Models above this size spill out of VRAM on 12 GB GPUs once KV cache + Whisper residue are counted.
MAX_LOCAL_MODEL_BYTES = 10 * 1024 ** 3
_NON_CHAT_MODEL_MARKERS: tuple[str, ...] = ("embed", "vl", "vision", "llava", "minicpm-v", "whisper", "rerank")

_VALID_FORMATS: tuple[str, ...] = ("standalone", "montage", "compilation", "skip")
_SFX_IDS: tuple[str, ...] = (
    "none",
    "vine_boom",
    "airhorn",
    "sad_violin",
    "bruh",
    "mlg_hitmarker",
    "ding",
    "riser_drop",
    "whoosh_cut",
    "airhorn_burst",
    "record_scratch",
    "hitmarker_click",
    "bruh_bass",
    "victory_chime",
)
# Map meme-studio procedural SFX ids onto the legacy edit_plan.sfx_cue vocabulary.
_SFX_TO_EDIT_PLAN_CUE: dict[str, str] = {
    "vine_boom": "vine_boom",
    "airhorn": "airhorn",
    "airhorn_burst": "airhorn",
    "sad_violin": "sad_violin",
    "bruh": "bruh",
    "bruh_bass": "bruh",
    "mlg_hitmarker": "mlg_hitmarker",
    "hitmarker_click": "mlg_hitmarker",
    "ding": "ding",
    "victory_chime": "ding",
}
_MONTAGE_ROLES: tuple[str, ...] = ("opener", "beat_drop", "rapid_cut", "closer")

GEMINI_CLIP_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "description": "Overall 0-100 virality/quality score (strict, do not inflate)."},
        "title": {"type": "string", "description": "Punchy 3-7 word clip title grounded strictly in what happened."},
        "rationale": {"type": "string", "description": "1-2 honest sentences explaining the score."},
        "viral_hook": {"type": "string", "description": "Opening hook line/caption for the first 2 seconds of a short."},
        "mood_scores": {
            "type": "object",
            "properties": {
                "skill": {"type": "integer"},
                "funny": {"type": "integer"},
                "montage": {"type": "integer"},
                "viral": {"type": "integer"},
            },
            "required": ["skill", "funny", "montage", "viral"],
        },
        "format_recommendation": {"type": "string", "enum": list(_VALID_FORMATS)},
        "suggested_memes": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Up to 3 short meme template ids or 1-3 word meme captions (e.g. vine_boom, let_him_cook, COOKED).",
        },
        "suggested_sfx": {
            "type": "array",
            "items": {"type": "string", "enum": list(_SFX_IDS)},
            "description": "Up to 3 sound-effect cue ids.",
        },
        "collection_theme": {"type": "string"},
        "impact_offset_s": {"type": "number", "description": "Seconds from clip start where the main impact lands."},
        "montage_role": {"type": "string", "enum": list(_MONTAGE_ROLES)},
    },
    "required": [
        "score",
        "title",
        "rationale",
        "viral_hook",
        "mood_scores",
        "format_recommendation",
        "suggested_memes",
        "suggested_sfx",
    ],
}

_DECISION_QUALITY_LEVELS: list[str] = [
    "Skip: loading screen, menu, dead air, or filler with no payoff.",
    "Filler: weak moment that only works inside a themed compilation.",
    "Solid: clear entertainment or mechanical value, decent short.",
    "Strong: standout play, joke, or reaction that works standalone.",
    "Extraordinary: rare viral moment where gameplay, scene, and reaction all converge.",
]


class GeminiAPIError(RuntimeError):
    """Raised when the Gemini API returns an error or an unusable response."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# Model + transport helpers
# ---------------------------------------------------------------------------

def resolve_gemini_model(model: Optional[str]) -> str:
    """Normalize a Gemini model id; deprecated / empty ids are substituted with ``gemini-helium``."""
    raw = str(model or "").strip()
    if raw.startswith("models/"):
        raw = raw[len("models/"):]
    low = raw.lower()
    if not low or low in ("auto", "default"):
        return GEMINI_DEFAULT_MODEL
    if any(low.startswith(p) for p in _DEPRECATED_MODEL_PREFIXES):
        return GEMINI_DEFAULT_MODEL
    if low in ("helium", "fast"):
        return GEMINI_DEFAULT_MODEL
    if low in ("neon", "frontier"):
        return GEMINI_FRONTIER_MODEL
    if low in ("decision", "decision-2", "calibrated"):
        return GEMINI_DECISION_MODEL
    return raw


def is_decision_model(model: Optional[str]) -> bool:
    return str(model or "").strip().lower().startswith("gemini-decision")


def _load_genai() -> Any:
    """Return the ``google.genai`` module, or None when unavailable / REST is forced."""
    if os.environ.get("GAMEPILOT_GEMINI_FORCE_REST", "").strip().lower() in ("1", "true", "yes"):
        return None
    try:
        from google import genai  # type: ignore[import-not-found]

        return genai
    except Exception:
        return None


def _make_sdk_client(genai_mod: Any, api_key: str, timeout_s: int) -> Any:
    return genai_mod.Client(
        api_key=api_key,
        http_options={"api_version": "v1beta", "timeout": int(timeout_s * 1000)},
    )


def _obj_get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _to_plain(obj: Any) -> Any:
    """Best-effort conversion of SDK response objects to plain dict/list structures."""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_plain(v) for v in obj]
    for attr in ("model_dump", "to_dict", "dict"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                return _to_plain(fn())
            except Exception:
                continue
    return obj


def _rest_post(path: str, payload: dict, api_key: str, timeout_s: int,
               cancel_event: Optional[threading.Event] = None) -> dict:
    from .llm_scorer import _urlopen_cancellable

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    if path.strip("/") == "interactions":
        headers["Api-Revision"] = GEMINI_API_REVISION
    req = urllib.request.Request(
        f"{GEMINI_API_BASE}/{path.strip('/')}",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        body = _urlopen_cancellable(req, timeout_s=timeout_s, cancel_event=cancel_event)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw_err = exc.read().decode("utf-8", errors="replace")
            err_obj = json.loads(raw_err)
            detail = str((err_obj.get("error") or {}).get("message") or raw_err)[:300]
        except Exception:
            detail = str(exc)
        raise GeminiAPIError(f"Gemini API HTTP {exc.code}: {detail}", status=exc.code) from exc
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise GeminiAPIError("Gemini API returned non-JSON response") from exc
    if not isinstance(data, dict):
        raise GeminiAPIError("Gemini API returned unexpected payload")
    if isinstance(data.get("error"), dict):
        raise GeminiAPIError(str(data["error"].get("message") or "Gemini API error"), status=data["error"].get("code"))
    return data


def _extract_output_text(resp: Any) -> str:
    """Return the trailing model_output text from an Interaction (SDK object or REST dict)."""
    direct = _obj_get(resp, "output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    steps = _obj_get(resp, "steps") or _obj_get(resp, "outputs") or []
    texts: list[str] = []
    if isinstance(steps, (list, tuple)):
        for step in steps:
            stype = _obj_get(step, "type")
            if stype not in (None, "model_output", "text"):
                continue
            if stype == "text":
                txt = _obj_get(step, "text")
                if isinstance(txt, str):
                    texts.append(txt)
                continue
            content = _obj_get(step, "content") or []
            run: list[str] = []
            for item in content if isinstance(content, (list, tuple)) else []:
                if _obj_get(item, "type") == "text" and isinstance(_obj_get(item, "text"), str):
                    run.append(_obj_get(item, "text"))
            if run:
                texts = ["".join(run)]
    return texts[-1] if texts else ""


def _parse_json_loose(text: str) -> Optional[dict]:
    if not text:
        return None
    s = text.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.lower().startswith("json"):
            s = s[4:]
        s = s.strip()
    try:
        parsed = json.loads(s)
    except Exception:
        lo, hi = s.find("{"), s.rfind("}")
        if lo < 0 or hi <= lo:
            return None
        try:
            parsed = json.loads(s[lo:hi + 1])
        except Exception:
            return None
    return parsed if isinstance(parsed, dict) else None


def _interactions_create(api_key: str, model: str, input_items: list[dict], system_instruction: str,
                         response_schema: Optional[dict], timeout_s: int,
                         cancel_event: Optional[threading.Event] = None,
                         transport: str = "auto") -> tuple[str, str]:
    """Run one Interactions API call. Returns (output_text, transport_used)."""
    genai_mod = None if transport == "rest" else _load_genai()
    if transport == "sdk" and genai_mod is None:
        raise GeminiAPIError("google-genai SDK is not installed")
    kwargs: dict = {"model": model, "input": input_items}
    if system_instruction:
        kwargs["system_instruction"] = system_instruction
    if response_schema is not None:
        kwargs["response_format"] = {
            "type": "text",
            "mime_type": "application/json",
            "schema": response_schema,
        }
    if genai_mod is not None:
        client = _make_sdk_client(genai_mod, api_key, timeout_s)
        interaction = client.interactions.create(**kwargs)
        return _extract_output_text(interaction), "sdk"
    data = _rest_post("interactions", kwargs, api_key, timeout_s, cancel_event=cancel_event)
    return _extract_output_text(data), "rest"


def _decisions_create(api_key: str, input_items: list[dict], questions: dict, timeout_s: int,
                      cancel_event: Optional[threading.Event] = None,
                      transport: str = "auto") -> tuple[dict, str]:
    """Run one Decisions API call on gemini-decision-2. Returns (answers_dict, transport_used)."""
    genai_mod = None if transport == "rest" else _load_genai()
    if transport == "sdk" and genai_mod is None:
        raise GeminiAPIError("google-genai SDK is not installed")
    if genai_mod is not None:
        client = _make_sdk_client(genai_mod, api_key, timeout_s)
        result = client.decisions.create(model=GEMINI_DECISION_MODEL, input=input_items, questions=questions)
        answers = _obj_get(result, "answers") or {}
        plain: dict = {}
        items = answers.items() if isinstance(answers, dict) else []
        for key, ans in items:
            plain[key] = {
                f: _to_plain(_obj_get(ans, f))
                for f in ("type", "noul", "choice", "score", "probabilities", "confidence", "legend")
                if _obj_get(ans, f) is not None
            }
        return plain, "sdk"
    data = _rest_post(
        "decisions",
        {"model": GEMINI_DECISION_MODEL, "input": input_items, "questions": questions},
        api_key,
        timeout_s,
        cancel_event=cancel_event,
    )
    answers = data.get("answers")
    return (answers if isinstance(answers, dict) else {}), "rest"


# ---------------------------------------------------------------------------
# Prompt + clip helpers
# ---------------------------------------------------------------------------

def _peak_keyframe_b64(video_path: Optional[str], clip: dict, max_width: int = 768) -> Optional[str]:
    """Extract a single JPEG (base64) keyframe at the clip's peak timestamp, or None."""
    if not video_path or not os.path.isfile(str(video_path)):
        return None
    from .llm_scorer import _extract_clip_keyframes_b64

    start_ms = int(clip.get("start_time_ms", 0) or 0)
    end_ms = int(clip.get("end_time_ms", start_ms + int(clip.get("duration_ms", 10000) or 10000)))
    peak_ms = clip.get("timestamp_ms")
    if peak_ms is None:
        impact = clip.get("impact_offset_ms")
        peak_ms = start_ms + int(impact) if isinstance(impact, (int, float)) else (start_ms + end_ms) // 2
    frames = _extract_clip_keyframes_b64(str(video_path), start_ms, int(peak_ms), end_ms, max_width=max_width)
    if not frames:
        return None
    return frames[min(1, len(frames) - 1)]


def _coerce_game_skill(game_id: Optional[str], game_skill_md: Any) -> Optional[dict]:
    if isinstance(game_skill_md, dict):
        return game_skill_md
    if isinstance(game_skill_md, str) and game_skill_md.strip():
        return {"body": game_skill_md.strip(), "game_id": game_id or "generic"}
    return None


def _game_label(game_id: Optional[str], game_skill: Optional[dict]) -> str:
    from .llm_scorer import _GAME_DISPLAY_NAMES

    return (
        (game_skill.get("game_name") if isinstance(game_skill, dict) else None)
        or _GAME_DISPLAY_NAMES.get((game_id or "").lower(), game_id or "Gaming")
    )


def _build_gemini_prompts(clip: dict, game_label: str, game_skill: Optional[dict], feedback_context: Optional[dict],
                          skill_name: Optional[str], skill_prompt: Optional[str], viral_benchmark: Optional[dict],
                          telemetry_events: Optional[list[dict]], has_image: bool) -> tuple[str, str]:
    from .llm_scorer import _build_system_prompt, _format_clip_spec, _format_feedback_block

    sys_prompt = _build_system_prompt(
        game_label,
        _format_feedback_block(feedback_context),
        skill_name,
        skill_prompt,
        game_skill=game_skill,
        viral_benchmark=viral_benchmark,
    )
    sys_prompt += (
        "\nYou also act as a short-form growth editor: write a scroll-stopping viral_hook, "
        "suggest up to 3 meme templates/captions and up to 3 SFX cues that fit the moment."
    )
    image_note = (
        "\nA JPEG keyframe from the clip's peak moment is attached: verify that real gameplay/action is visible "
        "(not a lobby, menu, loading screen, or grey death screen).\n"
        if has_image else ""
    )
    user_prompt = (
        f"{_format_clip_spec(clip, telemetry_events=telemetry_events)}\n"
        f"{image_note}\n"
        "Grade this clip and return JSON with: score (0-100), title, rationale, viral_hook, mood_scores "
        "{skill, funny, montage, viral}, format_recommendation, suggested_memes, suggested_sfx, "
        "collection_theme, impact_offset_s, montage_role."
    )
    return sys_prompt, user_prompt


def _clean_str_list(val: Any, max_items: int = 3, max_len: int = 40) -> list[str]:
    if not isinstance(val, (list, tuple)):
        return []
    out: list[str] = []
    for item in val:
        txt = " ".join(str(item or "").strip().strip("\"'").split())[:max_len]
        if txt and txt.lower() not in ("none", "null") and txt not in out:
            out.append(txt)
        if len(out) >= max_items:
            break
    return out


def normalize_gemini_result(raw: dict, fallback_score: int = 50) -> dict:
    """Validate/clamp a Gemini structured clip result into the canonical schema."""
    from .llm_scorer import _clamp_score

    score = _clamp_score(raw.get("score"), fallback_score)
    raw_moods = raw.get("mood_scores") if isinstance(raw.get("mood_scores"), dict) else {}
    moods = {k: _clamp_score(raw_moods.get(k), score) for k in ("skill", "funny", "montage", "viral")}
    fmt = str(raw.get("format_recommendation") or "").strip().lower()
    if fmt not in _VALID_FORMATS:
        fmt = "standalone" if score >= 75 else ("skip" if score < 35 else "compilation")
    sfx = [s for s in _clean_str_list(raw.get("suggested_sfx"), max_items=3) if s.lower() in _SFX_IDS and s.lower() != "none"]
    role = str(raw.get("montage_role") or "").strip().lower()
    out = {
        "score": score,
        "title": " ".join(str(raw.get("title") or "").strip().strip('"').split())[:90],
        "rationale": str(raw.get("rationale") or "").strip()[:600],
        "viral_hook": " ".join(str(raw.get("viral_hook") or "").strip().strip('"').split())[:140],
        "mood_scores": moods,
        "format_recommendation": fmt,
        "suggested_memes": _clean_str_list(raw.get("suggested_memes"), max_items=3, max_len=32),
        "suggested_sfx": [s.lower() for s in sfx],
        "collection_theme": str(raw.get("collection_theme") or "").strip()[:48],
        "montage_role": role if role in _MONTAGE_ROLES else None,
        "impact_offset_s": raw.get("impact_offset_s"),
    }
    return out


def _gemini_result_to_llm_dict(res: dict) -> dict:
    """Map a normalized Gemini result onto llm_scorer's legacy rubric dict for _apply_llm_result_to_clip."""
    moods = res["mood_scores"]
    sfx_cue = "none"
    for s in res["suggested_sfx"]:
        if s in _SFX_TO_EDIT_PLAN_CUE:
            sfx_cue = _SFX_TO_EDIT_PLAN_CUE[s]
            break
    meme_text = None
    for m in res["suggested_memes"]:
        if "_" not in m:
            meme_text = m
            break
    llm: dict = {
        "title": res["title"],
        "skill": moods["skill"],
        "funny": moods["funny"],
        "montage": moods["montage"],
        "viral": moods["viral"],
        "format_recommendation": res["format_recommendation"],
        "collection_theme": res["collection_theme"],
        "what_happened": res["rationale"],
        "why_scored": res["rationale"],
        "trending_fit": res["viral_hook"],
        "edit_suggestion": (
            f"Open with hook: \"{res['viral_hook']}\"" if res["viral_hook"] else ""
        ),
        "edit_plan": {
            "captions_on": True,
            "caption_style": "hormozi" if res["format_recommendation"] == "standalone" else "bold",
            "transition": "cut",
            "zoom_peak": True,
            "vertical_crop": False,
            "voice_mod": "none",
            "meme_text": meme_text,
            "meme_sticker_query": res["suggested_memes"][0].replace("_", " ") if res["suggested_memes"] else None,
            "sfx_cue": sfx_cue,
        },
    }
    if res.get("montage_role"):
        llm["montage_role"] = res["montage_role"]
    if res.get("impact_offset_s") is not None:
        llm["impact_offset_s"] = res["impact_offset_s"]
    return llm


def _merge_rationale(clip: dict, extra: dict) -> None:
    raw = clip.get("rationale")
    obj: dict = {}
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                obj = loaded
        except Exception:
            obj = {}
    obj.update(extra)
    clip["rationale"] = json.dumps(obj)


def _decision_questions() -> dict:
    return {
        "viral": {
            "type": "noul",
            "instructions": "Would this gaming clip perform as a viral standalone short-form video (TikTok/Shorts/Reels)?",
            "criteria": {
                "true_description": "Clear gameplay payoff, clutch, skill, or genuinely funny reaction that works standalone.",
                "false_description": "Filler, loading/menu/death screen, dead air, or a weak moment that needs a compilation.",
            },
        },
        "quality": {
            "type": "score",
            "instructions": "Rate the clip's overall highlight quality.",
            "criteria": list(_DECISION_QUALITY_LEVELS),
        },
        "format": {
            "type": "choice",
            "instructions": "Which publishing format fits this clip best?",
            "criteria": {
                "compilation": "Weak alone; belongs in a themed compilation.",
                "montage": "Crisp kinetic impact moment ideal for a beat-synced montage.",
                "skip": "Filler, loading screen, menu, or unwatchable.",
                "standalone": "Strong enough to post on its own.",
            },
        },
    }


def _parse_decision_answers(answers: dict) -> dict:
    viral = answers.get("viral") if isinstance(answers.get("viral"), dict) else {}
    quality = answers.get("quality") if isinstance(answers.get("quality"), dict) else {}
    fmt = answers.get("format") if isinstance(answers.get("format"), dict) else {}
    try:
        prob = float(viral.get("noul"))
    except (TypeError, ValueError):
        raise GeminiAPIError("gemini-decision-2 returned no calibrated viral probability")
    prob = max(0.0, min(1.0, prob))
    try:
        q_score = float(quality.get("score"))
        q_norm = max(0.0, min(1.0, q_score / float(len(_DECISION_QUALITY_LEVELS) - 1)))
    except (TypeError, ValueError):
        q_score, q_norm = None, None
    choice = str(fmt.get("choice") or "").strip().lower()
    return {
        "virality_prob": round(prob, 4),
        "virality_confidence": viral.get("confidence"),
        "quality_score": q_score,
        "quality_norm": None if q_norm is None else round(q_norm, 4),
        "format_choice": choice if choice in _VALID_FORMATS else None,
        "format_probabilities": fmt.get("probabilities"),
        "calibrated_score": int(round(100.0 * (prob if q_norm is None else 0.7 * prob + 0.3 * q_norm))),
    }


def _apply_decision_to_clip(clip: dict, decision: dict, decision_only: bool) -> None:
    """Merge calibrated gemini-decision-2 output into a clip without discarding existing rationale."""
    cal = int(decision["calibrated_score"])
    clip["virality_prob"] = decision["virality_prob"]
    clip["gemini_decision"] = decision
    if decision_only:
        moods = dict(clip.get("mood_scores") or {"skill": 45, "funny": 45, "montage": 45, "viral": 45})
        moods["viral"] = int(round(0.6 * cal + 0.4 * int(moods.get("viral", 45))))
        fmt = decision.get("format_choice")
        if fmt:
            clip["format_recommendation"] = fmt
            if fmt == "skip":
                moods = {k: min(int(v), 38) for k, v in moods.items()}
            elif fmt in ("compilation", "montage"):
                moods["viral"] = min(moods["viral"], 74)
        clip["mood_scores"] = moods
        clip["composite_score"] = float(max(moods.values()))
        clip["gemini_score"] = cal
        prev = clip.get("scored_by")
        clip["scored_by"] = f"{prev}+{GEMINI_DECISION_MODEL}" if prev and GEMINI_DECISION_MODEL not in str(prev) else GEMINI_DECISION_MODEL
    _merge_rationale(clip, {"gemini_decision": decision})


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def score_single_clip_with_gemini(
    clip: dict,
    game_id: Optional[str],
    api_key: str,
    model: str = GEMINI_DEFAULT_MODEL,
    game_skill_md: Any = None,
    video_path: Optional[str] = None,
    use_decision_model: bool = False,
    *,
    feedback_context: Optional[dict] = None,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
    viral_benchmark: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
    transcript_segments: Optional[list[dict]] = None,
    timeout_s: int = 60,
    cancel_event: Optional[threading.Event] = None,
    transport: str = "auto",
) -> dict:
    """Score + enrich one clip in place. Returns a summary dict (ok, model, transport, result|error)."""
    from .llm_scorer import _apply_llm_result_to_clip

    resolved = resolve_gemini_model(model)
    decision_only = is_decision_model(resolved)
    game_skill = _coerce_game_skill(game_id, game_skill_md)
    label = _game_label(game_id, game_skill)
    keyframe = _peak_keyframe_b64(video_path, clip) if video_path else None

    sys_prompt, user_prompt = _build_gemini_prompts(
        clip, label, game_skill, feedback_context, skill_name, skill_prompt,
        viral_benchmark, telemetry_events, has_image=bool(keyframe),
    )
    summary: dict = {"ok": False, "model": resolved, "transport": None, "keyframe_attached": bool(keyframe)}

    if not decision_only:
        input_items: list[dict] = [{"type": "text", "text": user_prompt}]
        if keyframe:
            input_items.append({"type": "image", "mime_type": "image/jpeg", "data": keyframe})
        text, used_transport = _interactions_create(
            api_key, resolved, input_items, sys_prompt, GEMINI_CLIP_SCHEMA,
            timeout_s=timeout_s, cancel_event=cancel_event, transport=transport,
        )
        summary["transport"] = used_transport
        parsed = _parse_json_loose(text)
        if not parsed:
            raise GeminiAPIError("Gemini returned empty or non-JSON clip score")
        base_score = int(round(float(clip.get("composite_score", 50.0) or 50.0)))
        res = normalize_gemini_result(parsed, fallback_score=base_score)
        prev_model = clip.get("scored_by")
        _apply_llm_result_to_clip(
            clip,
            _gemini_result_to_llm_dict(res),
            resolved,
            skill_name,
            f"[SYSTEM]\n{sys_prompt}\n\n[USER]\n{user_prompt}",
            text,
            all_transcript_segments=transcript_segments,
            viral_benchmark=viral_benchmark,
        )
        clip["gemini_score"] = res["score"]
        clip["viral_hook"] = res["viral_hook"] or None
        clip["suggested_memes"] = res["suggested_memes"]
        clip["suggested_sfx"] = res["suggested_sfx"]
        clip["gemini_model"] = resolved
        extra = {
            "gemini_score": res["score"],
            "viral_hook": res["viral_hook"],
            "suggested_memes": res["suggested_memes"],
            "suggested_sfx": res["suggested_sfx"],
            "gemini_model": resolved,
            "gemini_transport": used_transport,
            "keyframe_attached": bool(keyframe),
        }
        if prev_model and prev_model != resolved:
            extra["local_llm_model"] = prev_model
        _merge_rationale(clip, extra)
        summary["result"] = res

    if decision_only or use_decision_model:
        d_input: list[dict] = [{"type": "text", "text": f"{sys_prompt}\n\n{user_prompt}"}]
        if keyframe:
            d_input.append({"type": "image", "mime_type": "image/jpeg", "data": keyframe, "resolution": "low"})
        answers, d_transport = _decisions_create(
            api_key, d_input, _decision_questions(), timeout_s=timeout_s,
            cancel_event=cancel_event, transport=transport,
        )
        decision = _parse_decision_answers(answers)
        _apply_decision_to_clip(clip, decision, decision_only=decision_only)
        summary["decision"] = decision
        summary["transport"] = summary["transport"] or d_transport
        if decision_only:
            clip["gemini_model"] = GEMINI_DECISION_MODEL

    summary["ok"] = True
    return summary


def score_clips_with_gemini(
    clips: list[dict],
    game_id: Optional[str],
    api_key: Optional[str],
    model: str = GEMINI_DEFAULT_MODEL,
    game_skill_md: Any = None,
    video_path: Optional[str] = None,
    use_decision_model: bool = False,
    *,
    feedback_context: Optional[dict] = None,
    skill_name: Optional[str] = None,
    skill_prompt: Optional[str] = None,
    viral_benchmark: Optional[dict] = None,
    telemetry_events: Optional[list[dict]] = None,
    transcript_segments: Optional[list[dict]] = None,
    ranker: Optional[object] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    max_concurrency: int = 4,
    timeout_s: int = 60,
    transport: str = "auto",
    sort_results: bool = True,
) -> tuple[list[dict], bool]:
    """Score/enrich clips with Gemini (Interactions API or gemini-decision-2). Mutates clips in place.

    Returns ``(clips, used_gemini)`` mirroring ``score_clips_with_ollama``. Never raises on API
    failures (clips are left untouched); raises ``InterruptedError`` on cancellation.
    """
    if not clips:
        return clips, False
    key = str(api_key or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        if progress_cb:
            progress_cb(1.0, "Gemini scoring skipped (no API key)")
        return clips, False

    resolved = resolve_gemini_model(model)
    total = len(clips)
    done_count = 0
    scored = 0
    lock = threading.Lock()

    def _one(clip: dict) -> bool:
        nonlocal done_count, scored
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        ok = False
        try:
            summary = score_single_clip_with_gemini(
                clip, game_id, key, resolved, game_skill_md, video_path, use_decision_model,
                feedback_context=feedback_context, skill_name=skill_name, skill_prompt=skill_prompt,
                viral_benchmark=viral_benchmark, telemetry_events=telemetry_events,
                transcript_segments=transcript_segments, timeout_s=timeout_s,
                cancel_event=cancel_event, transport=transport,
            )
            ok = bool(summary.get("ok"))
            if ok and ranker is not None:
                from .llm_scorer import _attach_ranker_prediction

                _attach_ranker_prediction(clip, ranker, game_id)
        except InterruptedError:
            raise
        except Exception as exc:
            clip["gemini_error"] = str(exc)[:240]
        with lock:
            done_count += 1
            if ok:
                scored += 1
                clip.pop("gemini_error", None)
            if progress_cb:
                progress_cb(done_count / max(1, total), f"Gemini scored {done_count} / {total} clips with {resolved}...")
        return ok

    workers = max(1, min(int(max_concurrency or 1), total, 8))
    if workers == 1:
        for c in clips:
            _one(c)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_one, c) for c in clips]
            for fut in futures:
                fut.result()

    if sort_results:
        clips.sort(
            key=lambda c: (
                c.get("calibrated_score") if c.get("calibrated_score") is not None else c.get("composite_score", 0.0),
                c.get("confidence", 0.0),
            ),
            reverse=True,
        )
    if progress_cb:
        progress_cb(1.0, f"Scored {scored} / {total} clips with {resolved}")
    return clips, scored > 0


def test_gemini_connection(api_key: Optional[str], model: str = GEMINI_DEFAULT_MODEL, timeout_s: int = 20) -> dict:
    """Verify a Gemini API key + model for the Settings page. Never raises."""
    requested = str(model or "").strip()
    resolved = resolve_gemini_model(model)
    sdk_installed = _load_genai() is not None
    out: dict = {
        "ok": False,
        "model": resolved,
        "requested_model": requested or resolved,
        "substituted": any(requested.lower().removeprefix("models/").startswith(p) for p in _DEPRECATED_MODEL_PREFIXES),
        "transport": "sdk" if sdk_installed else "rest",
        "sdk_installed": sdk_installed,
        "latency_ms": 0,
        "message": "",
    }
    key = str(api_key or "").strip()
    if not key:
        out["error"] = "missing_api_key"
        out["message"] = "No Gemini API key provided"
        return out
    t0 = time.perf_counter()
    try:
        if is_decision_model(resolved):
            answers, used = _decisions_create(
                key,
                [{"type": "text", "text": "GamePilot connection check: the sky is blue."}],
                {"ok": {"type": "noul", "instructions": "Does the text say the sky is blue?"}},
                timeout_s=timeout_s,
            )
            parsed = answers.get("ok") if isinstance(answers.get("ok"), dict) else {}
            if parsed.get("noul") is None:
                raise GeminiAPIError("Decision API returned no answer")
            out["sample"] = f"P(yes)={float(parsed['noul']):.2f}"
        else:
            text, used = _interactions_create(
                key, resolved, [{"type": "text", "text": "Reply with exactly: OK"}], "", None, timeout_s=timeout_s,
            )
            if not str(text or "").strip():
                raise GeminiAPIError("Gemini returned an empty response")
            out["sample"] = str(text).strip()[:60]
        out["transport"] = used
        out["ok"] = True
        out["message"] = f"Connected to {resolved}"
    except GeminiAPIError as exc:
        out["error"] = "invalid_api_key" if exc.status in (400, 401, 403) else "api_error"
        out["status"] = exc.status
        out["message"] = str(exc)
    except Exception as exc:
        out["error"] = "network_error"
        out["message"] = str(exc)[:300]
    out["latency_ms"] = int(round((time.perf_counter() - t0) * 1000))
    return out


# Not a unittest test case even though the name starts with "test_".
test_gemini_connection.__test__ = False  # type: ignore[attr-defined]


def _list_ollama_models_with_sizes(ollama_url: str, timeout_s: float = 2.5) -> Optional[list[dict]]:
    base = (ollama_url or DEFAULT_OLLAMA_URL).rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return []
    out: list[dict] = []
    for m in models:
        if not isinstance(m, dict):
            continue
        name = str(m.get("name") or m.get("model") or "").strip()
        if not name:
            continue
        try:
            size = int(m.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        out.append({"name": name, "size": max(0, size)})
    return out


def _fits_vram(entry: dict, max_bytes: int) -> bool:
    return int(entry.get("size") or 0) <= max_bytes


def detect_best_local_ollama_model_info(ollama_url: Optional[str] = None,
                                        max_model_bytes: int = MAX_LOCAL_MODEL_BYTES) -> dict:
    """Detailed variant of detect_best_local_ollama_model for Settings UI.

    Returns {model, recommended (alias of model), reason, reachable, installed[], skipped_oversized[],
    preference[], ollama_url}.
    """
    info = _detect_best_local_ollama_model_info(ollama_url, max_model_bytes)
    info["recommended"] = info.get("model") or ""
    return info


def _detect_best_local_ollama_model_info(ollama_url: Optional[str], max_model_bytes: int) -> dict:
    url = (ollama_url or os.environ.get("OLLAMA_HOST") or DEFAULT_OLLAMA_URL).strip()
    if not url.startswith("http"):
        url = f"http://{url}"
    entries = _list_ollama_models_with_sizes(url)
    info: dict = {
        "ollama_url": url,
        "reachable": entries is not None,
        "model": "",
        "reason": "",
        "installed": [e["name"] for e in (entries or [])],
        "skipped_oversized": [],
        "preference": list(LOCAL_MODEL_PREFERENCE),
    }
    if entries is None:
        info["reason"] = "ollama_unreachable"
        return info
    oversized = [e["name"] for e in entries if not _fits_vram(e, max_model_bytes)]
    info["skipped_oversized"] = oversized
    fitting = [e for e in entries if _fits_vram(e, max_model_bytes)]
    names_lower = {e["name"].lower(): e["name"] for e in fitting}

    for pref in LOCAL_MODEL_PREFERENCE:
        if pref in names_lower:
            info["model"], info["reason"] = names_lower[pref], f"preferred:{pref}"
            return info
        for low, real in names_lower.items():
            if low.startswith(pref + "-") or low.startswith(pref + "_"):
                info["model"], info["reason"] = real, f"preferred_variant:{pref}"
                return info

    chat_models = [
        e for e in fitting
        if not any(marker in e["name"].lower().split(":")[0] for marker in _NON_CHAT_MODEL_MARKERS)
    ]
    qwen = [e for e in chat_models if e["name"].lower().startswith("qwen")]
    pool = qwen or chat_models
    if pool:
        # Largest model that still fits VRAM => best quality without spilling to CPU.
        best = sorted(pool, key=lambda e: int(e.get("size") or 0), reverse=True)[0]
        info["model"], info["reason"] = best["name"], "fallback_fitting_chat_model"
        return info
    info["reason"] = "no_suitable_model" if not oversized else "only_oversized_models"
    return info


def detect_best_local_ollama_model(ollama_url: Optional[str] = None) -> str:
    """Return the best installed local Ollama chat model for 12 GB GPUs, or "" if none / offline.

    Preference: qwen3.5:9b > qwen3:8b > qwen2.5:7b. Never selects models larger than 10 GB.
    """
    return str(detect_best_local_ollama_model_info(ollama_url).get("model") or "")


__all__ = [
    "GEMINI_DEFAULT_MODEL",
    "GEMINI_FRONTIER_MODEL",
    "GEMINI_DECISION_MODEL",
    "SUPPORTED_GEMINI_MODELS",
    "LOCAL_MODEL_PREFERENCE",
    "GEMINI_CLIP_SCHEMA",
    "GeminiAPIError",
    "resolve_gemini_model",
    "is_decision_model",
    "normalize_gemini_result",
    "score_single_clip_with_gemini",
    "score_clips_with_gemini",
    "test_gemini_connection",
    "detect_best_local_ollama_model",
    "detect_best_local_ollama_model_info",
]
