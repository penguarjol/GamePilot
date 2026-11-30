"""100% local AI-styled viral thumbnail generator (OpenCV + NumPy, zero external fonts/API keys)."""
from __future__ import annotations

import json
import re
import tempfile
import urllib.request
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from .clip import extract_peak_thumbnail

_STOPWORDS = {
    "a", "an", "the", "this", "that", "is", "are", "was", "were", "be", "been",
    "to", "of", "in", "on", "at", "for", "with", "and", "or", "but", "from",
    "my", "our", "your", "i", "we", "you", "he", "she", "they", "it", "just",
    "clip", "highlight", "video", "game", "gameplay", "moment",
}


def _fit_cover_16x9(img: np.ndarray, target_w: int = 1280, target_h: int = 720) -> np.ndarray:
    """Aspect-fill resize + center crop to exact (target_w, target_h)."""
    h, w = img.shape[:2]
    if h <= 0 or w <= 0:
        return np.zeros((target_h, target_w, 3), dtype=np.uint8)
    scale = max(target_w / float(w), target_h / float(h))
    new_w = max(target_w, int(round(w * scale)))
    new_h = max(target_h, int(round(h * scale)))
    resized = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
    x0 = max(0, (new_w - target_w) // 2)
    y0 = max(0, (new_h - target_h) // 2)
    return resized[y0 : y0 + target_h, x0 : x0 + target_w].copy()


def _clean_hook(raw: str) -> str:
    """Normalize a thumbnail hook into a crisp 2-4 word ALL-CAPS string."""
    txt = re.sub(r"<think>.*?</think>", " ", str(raw or ""), flags=re.DOTALL | re.IGNORECASE)
    txt = txt.replace("\r", " ").replace("\n", " ")
    txt = re.sub(r"[\"'`*#\[\](){}]", "", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    if not txt:
        return ""
    words = [w for w in txt.split(" ") if w]
    if len(words) > 4:
        words = words[:4]
    cleaned = " ".join(words).upper()
    return cleaned[:34].strip()


def _ask_ollama_hook(
    ollama_url: str,
    ollama_model: str,
    clip_title: Optional[str],
    transcript: Optional[str],
    game_label: Optional[str],
) -> str:
    """Query local Ollama /api/chat with a short 12s timeout for a punchy 2-4 word ALL-CAPS hook."""
    url = f"{ollama_url.rstrip('/')}/api/chat"
    context_parts: list[str] = []
    if game_label:
        context_parts.append(f"Game: {game_label}")
    if clip_title:
        context_parts.append(f"Clip title: {clip_title}")
    if transcript:
        context_parts.append(f"Transcript: {str(transcript)[:260]}")
    if not context_parts:
        context_parts.append("Highlight clip of an insane gaming clutch moment.")

    payload = {
        "model": ollama_model or "qwen3:8b",
        "stream": False,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You write viral YouTube gaming thumbnail headlines. "
                    "Reply ONLY with 2 to 4 punchy ALL-CAPS words. No quotes, no explanations."
                ),
            },
            {
                "role": "user",
                "content": "\n".join(context_parts) + "\nThumbnail hook (2-4 words ALL CAPS):",
            },
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "GamePilot/3.5.1"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        body = json.loads(resp.read().decode("utf-8", errors="ignore"))
    msg = body.get("message", {}) if isinstance(body, dict) else {}
    content = msg.get("content", "") if isinstance(msg, dict) else ""
    return _clean_hook(content)


def _derive_fallback_hook(clip_title: Optional[str], transcript: Optional[str]) -> str:
    """Derive a punchy 2-4 word ALL-CAPS hook from clip_title or transcript, defaulting to INSANE PLAY."""
    for source in (clip_title, transcript):
        if not source or not str(source).strip():
            continue
        tokens = re.findall(r"[A-Za-z0-9!?']+", str(source))
        meaningful = [t for t in tokens if t.lower() not in _STOPWORDS]
        chosen = meaningful[:4] if len(meaningful) >= 2 else tokens[:4]
        if chosen:
            candidate = _clean_hook(" ".join(chosen))
            if candidate:
                return candidate
    return "INSANE PLAY"


def _resolve_hook_text(
    hook_text: Optional[str],
    clip_title: Optional[str],
    transcript: Optional[str],
    game_label: Optional[str],
    ollama_url: Optional[str],
    ollama_model: str,
) -> str:
    if hook_text and str(hook_text).strip():
        cleaned = _clean_hook(hook_text)
        if cleaned:
            return cleaned

    if ollama_url and str(ollama_url).strip():
        try:
            ai_hook = _ask_ollama_hook(
                ollama_url=str(ollama_url).strip(),
                ollama_model=ollama_model,
                clip_title=clip_title,
                transcript=transcript,
                game_label=game_label,
            )
            if ai_hook:
                return ai_hook
        except Exception:
            pass

    return _derive_fallback_hook(clip_title, transcript)


def _wrap_hook_lines(text: str, max_chars_per_line: int = 14) -> list[str]:
    words = text.split()
    if len(words) <= 1 or len(text) <= max_chars_per_line:
        return [text]
    if len(words) == 2 and len(text) <= max_chars_per_line + 2:
        return [text]
    mid = (len(words) + 1) // 2
    line1 = " ".join(words[:mid])
    line2 = " ".join(words[mid:])
    return [line1, line2] if line2 else [line1]


def _fit_font_scale(
    lines: list[str],
    font: int,
    max_width: int,
    base_scale: float,
    thickness: int,
    min_scale: float = 1.2,
) -> float:
    scale = base_scale
    while scale > min_scale:
        widest = max(
            cv2.getTextSize(line, font, scale, thickness)[0][0]
            for line in lines
        )
        if widest <= max_width:
            return scale
        scale -= 0.1
    return min_scale


def _apply_radial_vignette(img: np.ndarray, strength: float = 0.58) -> np.ndarray:
    h, w = img.shape[:2]
    ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r2 = np.clip(xs * xs * 0.85 + ys * ys, 0.0, 2.0)
    mask = 1.0 - strength * np.clip((r2 - 0.25) / 1.15, 0.0, 1.0)
    out = img.astype(np.float32) * mask[:, :, None]
    return np.clip(out, 0, 255).astype(np.uint8)


def _apply_vertical_gradient(
    img: np.ndarray,
    y_start: int,
    y_end: int,
    top_alpha: float,
    bottom_alpha: float,
    color_bgr: tuple[int, int, int] = (10, 10, 14),
) -> np.ndarray:
    out = img.astype(np.float32)
    h = out.shape[0]
    y0 = max(0, min(h, y_start))
    y1 = max(y0 + 1, min(h, y_end))
    alphas = np.linspace(top_alpha, bottom_alpha, y1 - y0, dtype=np.float32)[:, None, None]
    tint = np.array(color_bgr, dtype=np.float32)[None, None, :]
    out[y0:y1] = out[y0:y1] * (1.0 - alphas) + tint * alphas
    return np.clip(out, 0, 255).astype(np.uint8)


def _boost_pop(img: np.ndarray, sat_mult: float = 1.25, contrast: float = 1.18, beta: float = 4.0) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * sat_mult, 0, 255)
    boosted = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR).astype(np.float32)
    boosted = (boosted - 128.0) * contrast + 128.0 + beta
    return np.clip(boosted, 0, 255).astype(np.uint8)


def _draw_outlined_text(
    canvas: np.ndarray,
    text: str,
    org: tuple[int, int],
    font: int,
    scale: float,
    fill_bgr: tuple[int, int, int],
    outline_bgr: tuple[int, int, int] = (0, 0, 0),
    thickness: int = 8,
    outline_extra: int = 12,
    shadow_offset: tuple[int, int] = (5, 6),
) -> None:
    x, y = org
    sx, sy = shadow_offset
    if sx or sy:
        cv2.putText(
            canvas, text, (x + sx, y + sy), font, scale, (0, 0, 0),
            thickness + outline_extra, cv2.LINE_AA,
        )
    cv2.putText(
        canvas, text, (x, y), font, scale, outline_bgr,
        thickness + outline_extra, cv2.LINE_AA,
    )
    cv2.putText(
        canvas, text, (x, y), font, scale, fill_bgr,
        thickness, cv2.LINE_AA,
    )


def _draw_game_pill(
    canvas: np.ndarray,
    label: str,
    x: int,
    y: int,
    bg_bgr: tuple[int, int, int],
    accent_bgr: tuple[int, int, int],
    text_bgr: tuple[int, int, int],
) -> None:
    clean_label = str(label).strip().upper()[:22]
    if not clean_label:
        return
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.92
    thickness = 2
    (tw, th), baseline = cv2.getTextSize(clean_label, font, scale, thickness)
    pad_x, pad_y = 22, 14
    x2 = x + tw + pad_x * 2 + 8
    y2 = y + th + pad_y * 2

    overlay = canvas.copy()
    cv2.rectangle(overlay, (x, y), (x2, y2), bg_bgr, -1)
    cv2.addWeighted(overlay, 0.86, canvas, 0.14, 0, canvas)
    cv2.rectangle(canvas, (x, y), (x + 8, y2), accent_bgr, -1)
    cv2.rectangle(canvas, (x, y), (x2, y2), accent_bgr, 2, cv2.LINE_AA)
    cv2.putText(
        canvas, clean_label, (x + pad_x + 4, y + pad_y + th - baseline // 4),
        font, scale, text_bgr, thickness, cv2.LINE_AA,
    )


def _render_impact_bold(base_img: np.ndarray, hook: str, game_label: Optional[str]) -> np.ndarray:
    """Variant 1: +25% saturation/contrast pop, dark radial vignette, bold yellow/white outlined headline, game tag pill."""
    img = _boost_pop(base_img, sat_mult=1.28, contrast=1.20, beta=6.0)
    img = _apply_radial_vignette(img, strength=0.60)
    img = _apply_vertical_gradient(img, 410, 720, 0.0, 0.72, (8, 8, 12))

    if game_label and str(game_label).strip():
        _draw_game_pill(
            img,
            str(game_label),
            x=44,
            y=38,
            bg_bgr=(18, 22, 32),
            accent_bgr=(21, 204, 250),
            text_bgr=(255, 255, 255),
        )

    lines = _wrap_hook_lines(hook, max_chars_per_line=13)
    font = cv2.FONT_HERSHEY_DUPLEX
    thickness = 8
    scale = _fit_font_scale(lines, font, max_width=1140, base_scale=3.4, thickness=thickness)
    line_heights = [cv2.getTextSize(ln, font, scale, thickness)[0][1] for ln in lines]
    line_gap = 28
    total_h = sum(line_heights) + line_gap * (len(lines) - 1)
    cur_y = 660 - total_h + line_heights[0]

    for idx, ln in enumerate(lines):
        (tw, th), _ = cv2.getTextSize(ln, font, scale, thickness)
        tx = max(40, (1280 - tw) // 2)
        fill = (255, 255, 255) if (len(lines) > 1 and idx == 0) else (21, 204, 250)  # White top / Vivid Gold bottom
        _draw_outlined_text(
            img,
            ln,
            (tx, cur_y),
            font=font,
            scale=scale,
            fill_bgr=fill,
            outline_bgr=(10, 10, 10),
            thickness=thickness,
            outline_extra=14,
            shadow_offset=(7, 8),
        )
        if idx + 1 < len(lines):
            cur_y += line_heights[idx + 1] + line_gap

    return img


def _render_neon_clutch(base_img: np.ndarray, hook: str, game_label: Optional[str]) -> np.ndarray:
    """Variant 2: crisp cyan/magenta glow border, dark top/bottom gradient, bold white headline with cyan glow shadow."""
    img = _boost_pop(base_img, sat_mult=1.18, contrast=1.16, beta=-2.0)
    img = _apply_vertical_gradient(img, 0, 210, 0.72, 0.0, (18, 10, 26))
    img = _apply_vertical_gradient(img, 430, 720, 0.0, 0.82, (16, 10, 24))

    # Dual cyan (top-left) + magenta (bottom-right) glowing neon frame
    glow_layer = np.zeros_like(img)
    cyan = (238, 211, 34)      # #22D3EE
    magenta = (182, 72, 236)   # #EC48B6
    m = 18
    cv2.line(glow_layer, (m, m), (1280 - m, m), cyan, 8, cv2.LINE_AA)
    cv2.line(glow_layer, (m, m), (m, 720 - m), cyan, 8, cv2.LINE_AA)
    cv2.line(glow_layer, (m, 720 - m), (1280 - m, 720 - m), magenta, 8, cv2.LINE_AA)
    cv2.line(glow_layer, (1280 - m, m), (1280 - m, 720 - m), magenta, 8, cv2.LINE_AA)
    blurred_border = cv2.GaussianBlur(glow_layer, (31, 31), 0)
    img = cv2.addWeighted(img, 1.0, blurred_border, 0.95, 0)
    # Crisp inner core lines
    cv2.line(img, (m, m), (1280 - m, m), cyan, 3, cv2.LINE_AA)
    cv2.line(img, (m, m), (m, 720 - m), cyan, 3, cv2.LINE_AA)
    cv2.line(img, (m, 720 - m), (1280 - m, 720 - m), magenta, 3, cv2.LINE_AA)
    cv2.line(img, (1280 - m, m), (1280 - m, 720 - m), magenta, 3, cv2.LINE_AA)

    if game_label and str(game_label).strip():
        _draw_game_pill(
            img,
            str(game_label),
            x=48,
            y=44,
            bg_bgr=(24, 14, 34),
            accent_bgr=cyan,
            text_bgr=(245, 252, 255),
        )

    lines = _wrap_hook_lines(hook, max_chars_per_line=14)
    font = cv2.FONT_HERSHEY_DUPLEX
    thickness = 7
    scale = _fit_font_scale(lines, font, max_width=1120, base_scale=3.2, thickness=thickness)
    line_heights = [cv2.getTextSize(ln, font, scale, thickness)[0][1] for ln in lines]
    line_gap = 26
    total_h = sum(line_heights) + line_gap * (len(lines) - 1)
    start_y = 645 - total_h + line_heights[0]

    # Render cyan glow behind text
    text_glow = np.zeros_like(img)
    cur_y = start_y
    positions: list[tuple[int, int]] = []
    for idx, ln in enumerate(lines):
        (tw, _), _ = cv2.getTextSize(ln, font, scale, thickness)
        tx = max(48, (1280 - tw) // 2)
        positions.append((tx, cur_y))
        cv2.putText(text_glow, ln, (tx, cur_y), font, scale, cyan, thickness + 18, cv2.LINE_AA)
        if idx + 1 < len(lines):
            cur_y += line_heights[idx + 1] + line_gap
    text_glow = cv2.GaussianBlur(text_glow, (35, 35), 0)
    img = cv2.addWeighted(img, 1.0, text_glow, 0.9, 0)

    for ln, pos in zip(lines, positions):
        _draw_outlined_text(
            img,
            ln,
            pos,
            font=font,
            scale=scale,
            fill_bgr=(255, 255, 255),
            outline_bgr=(18, 28, 36),
            thickness=thickness,
            outline_extra=8,
            shadow_offset=(0, 0),
        )

    return img


def _render_clean_creator(base_img: np.ndarray, hook: str, game_label: Optional[str]) -> np.ndarray:
    """Variant 3: cinematic contrast boost, sleek bottom-third dark gradient bar, clean white title + game badge."""
    # Gentle cinematic CLAHE on lightness channel
    lab = cv2.cvtColor(base_img, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    l_boost = clahe.apply(l_ch)
    img = cv2.cvtColor(cv2.merge([l_boost, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    img = _boost_pop(img, sat_mult=1.10, contrast=1.10, beta=0.0)

    # Sleek bottom-third gradient bar
    img = _apply_vertical_gradient(img, 430, 720, 0.0, 0.88, (12, 14, 18))

    # Crisp accent bar on the left of the lower-third text block
    accent_bgr = (128, 222, 74)  # #4ADE80 emerald accent
    lines = _wrap_hook_lines(hook, max_chars_per_line=18)
    font = cv2.FONT_HERSHEY_SIMPLEX
    thickness = 6
    scale = _fit_font_scale(lines, font, max_width=1100, base_scale=2.5, thickness=thickness)
    line_heights = [cv2.getTextSize(ln, font, scale, thickness)[0][1] for ln in lines]
    line_gap = 22
    total_h = sum(line_heights) + line_gap * (len(lines) - 1)

    text_bottom = 666
    text_top = text_bottom - total_h
    bar_x = 56
    cv2.rectangle(img, (bar_x, text_top - 10), (bar_x + 10, text_bottom + 8), accent_bgr, -1)

    if game_label and str(game_label).strip():
        _draw_game_pill(
            img,
            str(game_label),
            x=bar_x,
            y=max(42, text_top - 86),
            bg_bgr=(16, 20, 28),
            accent_bgr=accent_bgr,
            text_bgr=(240, 246, 252),
        )

    cur_y = text_top + line_heights[0]
    for idx, ln in enumerate(lines):
        _draw_outlined_text(
            img,
            ln,
            (bar_x + 28, cur_y),
            font=font,
            scale=scale,
            fill_bgr=(250, 252, 255),
            outline_bgr=(12, 14, 18),
            thickness=thickness,
            outline_extra=6,
            shadow_offset=(3, 4),
        )
        if idx + 1 < len(lines):
            cur_y += line_heights[idx + 1] + line_gap

    return img


def generate_viral_thumbnails(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_dir: str,
    hook_text: Optional[str] = None,
    game_label: Optional[str] = None,
    ollama_url: Optional[str] = None,
    ollama_model: str = "qwen3:8b",
    clip_title: Optional[str] = None,
    transcript: Optional[str] = None,
) -> dict:
    """Extract peak frame and render 3 stylized 1280x720 viral thumbnail JPEGs locally."""
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    resolved_hook = _resolve_hook_text(
        hook_text=hook_text,
        clip_title=clip_title,
        transcript=transcript,
        game_label=game_label,
        ollama_url=ollama_url,
        ollama_model=ollama_model,
    )

    tmp_peak = Path(tempfile.mktemp(suffix=".jpg", prefix="gp_peak_"))
    try:
        peak_info = extract_peak_thumbnail(
            video_path=video_path,
            start_ms=start_ms,
            end_ms=end_ms,
            output_path=str(tmp_peak),
        )
        peak_ms = int(peak_info.get("peak_ms", start_ms))
        raw_img = cv2.imread(str(tmp_peak))
        if raw_img is None or raw_img.size == 0:
            raise RuntimeError(f"Could not decode peak frame from {video_path}")
    finally:
        tmp_peak.unlink(missing_ok=True)

    canvas_base = _fit_cover_16x9(raw_img, 1280, 720)

    specs = [
        ("impact_bold", "Impact Bold", _render_impact_bold),
        ("neon_clutch", "Neon Clutch", _render_neon_clutch),
        ("clean_creator", "Clean Creator", _render_clean_creator),
    ]

    variants: list[dict] = []
    for style_id, label, renderer in specs:
        rendered = renderer(canvas_base, resolved_hook, game_label)
        dst = out_root / f"thumb_{style_id}.jpg"
        ok = cv2.imwrite(str(dst), rendered, [int(cv2.IMWRITE_JPEG_QUALITY), 93])
        if not ok or not dst.exists() or dst.stat().st_size < 1000:
            raise RuntimeError(f"Failed to write thumbnail variant {style_id} to {dst}")
        variants.append({
            "style": style_id,
            "label": label,
            "path": str(dst),
            "peak_ms": peak_ms,
        })

    return {
        "hook_text": resolved_hook,
        "variants": variants,
    }
