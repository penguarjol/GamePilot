"""Zero-bloat local HUD & killfeed OCR engine.

Primary backend on Windows: native `Windows.Media.Ocr.OcrEngine` invoked in a single
batched PowerShell WinRT process (zero pip dependencies, zero bundle bloat).
Fallback backend: `rapidocr_onnxruntime` if installed.
Graceful no-op on platforms/environments where neither is available.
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

_POSITIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (kw, re.compile(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", re.IGNORECASE))
    for kw in POSITIVE_HUD_KEYWORDS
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


def classify_hud_ocr_text(text: str) -> dict[str, Any]:
    """Pure classifier for on-screen HUD/killfeed OCR text."""
    cleaned = " ".join(str(text or "").split()).strip()
    if not cleaned:
        return {
            "text": "",
            "positive_hits": [],
            "negative_hits": [],
            "is_non_gameplay": False,
            "is_highlight_banner": False,
        }

    positive_hits: list[str] = []
    for kw, pat in _POSITIVE_PATTERNS:
        if pat.search(cleaned):
            positive_hits.append(kw)

    negative_hits: list[str] = []
    for kw, pat in _NEGATIVE_PATTERNS:
        if pat.search(cleaned):
            negative_hits.append(kw)

    is_highlight_banner = bool(positive_hits)
    is_non_gameplay = bool(negative_hits) and not is_highlight_banner

    return {
        "text": cleaned,
        "positive_hits": positive_hits,
        "negative_hits": negative_hits,
        "is_non_gameplay": is_non_gameplay,
        "is_highlight_banner": is_highlight_banner,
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
        # Extract JSON object in case PowerShell emitted any leading noise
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


def _run_rapidocr_batch(
    image_paths: list[str],
    cancel_event: Optional[threading.Event] = None,
) -> Optional[dict[str, str]]:
    """Fallback local OCR using rapidocr_onnxruntime if installed."""
    if not image_paths:
        return {}
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
    except Exception:
        return None

    try:
        engine = RapidOCR()
        out: dict[str, str] = {}
        for p in image_paths:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Cancelled by user")
            res, _ = engine(p)
            if not res:
                out[p] = ""
                continue
            lines = [str(item[1]).strip() for item in res if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[1]).strip()]
            out[p] = " ".join(lines).strip()
        return out
    except InterruptedError:
        raise
    except Exception:
        return None


def _run_local_ocr_batch(
    image_paths: list[str],
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, str]:
    """Run local batched OCR: Windows WinRT primary, RapidOCR fallback, graceful empty no-op."""
    if not image_paths:
        return {}
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    if sys.platform == "win32":
        win_res = _run_windows_winrt_ocr_batch(image_paths, cancel_event=cancel_event)
        if win_res is not None:
            return win_res

    rapid_res = _run_rapidocr_batch(image_paths, cancel_event=cancel_event)
    if rapid_res is not None:
        return rapid_res

    return {p: "" for p in image_paths}


def _extract_frames_to_png(
    video_path: str,
    timestamps_ms: list[tuple[int, str]],
    out_dir: Path,
    max_width: int = 1280,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, str]:
    """Extract frames at requested timestamps to PNG files in out_dir. Returns {tag: png_path}."""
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
            h, w = frame.shape[:2]
            if w > max_width and w > 0:
                scale = max_width / float(w)
                frame = cv2.resize(frame, (max_width, max(1, int(round(h * scale)))))
            png_path = out_dir / f"{tag}.png"
            if cv2.imwrite(str(png_path), frame):
                extracted[tag] = str(png_path)
    finally:
        cap.release()
    return extracted


def _has_weak_speech(clip: dict) -> bool:
    transcript = str(clip.get("transcript") or "").strip()
    if not transcript:
        return True
    try:
        from .clustering import has_meaningful_speech
        return not has_meaningful_speech(transcript)
    except Exception:
        return len(transcript.split()) < 3


def extract_clip_hud_ocr(
    video_path: str,
    clips: list[dict],
    cancel_event: Optional[threading.Event] = None,
    max_clips: int = 12,
) -> list[dict]:
    """Extract peak + start HUD frames for clustered clips, run batched local OCR,
    classify banners/non-gameplay screens, and adjust clip signals/scores cleanly."""
    if not clips:
        return clips
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    limit = max(0, min(len(clips), int(max_clips)))
    if limit == 0:
        return clips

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
        png_paths = list(tag_to_png.values())
        ocr_by_path = _run_local_ocr_batch(png_paths, cancel_event=cancel_event) if png_paths else {}

        for idx in range(limit):
            clip = clips[idx]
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
            elif flags["is_highlight_banner"]:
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
