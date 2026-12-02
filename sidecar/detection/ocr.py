"""Zero-bloat local HUD & killfeed OCR engine with 4-zone ROI cropping.

Supports RapidOCR (`rapidocr` v2/v3 or `rapidocr_onnxruntime`) and native
Windows `Windows.Media.Ocr.OcrEngine` (single batched PowerShell WinRT call)
with graceful fallback and zero crash if RapidOCR is not installed.

4-Zone native-resolution HUD ROI crops isolate killfeed, center banner,
player HUD (respawn timers / HP / Death Recap), and excluded chat so enemy
chat lines (e.g. "Bubblenug11 is on a killing spree!") never trigger positive
highlight boosts.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

FILTER_KEYWORDS = [
    "killcam", "spectating", "replay", "final kill", "play of the game",
    "best play", "potg", "death cam", "spectator",
]

DEFAULT_HUD_ROI_ZONES: dict[str, tuple[float, float, float, float]] = {
    "killfeed": (0.60, 0.02, 0.99, 0.28),
    "center_banner": (0.22, 0.10, 0.78, 0.44),
    "player_hud": (0.25, 0.65, 0.75, 0.99),
    "chat_excluded": (0.00, 0.55, 0.38, 0.88),
}

_ZONE_ORDER = ("killfeed", "center_banner", "player_hud", "chat_excluded")

POSITIVE_HUD_KEYWORDS = (
    "double kill",
    "triple kill",
    "quadra",
    "pentakill",
    "penta kill",
    "ace",
    "knocked",
    "eliminated",
    "victory",
    "winner winner",
    "chicken dinner",
    "headshot",
    "clutch",
    "1st place",
    "multikill",
    "baron",
    "dragon slain",
    "team wipe",
)

_CHAT_KILL_SPREE_KEYWORDS = (
    *POSITIVE_HUD_KEYWORDS,
    "killing spree",
    "rampage",
    "dominating",
    "unstoppable",
    "godlike",
    "legendary",
    "has slain",
    "shut down",
)

NEGATIVE_HUD_KEYWORDS = (
    "loading",
    "matchmaking",
    "in queue",
    "finding match",
    "killcam",
    "spectating",
    "main menu",
    "play again",
    "connecting",
    "lobby",
    "waiting for players",
)

_DEATH_SCREEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("back_in_timer", re.compile(r"\bback\s+in\s+\d+\b", re.IGNORECASE)),
    ("zero_hp", re.compile(r"(?<![0-9])0\s*/\s*\d{3,}\b")),
    ("death_recap", re.compile(r"\bdeath\s+recap\b", re.IGNORECASE)),
    ("you_died", re.compile(r"\byou\s+died\b", re.IGNORECASE)),
    ("eliminated_by", re.compile(r"\beliminated\s+by\b", re.IGNORECASE)),
]

_POSITIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (kw, re.compile(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", re.IGNORECASE))
    for kw in POSITIVE_HUD_KEYWORDS
]

_CHAT_KILL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (kw, re.compile(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", re.IGNORECASE))
    for kw in _CHAT_KILL_SPREE_KEYWORDS
]

_NEGATIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (kw, re.compile(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", re.IGNORECASE))
    for kw in NEGATIVE_HUD_KEYWORDS
]

_WINRT_OCR_SCRIPT = r"""
param([string]$ManifestPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await-WinRt($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $lang = [Windows.Globalization.Language]::new('en-US')
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}
$paths = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($paths -is [string]) { $paths = @($paths) }
$out = @{}
if ($null -ne $engine) {
    foreach ($p in $paths) {
        try {
            if (-not (Test-Path -LiteralPath $p)) {
                $out[$p] = ''
                continue
            }
            $file = Await-WinRt ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
            $stream = Await-WinRt ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
            try {
                $decoder = Await-WinRt ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
                $bitmap = Await-WinRt ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                try {
                    $res = Await-WinRt ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
                    $out[$p] = if ($null -ne $res -and $null -ne $res.Text) { [string]$res.Text } else { '' }
                } finally {
                    $bitmap.Dispose()
                }
            } finally {
                $stream.Dispose()
            }
        } catch {
            $out[$p] = ''
        }
    }
}
$out | ConvertTo-Json -Compress -Depth 3
"""


def resolve_hud_roi_zones(game_skill: Optional[dict] = None) -> dict[str, tuple[float, float, float, float]]:
    """Return 4-zone normalized HUD ROI bounds, honoring per-game overrides in game_skill."""
    zones = dict(DEFAULT_HUD_ROI_ZONES)
    if not isinstance(game_skill, dict):
        return zones

    raw_override = game_skill.get("hud_roi_zones")
    if isinstance(raw_override, dict):
        for name, coords in raw_override.items():
            if isinstance(coords, (list, tuple)) and len(coords) == 4:
                try:
                    x0, y0, x1, y1 = (float(c) for c in coords)
                    x0 = max(0.0, min(1.0, x0))
                    y0 = max(0.0, min(1.0, y0))
                    x1 = max(x0 + 0.01, min(1.0, x1))
                    y1 = max(y0 + 0.01, min(1.0, y1))
                    zones[str(name)] = (x0, y0, x1, y1)
                except (TypeError, ValueError):
                    continue
    return zones


def preprocess_hud_roi(crop_bgr: Any) -> tuple[Any, Any]:
    """Upscale a native-res HUD crop 2.5x with INTER_CUBIC + L-channel CLAHE (clipLimit=2.0),
    returning (normal_clahe_bgr, inverted_clahe_bgr) for translucent/stylized HUDs."""
    import cv2

    if crop_bgr is None or getattr(crop_bgr, "size", 0) == 0:
        return crop_bgr, crop_bgr

    h, w = crop_bgr.shape[:2]
    new_w = max(1, int(round(w * 2.5)))
    new_h = max(1, int(round(h * 2.5)))
    upscaled = cv2.resize(crop_bgr, (new_w, new_h), interpolation=cv2.INTER_CUBIC)

    if upscaled.ndim == 2:
        upscaled = cv2.cvtColor(upscaled, cv2.COLOR_GRAY2BGR)

    lab = cv2.cvtColor(upscaled, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_ch)
    normal_bgr = cv2.cvtColor(cv2.merge((l_eq, a_ch, b_ch)), cv2.COLOR_LAB2BGR)
    inverted_bgr = cv2.bitwise_not(normal_bgr)
    return normal_bgr, inverted_bgr


def _match_death_patterns(text: str) -> list[str]:
    hits: list[str] = []
    for name, pat in _DEATH_SCREEN_PATTERNS:
        if pat.search(text):
            hits.append(name)
    return hits


def classify_hud_ocr_text(text: str) -> dict[str, Any]:
    """Pure classifier for on-screen HUD/killfeed OCR text."""
    cleaned = " ".join(str(text or "").split()).strip()
    if not cleaned:
        return {
            "text": "",
            "positive_hits": [],
            "highlight_hits": [],
            "negative_hits": [],
            "death_hits": [],
            "is_death_screen": False,
            "is_non_gameplay": False,
            "is_highlight_banner": False,
            "zone_texts": {},
            "chat_only_kill_ignored": False,
        }

    positive_hits: list[str] = []
    for kw, pat in _POSITIVE_PATTERNS:
        if pat.search(cleaned):
            positive_hits.append(kw)

    negative_hits: list[str] = []
    for kw, pat in _NEGATIVE_PATTERNS:
        if pat.search(cleaned):
            negative_hits.append(kw)

    death_hits = _match_death_patterns(cleaned)
    is_death_screen = bool(death_hits)
    # Prevent "eliminated by <enemy>" from falsely triggering positive "eliminated" banner
    if "eliminated_by" in death_hits and "eliminated" in positive_hits:
        positive_hits = [kw for kw in positive_hits if kw != "eliminated"]

    is_highlight_banner = bool(positive_hits)
    is_non_gameplay = bool(negative_hits) and not is_highlight_banner

    return {
        "text": cleaned,
        "positive_hits": list(positive_hits),
        "highlight_hits": list(positive_hits),
        "negative_hits": negative_hits,
        "death_hits": death_hits,
        "is_death_screen": is_death_screen,
        "is_non_gameplay": is_non_gameplay,
        "is_highlight_banner": is_highlight_banner,
        "zone_texts": {},
        "chat_only_kill_ignored": False,
    }


def classify_zone_ocr_texts(zone_texts: dict[str, str]) -> dict[str, Any]:
    """Classify 4-zone HUD OCR text while strictly isolating `chat_excluded`."""
    cleaned_zones: dict[str, str] = {}
    for z_name, raw_txt in (zone_texts or {}).items():
        cleaned = " ".join(str(raw_txt or "").split()).strip()
        if cleaned:
            cleaned_zones[str(z_name)] = cleaned

    non_chat_parts: list[str] = []
    tagged_parts: list[str] = []
    ordered_keys = list(_ZONE_ORDER) + [k for k in cleaned_zones if k not in _ZONE_ORDER]
    for z_name in ordered_keys:
        txt = cleaned_zones.get(z_name, "")
        if not txt:
            continue
        if z_name != "chat_excluded":
            non_chat_parts.append(txt)
            tagged_parts.append(f"[{z_name.upper()}] {txt}")

    non_chat_joined = " | ".join(non_chat_parts).strip()
    chat_text = cleaned_zones.get("chat_excluded", "")

    positive_hits: list[str] = []
    for kw, pat in _POSITIVE_PATTERNS:
        if non_chat_joined and pat.search(non_chat_joined):
            positive_hits.append(kw)

    negative_hits: list[str] = []
    for kw, pat in _NEGATIVE_PATTERNS:
        if non_chat_joined and pat.search(non_chat_joined):
            negative_hits.append(kw)

    death_hits = _match_death_patterns(non_chat_joined) if non_chat_joined else []
    if "eliminated_by" in death_hits and "eliminated" in positive_hits:
        positive_hits = [kw for kw in positive_hits if kw != "eliminated"]

    chat_kill_detected = bool(chat_text) and any(pat.search(chat_text) for _, pat in _CHAT_KILL_PATTERNS)
    chat_only_kill_ignored = bool(chat_kill_detected and not positive_hits)

    is_death_screen = bool(death_hits)
    is_highlight_banner = bool(positive_hits)
    is_non_gameplay = bool(negative_hits) and not is_highlight_banner
    tagged_text = " | ".join(tagged_parts).strip()

    return {
        "text": tagged_text,
        "positive_hits": list(positive_hits),
        "highlight_hits": list(positive_hits),
        "negative_hits": negative_hits,
        "death_hits": death_hits,
        "is_death_screen": is_death_screen,
        "is_non_gameplay": is_non_gameplay,
        "is_highlight_banner": is_highlight_banner,
        "zone_texts": cleaned_zones,
        "chat_only_kill_ignored": chat_only_kill_ignored,
    }


def _run_windows_winrt_ocr_batch(
    image_paths: list[str],
    cancel_event: Optional[threading.Event] = None,
    timeout_s: float = 25.0,
) -> Optional[dict[str, str]]:
    """Run native Windows.Media.Ocr.OcrEngine over all PNGs in a single PowerShell call."""
    if sys.platform != "win32" or not image_paths:
        return None
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    ps_exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps_exe:
        return None

    tmp_dir = Path(tempfile.mkdtemp(prefix="gp_winrt_ocr_"))
    try:
        manifest_path = tmp_dir / "manifest.json"
        script_path = tmp_dir / "ocr_batch.ps1"
        abs_paths = [str(Path(p).resolve()) for p in image_paths]
        manifest_path.write_text(json.dumps(abs_paths), encoding="utf-8")
        script_path.write_text(_WINRT_OCR_SCRIPT, encoding="utf-8")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = [
            ps_exe,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            str(manifest_path),
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        try:
            elapsed = 0.0
            step = 0.15
            while proc.poll() is None:
                if cancel_event and cancel_event.is_set():
                    proc.kill()
                    proc.wait(timeout=2)
                    raise InterruptedError("Cancelled by user")
                if elapsed >= timeout_s:
                    proc.kill()
                    proc.wait(timeout=2)
                    return None
                threading.Event().wait(step)
                elapsed += step

            stdout, _ = proc.communicate(timeout=2)
        except InterruptedError:
            raise
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            return None

        if proc.returncode != 0 or not (stdout or "").strip():
            return None

        raw_out = stdout.strip()
        brace_idx = raw_out.find("{")
        if brace_idx > 0:
            raw_out = raw_out[brace_idx:]
        parsed = json.loads(raw_out)
        if not isinstance(parsed, dict):
            return None

        mapped: dict[str, str] = {}
        for orig, absp in zip(image_paths, abs_paths):
            val = parsed.get(absp, parsed.get(orig, ""))
            mapped[orig] = str(val or "").strip()
        return mapped
    except InterruptedError:
        raise
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _extract_rapidocr_text(raw_result: Any) -> str:
    """Normalize outputs from both `rapidocr` (v2/v3 object) and `rapidocr_onnxruntime` (tuple)."""
    if raw_result is None:
        return ""

    # rapidocr >= 2.x returns an object with `.txts`
    txts = getattr(raw_result, "txts", None)
    if txts is not None:
        lines = [str(t).strip() for t in txts if str(t or "").strip()]
        return " ".join(lines).strip()

    # rapidocr_onnxruntime returns (result_list, elapse)
    res_list = raw_result[0] if isinstance(raw_result, tuple) and len(raw_result) >= 1 else raw_result
    if not res_list:
        return ""

    lines = []
    for item in res_list:
        if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[1]).strip():
            lines.append(str(item[1]).strip())
        elif isinstance(item, str) and item.strip():
            lines.append(item.strip())
    return " ".join(lines).strip()


def _run_rapidocr_batch(
    image_paths: list[str],
    cancel_event: Optional[threading.Event] = None,
) -> Optional[dict[str, str]]:
    """Run local OCR via `rapidocr` (PP-OCRv5/v4) or `rapidocr_onnxruntime` if installed."""
    if not image_paths:
        return {}

    RapidOCR = None
    try:
        from rapidocr import RapidOCR as _RapidOCR  # type: ignore[import-not-found]
        RapidOCR = _RapidOCR
    except Exception:
        try:
            from rapidocr_onnxruntime import RapidOCR as _RapidOCR  # type: ignore[import-not-found]
            RapidOCR = _RapidOCR
        except Exception:
            return None

    try:
        engine = RapidOCR()
        out: dict[str, str] = {}
        for p in image_paths:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Cancelled by user")
            raw = engine(p)
            out[p] = _extract_rapidocr_text(raw)
        return out
    except InterruptedError:
        raise
    except Exception:
        return None


def _run_local_ocr_batch(
    image_paths: list[str],
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, str]:
    """Run local batched OCR: RapidOCR (`rapidocr`/`rapidocr_onnxruntime`) primary when
    available, native Windows WinRT `Windows.Media.Ocr` fallback, graceful empty no-op."""
    if not image_paths:
        return {}
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    rapid_res = _run_rapidocr_batch(image_paths, cancel_event=cancel_event)
    if rapid_res is not None:
        return rapid_res

    if sys.platform == "win32":
        win_res = _run_windows_winrt_ocr_batch(image_paths, cancel_event=cancel_event)
        if win_res is not None:
            return win_res

    return {p: "" for p in image_paths}


def _extract_frames_to_png(
    video_path: str,
    timestamps_ms: list[tuple[int, str]],
    out_dir: Path,
    max_width: Optional[int] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, str]:
    """Extract frames at requested timestamps to PNG files in out_dir. Returns {tag: png_path}.

    Defaults to native resolution (`max_width=None`) so downstream HUD ROI crops
    retain full sharpness.
    """
    if not video_path or not timestamps_ms or not os.path.exists(video_path):
        return {}

    try:
        import cv2
    except Exception:
        return {}

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return {}

    extracted: dict[str, str] = {}
    try:
        for ts_ms, tag in timestamps_ms:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Cancelled by user")
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(ts_ms)))
            ret, frame = cap.read()
            if not ret or frame is None:
                continue
            if max_width is not None and max_width > 0:
                h, w = frame.shape[:2]
                if w > max_width:
                    scale = max_width / float(w)
                    frame = cv2.resize(frame, (max_width, max(1, int(round(h * scale)))))
            png_path = out_dir / f"{tag}.png"
            if cv2.imwrite(str(png_path), frame):
                extracted[tag] = str(png_path)
    finally:
        cap.release()
    return extracted


def _crop_frame_zones_to_pngs(
    frame_png_path: str,
    tag: str,
    out_dir: Path,
    roi_zones: dict[str, tuple[float, float, float, float]],
) -> list[tuple[str, str]]:
    """Crop a native-res frame PNG into preprocessed 4-zone normal+inverted PNGs.

    Returns list of `(zone_name, crop_png_path)`. Returns `[]` if file cannot be read.
    """
    if not frame_png_path or not os.path.exists(frame_png_path):
        return []
    try:
        import cv2
    except Exception:
        return []

    frame = cv2.imread(frame_png_path, cv2.IMREAD_COLOR)
    if frame is None or frame.size == 0:
        return []

    h, w = frame.shape[:2]
    if h < 4 or w < 4:
        return []

    crops: list[tuple[str, str]] = []
    for zone_name, (rx0, ry0, rx1, ry1) in roi_zones.items():
        x0 = max(0, min(w - 1, int(round(rx0 * w))))
        y0 = max(0, min(h - 1, int(round(ry0 * h))))
        x1 = max(x0 + 1, min(w, int(round(rx1 * w))))
        y1 = max(y0 + 1, min(h, int(round(ry1 * h))))
        roi = frame[y0:y1, x0:x1]
        if roi.size == 0:
            continue

        normal_bgr, inverted_bgr = preprocess_hud_roi(roi)
        norm_path = out_dir / f"{tag}__{zone_name}__norm.png"
        inv_path = out_dir / f"{tag}__{zone_name}__inv.png"
        if cv2.imwrite(str(norm_path), normal_bgr):
            crops.append((zone_name, str(norm_path)))
        if cv2.imwrite(str(inv_path), inverted_bgr):
            crops.append((zone_name, str(inv_path)))

    return crops


def _has_weak_speech(clip: dict) -> bool:
    transcript = str(clip.get("transcript") or "").strip()
    if not transcript:
        return True
    try:
        from .clustering import has_meaningful_speech
        return not has_meaningful_speech(transcript)
    except Exception:
        return len(transcript.split()) < 3


def _merge_ocr_into_rationale(clip: dict, flags: dict[str, Any]) -> None:
    """Persist OCR text & flags inside clip['rationale'] JSON without clobbering existing fields."""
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

    payload["ocr_text"] = flags.get("text", "")
    payload["ocr_flags"] = flags
    if "telemetry_events" not in payload and clip.get("telemetry_events"):
        payload["telemetry_events"] = clip.get("telemetry_events")
    if "visual_state" not in payload and clip.get("visual_state"):
        payload["visual_state"] = clip.get("visual_state")
    clip["rationale"] = json.dumps(payload)


def extract_clip_hud_ocr(
    video_path: str,
    clips: list[dict],
    cancel_event: Optional[threading.Event] = None,
    max_clips: int = 12,
    game_skill: Optional[dict] = None,
) -> list[dict]:
    """Extract peak + start native-resolution HUD frames for clustered clips,
    crop 4 HUD zones with 2.5x INTER_CUBIC + dual CLAHE preprocessing, run batched
    local OCR, classify banners/death-screens/non-gameplay, and adjust clip scores."""
    if not clips:
        return clips
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    limit = max(0, min(len(clips), int(max_clips)))
    if limit == 0:
        return clips

    roi_zones = resolve_hud_roi_zones(game_skill)
    tmp_dir = Path(tempfile.mkdtemp(prefix="gp_hud_ocr_"))
    try:
        frame_requests: list[tuple[int, str]] = []
        clip_frame_tags: dict[int, list[str]] = {}

        for idx in range(limit):
            clip = clips[idx]
            start_ms = int(clip.get("start_time_ms", 0))
            end_ms = int(clip.get("end_time_ms", start_ms + int(clip.get("duration_ms", 10000))))
            peak_ms = int(clip.get("timestamp_ms", start_ms + max(0, end_ms - start_ms) // 2))
            peak_ms = max(start_ms, min(end_ms, peak_ms))
            probe_start_ms = start_ms + min(1200, max(0, (end_ms - start_ms) // 5))

            tags: list[str] = []
            peak_tag = f"clip_{idx}_peak"
            frame_requests.append((peak_ms, peak_tag))
            tags.append(peak_tag)

            if abs(peak_ms - probe_start_ms) >= 800:
                start_tag = f"clip_{idx}_start"
                frame_requests.append((probe_start_ms, start_tag))
                tags.append(start_tag)

            clip_frame_tags[idx] = tags

        tag_to_png = _extract_frames_to_png(
            video_path,
            frame_requests,
            tmp_dir,
            cancel_event=cancel_event,
        )

        # If real PNGs exist on disk, generate 4-zone preprocessed crops; otherwise
        # fall back to direct PNG paths (preserves backwards-compatible unit test mocks).
        clip_zone_paths: dict[int, list[tuple[str, str]]] = {}
        all_ocr_paths: list[str] = []
        used_zone_mode: dict[int, bool] = {}

        for idx in range(limit):
            zone_entries: list[tuple[str, str]] = []
            for tag in clip_frame_tags.get(idx, []):
                png_path = tag_to_png.get(tag)
                if not png_path:
                    continue
                cropped = _crop_frame_zones_to_pngs(png_path, tag, tmp_dir, roi_zones)
                if cropped:
                    zone_entries.extend(cropped)
            if zone_entries:
                clip_zone_paths[idx] = zone_entries
                used_zone_mode[idx] = True
                all_ocr_paths.extend(p for _, p in zone_entries)
            else:
                used_zone_mode[idx] = False
                for tag in clip_frame_tags.get(idx, []):
                    png_path = tag_to_png.get(tag)
                    if png_path:
                        all_ocr_paths.append(png_path)

        ocr_by_path = _run_local_ocr_batch(all_ocr_paths, cancel_event=cancel_event) if all_ocr_paths else {}

        for idx in range(limit):
            clip = clips[idx]
            if used_zone_mode.get(idx):
                zone_pieces: dict[str, list[str]] = {}
                zone_seen: dict[str, set[str]] = {}
                for z_name, z_png in clip_zone_paths.get(idx, []):
                    txt = str(ocr_by_path.get(z_png, "") or "").strip()
                    if not txt:
                        continue
                    seen = zone_seen.setdefault(z_name, set())
                    low = txt.lower()
                    if low not in seen:
                        seen.add(low)
                        zone_pieces.setdefault(z_name, []).append(txt)
                zone_texts = {z: " ".join(parts).strip() for z, parts in zone_pieces.items()}
                flags = classify_zone_ocr_texts(zone_texts)
            else:
                pieces: list[str] = []
                seen_lower: set[str] = set()
                for tag in clip_frame_tags.get(idx, []):
                    png_path = tag_to_png.get(tag)
                    if not png_path:
                        continue
                    txt = str(ocr_by_path.get(png_path, "") or "").strip()
                    if txt and txt.lower() not in seen_lower:
                        seen_lower.add(txt.lower())
                        pieces.append(txt)
                combined_text = " | ".join(pieces).strip()
                flags = classify_hud_ocr_text(combined_text)

            clip["ocr_text"] = flags["text"]
            clip["ocr_flags"] = flags
            _merge_ocr_into_rationale(clip, flags)

            has_telemetry = bool(clip.get("telemetry_events"))
            if flags["is_non_gameplay"] and not has_telemetry and _has_weak_speech(clip):
                moods = clip.get("mood_scores")
                if isinstance(moods, dict):
                    for k in list(moods.keys()):
                        try:
                            moods[k] = min(34, int(moods[k]))
                        except (TypeError, ValueError):
                            moods[k] = 30
                else:
                    clip["mood_scores"] = {"skill": 28, "funny": 28, "montage": 25, "viral": 28}
                try:
                    clip["composite_score"] = float(min(34.0, float(clip.get("composite_score", 30.0))))
                except (TypeError, ValueError):
                    clip["composite_score"] = 30.0
                clip["format_recommendation"] = "skip"
            elif flags["is_highlight_banner"] and not flags["is_death_screen"]:
                sigs = clip.get("signals")
                if isinstance(sigs, list):
                    if "ocr" not in sigs:
                        sigs.append("ocr")
                else:
                    clip["signals"] = ["ocr"]

                moods = clip.get("mood_scores")
                if isinstance(moods, dict):
                    for k in ("skill", "montage", "viral"):
                        if k in moods:
                            try:
                                moods[k] = min(100, int(moods[k]) + 8)
                            except (TypeError, ValueError):
                                pass
                    try:
                        clip["composite_score"] = float(
                            min(100.0, max(float(clip.get("composite_score", 0.0)) + 8.0, float(max(moods.values()))))
                        )
                    except (TypeError, ValueError):
                        pass
                else:
                    try:
                        clip["composite_score"] = float(min(100.0, float(clip.get("composite_score", 50.0)) + 8.0))
                    except (TypeError, ValueError):
                        clip["composite_score"] = 58.0

        return clips
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def filter_false_positives(candidates: list[dict], video_path: str) -> list[dict]:
    """Remove candidates that occur during killcam or spectating sequences (backwards-compatible)."""
    if not candidates:
        return candidates

    tmp_dir = Path(tempfile.mkdtemp(prefix="gp_ocr_fp_"))
    try:
        frame_requests = [
            (int(c.get("timestamp_ms", 0)), f"cand_{idx}")
            for idx, c in enumerate(candidates)
        ]
        tag_to_png = _extract_frames_to_png(video_path, frame_requests, tmp_dir)
        if not tag_to_png:
            return list(candidates)

        ocr_by_path = _run_local_ocr_batch(list(tag_to_png.values()))
        filtered: list[dict] = []
        for idx, candidate in enumerate(candidates):
            png_path = tag_to_png.get(f"cand_{idx}")
            if not png_path:
                filtered.append(candidate)
                continue
            text_joined = str(ocr_by_path.get(png_path, "") or "").lower()
            is_false_positive = any(kw in text_joined for kw in FILTER_KEYWORDS)
            if not is_false_positive:
                filtered.append(candidate)
        return filtered
    except Exception:
        return list(candidates)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
