"""
GamePilot Clipper Sidecar — FastAPI server for ML-powered clip detection and processing.

Runs on localhost with an ephemeral port. Tauri manages the lifecycle.
Authentication via per-launch token passed as a CLI argument.
"""

import argparse
import inspect
import json
import os
import signal
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from runtime import (
    DEFAULT_STANDALONE_PORT,
    prepend_bundled_bin_to_path,
    resource_dir,
    start_parent_watchdog,
)


LAUNCH_TOKEN: Optional[str] = None
PARENT_PID: Optional[int] = None


# ── Request / Response Models ────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status: str = "ready"
    version: str = "0.1.0"
    pid: int = 0
    uptime_s: float = 0.0
    models_loaded: list[str] = []


class DetectRequest(BaseModel):
    video_path: str
    game_id: Optional[str] = None
    signals: list[str] = Field(
        default=["audio", "scene", "whisper"],
        description="Which detection signals to run: audio, scene, whisper, yolo, ocr",
    )
    frame_skip: int = Field(default=10, ge=1, le=100)
    ollama_url: Optional[str] = None
    ollama_model: str = "qwen3:8b"
    clip_output_dir: Optional[str] = None
    feedback_context: Optional[dict] = None
    skill_name: Optional[str] = None
    skill_prompt: Optional[str] = None
    checkpoint_dir: Optional[str] = None
    smart_whisper: bool = True
    game_skill_md: Optional[str] = None
    telemetry_events: Optional[list[dict]] = None
    viral_benchmark: Optional[dict] = None
    vision_model: Optional[str] = None
    auto_stickers_sfx: bool = False
    giphy_api_key: Optional[str] = None
    brand_preset: Optional[dict] = None
    speaker_profiles: Optional[list[dict]] = None
    voiceprint_path: Optional[str] = None
    caption_color_mode: str = "simple"
    custom_glossary: Optional[str] = None
    proofread_captions: bool = True
    enable_ocr: bool = True
    ranker_state: Optional[dict] = None
    ai_provider: str = "local"
    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-helium"
    use_decision_model: bool = False


class DetectResponse(BaseModel):
    video_path: str
    duration_ms: int = 0
    candidates: list[dict] = []
    signals_used: list[str] = []
    processing_time_s: float = 0.0
    device: str = "CPU"


class ProcessRequest(BaseModel):
    video_path: str
    start_ms: int
    end_ms: int
    output_path: Optional[str] = None
    format: str = "mp4"
    vertical_crop: bool = False
    crop_x: float = 0.5
    burn_captions: bool = False
    caption_style: str = "bold"
    caption_segments: Optional[list[dict]] = None
    voice_mod: Optional[str] = None
    transition: str = "cut"
    zoom_peak_s: Optional[float] = None
    playback_speed: float = 1.0
    track_volumes: Optional[list[dict]] = None
    overlays: Optional[list[dict]] = None
    normalize_audio: bool = False
    codec: str = "h264"
    quality: str = "original"
    zoom_timestamps: Optional[list[dict]] = None
    speed_segments: Optional[list[dict]] = None
    vertical_layout: str = "center"
    trim_start_ms: Optional[int] = None
    trim_end_ms: Optional[int] = None
    music_path: Optional[str] = None
    music_volume: float = 0.25
    auto_duck_music: bool = True
    normalize_lufs: bool = False
    discord_fit: bool = False
    watermark_text: Optional[str] = None
    watermark_pos: str = "bottom_right"
    meme_text: Optional[str] = None
    meme_text_start_s: Optional[float] = None
    speaker_profiles: Optional[list[dict]] = None
    camera_shake: bool = False


class ProcessResponse(BaseModel):
    output_path: str
    duration_ms: int = 0
    format: str = "mp4"


class TranscribeRequest(BaseModel):
    video_path: str
    language: Optional[str] = None
    word_timestamps: bool = True


class TranscribeResponse(BaseModel):
    text: str = ""
    segments: list[dict] = []
    words: list[dict] = []
    language: str = ""
    processing_time_s: float = 0.0


# ── Auth ─────────────────────────────────────────────────────────────────────

async def verify_token(authorization: Optional[str] = Header(None)):
    if LAUNCH_TOKEN is None:
        return
    if authorization != LAUNCH_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid launch token")


# ── Parent Process Watchdog ──────────────────────────────────────────────────

_start_time = time.time()


# ── App ──────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    start_parent_watchdog(PARENT_PID)
    try:
        import threading
        from processing.compilation import prewarm_audio_models
        threading.Thread(target=prewarm_audio_models, daemon=True, name="librosa-prewarm").start()
    except Exception:
        pass
    yield


app = FastAPI(title="GamePilot Clipper Sidecar", version="0.1.0", lifespan=lifespan)


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse(
        status="ready",
        pid=os.getpid(),
        uptime_s=round(time.time() - _start_time, 2),
        models_loaded=[],
    )


def _filter_kwargs_for_callable(fn, kwargs: dict) -> dict:
    """Pass only keyword arguments accepted by fn unless fn accepts **kwargs."""
    params = inspect.signature(fn).parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(kwargs)
    return {k: v for k, v in kwargs.items() if k in params}


def _detect_kwargs(req: DetectRequest, **extra) -> dict:
    payload = {
        "video_path": req.video_path,
        "game_id": req.game_id,
        "signals": req.signals,
        "frame_skip": req.frame_skip,
        "ollama_url": req.ollama_url,
        "ollama_model": req.ollama_model,
        "clip_output_dir": req.clip_output_dir,
        "feedback_context": req.feedback_context,
        "skill_name": req.skill_name,
        "skill_prompt": req.skill_prompt,
        "checkpoint_dir": req.checkpoint_dir,
        "smart_whisper": req.smart_whisper,
        "game_skill_md": req.game_skill_md,
        "telemetry_events": req.telemetry_events,
        "viral_benchmark": req.viral_benchmark,
        "vision_model": req.vision_model,
        "auto_stickers_sfx": req.auto_stickers_sfx,
        "giphy_api_key": req.giphy_api_key,
        "brand_preset": req.brand_preset,
        "speaker_profiles": req.speaker_profiles,
        "voiceprint_path": req.voiceprint_path,
        "caption_color_mode": req.caption_color_mode,
        "custom_glossary": req.custom_glossary,
        "proofread_captions": req.proofread_captions,
        "enable_ocr": req.enable_ocr,
        "ranker_state": req.ranker_state,
        "ai_provider": req.ai_provider,
        "gemini_api_key": req.gemini_api_key,
        "gemini_model": req.gemini_model,
        "use_decision_model": req.use_decision_model,
    }
    payload.update(extra)
    return payload


@app.post("/detect", response_model=DetectResponse, dependencies=[Depends(verify_token)])
async def detect(req: DetectRequest):
    t0 = time.time()
    from detection.composite import run_detection

    kwargs = _filter_kwargs_for_callable(run_detection, _detect_kwargs(req))
    result = await run_detection(**kwargs)
    result["processing_time_s"] = round(time.time() - t0, 3)
    return DetectResponse(**result)


# ── Async Detection Tasks (Real-Time Progress + Cancellation) ────────────────

import threading
import uuid

_DETECT_TASKS: dict[str, dict] = {}
_DETECT_TASKS_LOCK = threading.Lock()


def _prune_old_tasks() -> None:
    """Keep memory bounded by pruning finished tasks older than 1 hour."""
    now = time.time()
    with _DETECT_TASKS_LOCK:
        stale = [
            tid for tid, t in _DETECT_TASKS.items()
            if t.get("status") != "running" and (now - t.get("updated_at", now)) > 3600
        ]
        for tid in stale:
            _DETECT_TASKS.pop(tid, None)


@app.post("/detect/start", dependencies=[Depends(verify_token)])
async def detect_start(req: DetectRequest):
    import asyncio
    from detection.composite import run_detection

    _prune_old_tasks()
    task_id = str(uuid.uuid4())
    cancel_event = threading.Event()
    started_at = time.time()

    with _DETECT_TASKS_LOCK:
        _DETECT_TASKS[task_id] = {
            "task_id": task_id,
            "status": "running",
            "stage": "starting",
            "progress": 0.0,
            "detail": "Starting highlight detection...",
            "device": None,
            "candidates_found": 0,
            "started_at": started_at,
            "updated_at": started_at,
            "result": None,
            "error": None,
            "_cancel_event": cancel_event,
        }

    def _progress_cb(stage: str, progress: float, detail: str, device: Optional[str], cands: int) -> None:
        if cancel_event.is_set():
            return
        with _DETECT_TASKS_LOCK:
            task = _DETECT_TASKS.get(task_id)
            if task and task["status"] == "running":
                task["stage"] = stage
                task["progress"] = round(progress, 4)
                task["detail"] = detail
                if device:
                    task["device"] = device
                task["candidates_found"] = cands
                task["updated_at"] = time.time()

    async def _runner() -> None:
        try:
            kwargs = _filter_kwargs_for_callable(
                run_detection,
                _detect_kwargs(req, progress_cb=_progress_cb, cancel_event=cancel_event),
            )
            result = await run_detection(**kwargs)
            result["processing_time_s"] = round(time.time() - started_at, 3)
            with _DETECT_TASKS_LOCK:
                task = _DETECT_TASKS.get(task_id)
                if task:
                    task["status"] = "done"
                    task["stage"] = "done"
                    task["progress"] = 1.0
                    task["detail"] = f"Complete ({len(result.get('candidates', []))} candidates)"
                    task["device"] = result.get("device") or task.get("device")
                    task["candidates_found"] = len(result.get("candidates", []))
                    task["result"] = result
                    task["updated_at"] = time.time()
        except InterruptedError:
            with _DETECT_TASKS_LOCK:
                task = _DETECT_TASKS.get(task_id)
                if task:
                    task["status"] = "cancelled"
                    task["stage"] = "cancelled"
                    task["detail"] = "Cancelled by user"
                    task["error"] = "Cancelled by user"
                    task["updated_at"] = time.time()
        except Exception as exc:
            with _DETECT_TASKS_LOCK:
                task = _DETECT_TASKS.get(task_id)
                if task:
                    task["status"] = "failed"
                    task["stage"] = "failed"
                    task["detail"] = str(exc)
                    task["error"] = str(exc)
                    task["updated_at"] = time.time()

    asyncio.create_task(_runner())
    return {"task_id": task_id}


@app.get("/detect/status/{task_id}", dependencies=[Depends(verify_token)])
async def detect_status(task_id: str):
    with _DETECT_TASKS_LOCK:
        task = _DETECT_TASKS.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Detection task not found")
        return {
            "task_id": task["task_id"],
            "status": task["status"],
            "stage": task["stage"],
            "progress": task["progress"],
            "detail": task["detail"],
            "device": task["device"],
            "candidates_found": task["candidates_found"],
            "elapsed_s": round(time.time() - task["started_at"], 1),
            "result": task["result"],
            "error": task["error"],
        }


@app.post("/detect/cancel/{task_id}", dependencies=[Depends(verify_token)])
async def detect_cancel(task_id: str):
    with _DETECT_TASKS_LOCK:
        task = _DETECT_TASKS.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Detection task not found")
        task["_cancel_event"].set()
        if task["status"] == "running":
            task["detail"] = "Cancelling..."
    return {"status": "cancelling", "task_id": task_id}


@app.post("/process", response_model=ProcessResponse, dependencies=[Depends(verify_token)])
async def process_clip(req: ProcessRequest):
    from processing.clip import extract_clip

    result = await extract_clip(
        video_path=req.video_path,
        start_ms=req.start_ms,
        end_ms=req.end_ms,
        output_path=req.output_path,
        fmt=req.format,
        vertical_crop=req.vertical_crop,
        crop_x=req.crop_x,
        burn_captions=req.burn_captions,
        caption_style=req.caption_style,
        caption_segments=req.caption_segments,
        voice_mod=req.voice_mod,
        transition=req.transition,
        zoom_peak_s=req.zoom_peak_s,
        playback_speed=req.playback_speed,
        track_volumes=req.track_volumes,
        overlays=req.overlays,
        normalize_audio=req.normalize_audio,
        codec=req.codec,
        quality=req.quality,
        vertical_layout=req.vertical_layout,
        trim_start_ms=req.trim_start_ms,
        trim_end_ms=req.trim_end_ms,
        music_path=req.music_path,
        music_volume=req.music_volume,
        auto_duck_music=req.auto_duck_music,
        normalize_lufs=req.normalize_lufs,
        discord_fit=req.discord_fit,
        watermark_text=req.watermark_text,
        watermark_pos=req.watermark_pos,
        meme_text=req.meme_text,
        meme_text_start_s=req.meme_text_start_s,
        speaker_profiles=req.speaker_profiles,
        camera_shake=req.camera_shake,
    )
    return ProcessResponse(**result)


class CleanupRequest(BaseModel):
    ollama_url: Optional[str] = "http://localhost:11434"


@app.post("/cleanup", dependencies=[Depends(verify_token)])
async def cleanup_resources(req: Optional[CleanupRequest] = None):
    import asyncio
    from detection.whisper_detect import unload_whisper_model
    from detection.llm_scorer import unload_ollama_model

    whisper_freed = await asyncio.to_thread(unload_whisper_model)
    ollama_url = (req.ollama_url if req and req.ollama_url else "http://localhost:11434")
    ollama_unloaded = await asyncio.to_thread(unload_ollama_model, ollama_url, None)
    return {
        "status": "cleaned",
        "whisper_freed": whisper_freed,
        "ollama_unloaded": ollama_unloaded,
    }


class AudioTracksRequest(BaseModel):
    video_path: str
    start_ms: int
    end_ms: int
    output_dir: str
    clip_id: str


@app.post("/audio-tracks", dependencies=[Depends(verify_token)])
async def audio_tracks_endpoint(req: AudioTracksRequest):
    import asyncio
    from processing.clip import extract_audio_tracks_for_clip

    tracks = await asyncio.to_thread(
        extract_audio_tracks_for_clip,
        req.video_path,
        req.start_ms,
        req.end_ms,
        req.output_dir,
        req.clip_id,
    )
    return {"tracks": tracks}


@app.post("/render-preview", dependencies=[Depends(verify_token)])
@app.post("/preview", dependencies=[Depends(verify_token)])
async def render_preview_endpoint(req: ProcessRequest):
    import asyncio
    import tempfile
    from processing.clip import render_clip_with_edits

    out = req.output_path or str(Path(tempfile.mktemp(suffix=".mp4", prefix="gp_prev_")))
    result = await asyncio.to_thread(
        render_clip_with_edits,
        video_path=req.video_path,
        start_ms=req.start_ms,
        end_ms=req.end_ms,
        output_path=out,
        vertical_crop=req.vertical_crop,
        crop_x=req.crop_x,
        burn_captions=req.burn_captions,
        caption_style=req.caption_style,
        caption_segments=req.caption_segments,
        voice_mod=req.voice_mod,
        transition=req.transition,
        zoom_peak_s=req.zoom_peak_s,
        playback_speed=req.playback_speed,
        track_volumes=req.track_volumes,
        overlays=req.overlays,
        normalize_audio=req.normalize_audio,
        codec="h264",
        quality=req.quality,
        vertical_layout=req.vertical_layout,
        trim_start_ms=req.trim_start_ms,
        trim_end_ms=req.trim_end_ms,
        music_path=req.music_path,
        music_volume=req.music_volume,
        auto_duck_music=req.auto_duck_music,
        normalize_lufs=req.normalize_lufs,
        discord_fit=req.discord_fit,
        watermark_text=req.watermark_text,
        watermark_pos=req.watermark_pos,
        meme_text=req.meme_text,
        meme_text_start_s=req.meme_text_start_s,
        speaker_profiles=req.speaker_profiles,
        camera_shake=req.camera_shake,
    )
    return {"preview_path": result["output_path"], "duration_ms": result["duration_ms"]}


@app.post("/transcribe", response_model=TranscribeResponse, dependencies=[Depends(verify_token)])
async def transcribe(req: TranscribeRequest):
    t0 = time.time()
    from detection.whisper_detect import transcribe_video

    result = await transcribe_video(
        video_path=req.video_path,
        language=req.language,
        word_timestamps=req.word_timestamps,
    )
    result["processing_time_s"] = round(time.time() - t0, 3)
    return TranscribeResponse(**result)


# ── Export ───────────────────────────────────────────────────────────────────

class ExportRequest(BaseModel):
    video_path: str
    start_ms: int
    end_ms: int
    output_path: Optional[str] = None
    format: str = "mp4"
    vertical_crop: bool = False
    burn_captions: bool = False


@app.post("/export", dependencies=[Depends(verify_token)])
async def export_clip(req: ExportRequest):
    from processing.clip import extract_clip

    result = await extract_clip(
        video_path=req.video_path,
        start_ms=req.start_ms,
        end_ms=req.end_ms,
        output_path=req.output_path,
        fmt=req.format,
        vertical_crop=req.vertical_crop,
        burn_captions=req.burn_captions,
    )
    return result


# ── Thumbnails ───────────────────────────────────────────────────────────────

class ThumbnailRequest(BaseModel):
    video_path: str
    fps: float = 1.0
    thumb_width: int = 160
    columns: int = 10


@app.post("/thumbnail-strip", dependencies=[Depends(verify_token)])
async def thumbnail_strip(req: ThumbnailRequest):
    import asyncio
    from pathlib import Path

    video = Path(req.video_path)
    output = video.parent / f"{video.stem}_sprites.jpg"

    def _generate():
        from processing.effects import generate_sprite_sheet
        return generate_sprite_sheet(
            str(video), str(output),
            fps=req.fps, thumb_width=req.thumb_width, columns=req.columns,
        )

    result_path = await asyncio.to_thread(_generate)
    return {"sprite_sheet": result_path, "thumb_width": req.thumb_width, "columns": req.columns}


# ── Preview Effect ───────────────────────────────────────────────────────────

class PreviewEffectRequest(BaseModel):
    video_path: str
    effect_type: str
    preset: str
    duration_s: float = 5.0


@app.post("/preview-effect", dependencies=[Depends(verify_token)])
async def preview_effect_endpoint(req: PreviewEffectRequest):
    import asyncio
    import tempfile
    from pathlib import Path

    output = Path(tempfile.mktemp(suffix=".mp4"))

    def _render():
        if req.effect_type == "voice_mod":
            from processing.effects import apply_voice_mod
            return apply_voice_mod(req.video_path, str(output), req.preset)
        elif req.effect_type == "speed":
            from processing.effects import apply_speed_change
            return apply_speed_change(req.video_path, str(output), 0, req.duration_s, float(req.preset))
        else:
            return str(output)

    result_path = await asyncio.to_thread(_render)
    return {"preview_path": result_path}


# ── Models ───────────────────────────────────────────────────────────────────

@app.get("/models", dependencies=[Depends(verify_token)])
async def list_models():
    from pathlib import Path

    models_dir = Path(__file__).parent / "models"
    models = []

    whisper_cache = Path.home() / ".cache" / "huggingface" / "hub"
    whisper_ready = any(whisper_cache.glob("models--Systran--faster-whisper*")) if whisper_cache.exists() else False
    models.append({"name": "faster-whisper-large-v3", "status": "ready" if whisper_ready else "not_downloaded", "size": "3.1 GB"})

    for pt_file in models_dir.glob("*.pt"):
        models.append({"name": pt_file.stem, "status": "ready", "size": f"{pt_file.stat().st_size / 1e6:.0f} MB"})

    for onnx_file in models_dir.glob("*.onnx"):
        models.append({"name": onnx_file.stem, "status": "ready", "size": f"{onnx_file.stat().st_size / 1e6:.0f} MB"})

    return {"models": models}


class ModelDownloadRequest(BaseModel):
    model_name: str


@app.post("/models/download", dependencies=[Depends(verify_token)])
async def download_model_endpoint(req: ModelDownloadRequest):
    import asyncio

    if req.model_name == "faster-whisper-large-v3":
        def _download():
            from faster_whisper import WhisperModel
            WhisperModel("large-v3", device="cpu", compute_type="int8")
            return "ok"
        await asyncio.to_thread(_download)
        return {"status": "downloaded", "model": req.model_name}

    return {"status": "unknown_model", "model": req.model_name}


# ── Beat Detection ────────────────────────────────────────────────────────────

class BeatDetectRequest(BaseModel):
    video_path: str


@app.post("/beat-detect", dependencies=[Depends(verify_token)])
async def beat_detect(req: BeatDetectRequest):
    import asyncio

    def _detect():
        import subprocess
        import tempfile
        from pathlib import Path

        import librosa
        import numpy as np

        wav_path = Path(tempfile.mktemp(suffix=".wav"))
        try:
            subprocess.run(
                ["ffmpeg", "-i", req.video_path, "-vn", "-acodec", "pcm_s16le",
                 "-ar", "22050", "-ac", "1", str(wav_path), "-y"],
                capture_output=True, check=True,
            )
            y, sr = librosa.load(str(wav_path), sr=22050, mono=True)
            tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
            beat_times = librosa.frames_to_time(beat_frames, sr=sr).tolist()

            rms = librosa.feature.rms(y=y)[0]
            rms_times = librosa.frames_to_time(range(len(rms)), sr=sr)
            threshold = float(np.percentile(rms, 90))
            energy_peaks = [float(t) for t, r in zip(rms_times, rms) if r > threshold]

            return {
                "bpm": float(tempo) if not hasattr(tempo, '__len__') else float(tempo[0]),
                "beat_timestamps": [round(t, 3) for t in beat_times],
                "energy_timestamps": [round(t, 3) for t in energy_peaks[:50]],
            }
        finally:
            wav_path.unlink(missing_ok=True)

    result = await asyncio.to_thread(_detect)
    return result


# ── Dead Air Detection ───────────────────────────────────────────────────────

class DeadAirRequest(BaseModel):
    video_path: str
    threshold_db: float = -35.0
    min_duration_s: float = 3.0


@app.post("/dead-air", dependencies=[Depends(verify_token)])
async def dead_air_detect(req: DeadAirRequest):
    import asyncio

    def _detect():
        import subprocess
        import tempfile
        from pathlib import Path

        import librosa
        import numpy as np

        wav_path = Path(tempfile.mktemp(suffix=".wav"))
        try:
            subprocess.run(
                ["ffmpeg", "-i", req.video_path, "-vn", "-acodec", "pcm_s16le",
                 "-ar", "22050", "-ac", "1", str(wav_path), "-y"],
                capture_output=True, check=True,
            )
            y, sr = librosa.load(str(wav_path), sr=22050, mono=True)
            rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=512)[0]
            rms_db = librosa.amplitude_to_db(rms, ref=np.max)
            times = librosa.frames_to_time(range(len(rms_db)), sr=sr, hop_length=512)

            segments = []
            in_silence = False
            start = 0.0
            for t, db_val in zip(times, rms_db):
                if db_val < req.threshold_db:
                    if not in_silence:
                        start = float(t)
                        in_silence = True
                else:
                    if in_silence:
                        dur = float(t) - start
                        if dur >= req.min_duration_s:
                            segments.append({"start_s": round(start, 2), "end_s": round(float(t), 2), "duration_s": round(dur, 2)})
                        in_silence = False
            if in_silence:
                dur = float(times[-1]) - start
                if dur >= req.min_duration_s:
                    segments.append({"start_s": round(start, 2), "end_s": round(float(times[-1]), 2), "duration_s": round(dur, 2)})

            return {"segments": segments, "total_dead_air_s": round(sum(s["duration_s"] for s in segments), 2)}
        finally:
            wav_path.unlink(missing_ok=True)

    result = await asyncio.to_thread(_detect)
    return result


# ── Sound Effects ────────────────────────────────────────────────────────────

@app.get("/sfx", dependencies=[Depends(verify_token)])
async def list_sfx():
    sfx_dir = resource_dir(__file__) / "sfx"
    if not sfx_dir.exists():
        return {"sounds": []}
    sounds = []
    for f in sorted(sfx_dir.glob("*.wav")) + sorted(sfx_dir.glob("*.mp3")):
        sounds.append({
            "id": f.stem,
            "name": f.stem.replace("_", " ").title(),
            "filename": f.name,
            "path": str(f),
            "size_kb": round(f.stat().st_size / 1024, 1),
        })
    return {"sounds": sounds}


# ── Game Skills, Montage Compilation, Peak Thumbnail & Zero-Key Assets ───────

class SkillGenerateRequest(BaseModel):
    game_id: str
    game_name: Optional[str] = None
    ollama_url: Optional[str] = None
    ollama_model: str = "qwen3:8b"
    viral_benchmark: Optional[dict] = None


class SkillEvolveRequest(BaseModel):
    game_id: str
    current_markdown: Optional[str] = None
    current_skill_md: Optional[str] = None
    feedback_context: Optional[dict] = None
    feedback_summary: Optional[dict] = None
    approved_clips: Optional[list[dict]] = None
    rejected_clips: Optional[list[dict]] = None
    ollama_url: Optional[str] = None
    ollama_model: str = "qwen3:8b"


class AgenticSkillReviseRequest(BaseModel):
    game_id: str
    current_markdown: Optional[str] = None
    current_skill_md: Optional[str] = None
    feedback_summary: Optional[dict] = None
    feedback_context: Optional[dict] = None
    graded_clips: Optional[list[dict]] = None
    ollama_url: Optional[str] = None
    ollama_model: str = "qwen3:8b"


class CompileRequest(BaseModel):
    clip_paths: list[str]
    output_path: str
    transition: str = "fade"
    transition_duration: float = 0.4
    title_card: Optional[str] = None
    title_card_duration_s: float = 2.0
    title_card_style: str = "cinematic"
    normalize_lufs: bool = True
    music_path: Optional[str] = None
    beat_sync: bool = False
    speed_ramp: bool = False
    clip_impacts_ms: Optional[list[int]] = None
    spring_fx: bool = False
    synth_audio_fx: bool = False


class VoiceEnrollRequest(BaseModel):
    audio_path: Optional[str] = None
    audio_base64: Optional[str] = None
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None
    save_path: Optional[str] = None


class PeakThumbnailRequest(BaseModel):
    video_path: str
    start_ms: int
    end_ms: int
    output_path: str


class ViralThumbnailRequest(BaseModel):
    video_path: str
    start_ms: int
    end_ms: int
    output_dir: str
    hook_text: Optional[str] = None
    game_label: Optional[str] = None
    ollama_url: Optional[str] = None
    ollama_model: str = "qwen3:8b"
    clip_title: Optional[str] = None
    transcript: Optional[str] = None


@app.post("/skills/generate", dependencies=[Depends(verify_token)])
async def generate_skill_endpoint(req: SkillGenerateRequest):
    import asyncio
    from detection.game_skills import generate_game_skill

    kwargs = _filter_kwargs_for_callable(
        generate_game_skill,
        {
            "game_id": req.game_id,
            "game_name": req.game_name,
            "ollama_url": req.ollama_url,
            "ollama_model": req.ollama_model,
            "viral_benchmark": req.viral_benchmark,
        },
    )
    if inspect.iscoroutinefunction(generate_game_skill):
        return await generate_game_skill(**kwargs)
    return await asyncio.to_thread(generate_game_skill, **kwargs)


@app.post("/skills/evolve", dependencies=[Depends(verify_token)])
async def evolve_skill_endpoint(req: SkillEvolveRequest):
    import asyncio
    from detection.game_skills import evolve_game_skill

    current_md = req.current_markdown if req.current_markdown is not None else (req.current_skill_md or "")
    fb_ctx = dict(req.feedback_context or req.feedback_summary or {})
    if req.approved_clips is not None and "approved_examples" not in fb_ctx:
        fb_ctx["approved_examples"] = req.approved_clips
    if req.rejected_clips is not None and "rejected_examples" not in fb_ctx:
        fb_ctx["rejected_examples"] = req.rejected_clips

    kwargs = _filter_kwargs_for_callable(
        evolve_game_skill,
        {
            "game_id": req.game_id,
            "current_markdown": current_md,
            "feedback_context": fb_ctx or None,
            "ollama_url": req.ollama_url,
            "ollama_model": req.ollama_model,
        },
    )
    if inspect.iscoroutinefunction(evolve_game_skill):
        return await evolve_game_skill(**kwargs)
    return await asyncio.to_thread(evolve_game_skill, **kwargs)


@app.post("/skills/agentic-revise", dependencies=[Depends(verify_token)])
async def agentic_revise_skill_endpoint(req: AgenticSkillReviseRequest):
    import asyncio
    from detection.game_skills import run_agentic_skill_revision

    current_md = req.current_markdown if req.current_markdown is not None else (req.current_skill_md or "")
    fb_summary = req.feedback_summary if req.feedback_summary is not None else req.feedback_context

    kwargs = _filter_kwargs_for_callable(
        run_agentic_skill_revision,
        {
            "game_id": req.game_id,
            "current_markdown": current_md,
            "feedback_summary": fb_summary,
            "graded_clips": req.graded_clips,
            "ollama_url": req.ollama_url,
            "ollama_model": req.ollama_model,
        },
    )
    if inspect.iscoroutinefunction(run_agentic_skill_revision):
        return await run_agentic_skill_revision(**kwargs)
    return await asyncio.to_thread(run_agentic_skill_revision, **kwargs)


@app.post("/compile", dependencies=[Depends(verify_token)])
async def compile_montage_endpoint(req: CompileRequest):
    import asyncio
    from processing.compilation import build_themed_compilation

    try:
        return await asyncio.to_thread(
            build_themed_compilation,
            clip_paths=req.clip_paths,
            output_path=req.output_path,
            transition=req.transition,
            transition_duration=req.transition_duration,
            title_card=req.title_card,
            title_card_duration_s=req.title_card_duration_s,
            title_card_style=req.title_card_style,
            normalize_lufs=req.normalize_lufs,
            music_path=req.music_path,
            beat_sync=req.beat_sync,
            speed_ramp=req.speed_ramp,
            clip_impacts_ms=req.clip_impacts_ms,
            spring_fx=req.spring_fx,
            synth_audio_fx=req.synth_audio_fx,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/thumbnail/peak", dependencies=[Depends(verify_token)])
async def peak_thumbnail_endpoint(req: PeakThumbnailRequest):
    import asyncio
    from processing.clip import extract_peak_thumbnail

    return await asyncio.to_thread(
        extract_peak_thumbnail,
        video_path=req.video_path,
        start_ms=req.start_ms,
        end_ms=req.end_ms,
        output_path=req.output_path,
    )


@app.post("/thumbnail/viral", dependencies=[Depends(verify_token)])
async def viral_thumbnail_endpoint(req: ViralThumbnailRequest):
    import asyncio
    from processing.thumbnail import generate_viral_thumbnails

    return await asyncio.to_thread(
        generate_viral_thumbnails,
        video_path=req.video_path,
        start_ms=req.start_ms,
        end_ms=req.end_ms,
        output_dir=req.output_dir,
        hook_text=req.hook_text,
        game_label=req.game_label,
        ollama_url=req.ollama_url,
        ollama_model=req.ollama_model,
        clip_title=req.clip_title,
        transcript=req.transcript,
    )


@app.get("/assets/native", dependencies=[Depends(verify_token)])
async def native_assets_endpoint(
    stickers_dir: Optional[str] = None,
    sfx_dir: Optional[str] = None,
    music_dir: Optional[str] = None,
    vfx_dir: Optional[str] = None,
):
    from processing.native_assets import list_native_assets

    return list_native_assets(
        stickers_dir=stickers_dir,
        sfx_dir=sfx_dir,
        music_dir=music_dir,
        vfx_dir=vfx_dir,
    )


@app.post("/voice/enroll", dependencies=[Depends(verify_token)])
async def voice_enroll_endpoint(req: VoiceEnrollRequest):
    import asyncio
    from detection.diarization import extract_voiceprint

    try:
        return await asyncio.to_thread(
            extract_voiceprint,
            audio_path=req.audio_path,
            audio_base64=req.audio_base64,
            start_ms=req.start_ms,
            end_ms=req.end_ms,
            save_path=req.save_path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Grouped-CV Backtest & Personalized Ranker Training ───────────────────────

class EvalBacktestRequest(BaseModel):
    db_path: Optional[str] = None
    game_id: Optional[str] = None
    n_repeats: int = Field(default=5, ge=1, le=20)
    n_boot: int = Field(default=1000, ge=50, le=5000)


class RankerTrainRequest(BaseModel):
    db_path: Optional[str] = None
    game_id: Optional[str] = None
    clips: Optional[list[dict]] = None
    labels: Optional[list[int]] = None
    game_ids: Optional[list[str]] = None
    groups: Optional[list[str]] = None


class SuggestReviewNoteRequest(BaseModel):
    clip: dict
    verdict: str = "reject"
    ollama_url: Optional[str] = None
    ollama_model: str = "qwen3:8b"


class AnalyzeMusicRequest(BaseModel):
    music_path: str


@app.post("/clips/suggest-review-note", dependencies=[Depends(verify_token)])
async def suggest_review_note_endpoint(req: SuggestReviewNoteRequest):
    import asyncio
    from detection.llm_scorer import suggest_review_note

    return await asyncio.to_thread(
        suggest_review_note,
        clip=req.clip,
        verdict=req.verdict,
        ollama_url=req.ollama_url,
        ollama_model=req.ollama_model,
    )


@app.post("/audio/analyze-music", dependencies=[Depends(verify_token)])
async def analyze_music_endpoint(req: AnalyzeMusicRequest):
    import asyncio
    from processing.compilation import analyze_music_track

    try:
        return await asyncio.to_thread(analyze_music_track, req.music_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/eval/backtest", dependencies=[Depends(verify_token)])
async def eval_backtest_endpoint(req: EvalBacktestRequest):
    import asyncio
    from eval.run_backtest import run_backtest

    try:
        return await asyncio.to_thread(
            run_backtest,
            db_path=req.db_path,
            game_id=req.game_id,
            n_repeats=req.n_repeats,
            n_boot=req.n_boot,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/ranker/train", dependencies=[Depends(verify_token)])
async def ranker_train_endpoint(req: RankerTrainRequest):
    import asyncio

    try:
        if req.clips is not None and req.labels is not None:
            from detection.ranker import PersonalizedClipRanker

            def _fit_inline() -> dict:
                ranker = PersonalizedClipRanker()
                ranker.fit(
                    req.clips,
                    req.labels,
                    game_ids=req.game_ids,
                    groups=req.groups,
                )
                return {
                    "model": ranker.to_dict(),
                    "n_samples": len(req.clips),
                }

            return await asyncio.to_thread(_fit_inline)

        from eval.run_backtest import train_ranker_from_db
        return await asyncio.to_thread(
            train_ranker_from_db,
            db_path=req.db_path,
            game_id=req.game_id,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class VodBenchmarkRequest(BaseModel):
    db_path: Optional[str] = None
    game_id: Optional[str] = None
    creator_handles: Optional[list[str]] = None


class VodOptimizeRequest(BaseModel):
    db_path: Optional[str] = None
    game_id: str = "league"
    current_skill_md: Optional[str] = None


class ProfileFormatsRequest(BaseModel):
    video_path: str
    game_id: Optional[str] = None
    formats: Optional[list[str]] = None
    top_k: int = Field(default=10, ge=1, le=50)


@app.post("/eval/vod-benchmark", dependencies=[Depends(verify_token)])
async def eval_vod_benchmark_endpoint(req: VodBenchmarkRequest):
    import asyncio
    from eval.vod_benchmark import evaluate_local_vods, fetch_twitch_clips, run_signal_diff_forensics

    def _run() -> dict:
        local = evaluate_local_vods(db_path=req.db_path, game_id=req.game_id)
        forensics = run_signal_diff_forensics(db_path=req.db_path, game_id=req.game_id)
        handles = [h.strip() for h in (req.creator_handles or []) if h and h.strip()]
        creator_clips: list[dict] = []
        for h in handles[:5]:
            res = fetch_twitch_clips(channel_login=h, first=5, timeout_s=6.0)
            if res.get("clips"):
                creator_clips.append({"handle": h, "clips": res["clips"][:5]})

        overall = local.get("overall") or {}
        by_game = local.get("by_game") or {}
        by_format = [
            {
                "format": g,
                "game_id": g,
                "tiou_02": float(st.get("recall_tiou_02", st.get("tiou_02", 0.0))),
                "tiou_03": float(st.get("recall_tiou_03", st.get("tiou_03", 0.0))),
                "top1_peak_hit_rate": float(st.get("top1_peak_hit_rate", 0.0)),
                "sample_count": int(st.get("total_gt", st.get("n_vods", 0))),
            }
            for g, st in by_game.items()
        ]
        return {
            "game_id": req.game_id or "all",
            "creator_handles": handles,
            "creator_clips": creator_clips,
            "overall": {
                "tiou_02": float(overall.get("recall_tiou_02", overall.get("tiou_02", 0.0))),
                "tiou_03": float(overall.get("recall_tiou_03", overall.get("tiou_03", 0.0))),
                "top1_peak_hit_rate": float(overall.get("top1_peak_hit_rate", 0.0)),
                "vods_evaluated": int(overall.get("n_vods", 0)),
                "segments_evaluated": int(overall.get("total_gt", 0)),
            },
            "by_format": by_format,
            "forensics": forensics,
            "local_report": local,
        }

    return await asyncio.to_thread(_run)


@app.post("/eval/vod-optimize", dependencies=[Depends(verify_token)])
async def eval_vod_optimize_endpoint(req: VodOptimizeRequest):
    import asyncio
    from detection.game_skills import get_preset_game_skill, parse_game_skill
    from eval.vod_benchmark import propose_skill_update_from_forensics, run_signal_diff_forensics

    def _run() -> dict:
        forensics = run_signal_diff_forensics(db_path=req.db_path, game_id=req.game_id)
        current_skill = (
            parse_game_skill(req.current_skill_md)
            if req.current_skill_md
            else get_preset_game_skill(req.game_id).get("parsed", {})
        )
        proposal = propose_skill_update_from_forensics(forensics, current_skill=current_skill)
        proposal.setdefault("game_id", req.game_id)
        return proposal

    return await asyncio.to_thread(_run)


@app.post("/detection/profile-formats", dependencies=[Depends(verify_token)])
async def profile_formats_endpoint(req: ProfileFormatsRequest):
    import asyncio
    import tempfile
    from detection.audio import detect_audio_peaks, extract_audio_wav
    from detection.format_profiles import extract_1hz_audio_features, profile_vod_all_formats
    from detection.game_skills import get_preset_game_skill

    def _run() -> dict:
        with tempfile.TemporaryDirectory(prefix="gp_fmt_") as td:
            wav_p = Path(td) / "audio.wav"
            extract_audio_wav(req.video_path, wav_p)
            aud_1hz = extract_1hz_audio_features(wav_p)
            peaks_res = detect_audio_peaks(req.video_path, wav_path=wav_p)
            peaks = peaks_res.get("peaks", []) if isinstance(peaks_res, dict) else []
            skill = get_preset_game_skill(req.game_id or "generic").get("parsed")
            return profile_vod_all_formats(
                audio_1hz=aud_1hz,
                duration_s=float(aud_1hz.get("duration_s", 0.0)),
                audio_peaks=peaks,
                game_skill=skill,
                formats=req.formats,
                top_k=req.top_k,
            )

    try:
        return await asyncio.to_thread(_run)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


class TestGeminiRequest(BaseModel):
    api_key: str = ""
    model: str = "gemini-helium"


class AutoMemePlanRequest(BaseModel):
    video_path: str
    start_ms: int = 0
    end_ms: Optional[int] = None
    mood: str = "auto"
    game_id: str = "generic"
    transcript: str = ""
    preset: str = "viral_meme"
    whop_mode: bool = False


class AutoMemeRenderRequest(BaseModel):
    video_path: str
    output_path: Optional[str] = None
    plan: Optional[dict] = None
    burn_captions: bool = True
    caption_segments: Optional[list[dict]] = None
    vertical_9x16: bool = False
    normalize_lufs: bool = True


class TrendingCalibrationRequest(BaseModel):
    db_path: Optional[str] = None
    game_id: Optional[str] = None
    channels: Optional[list[str]] = None


@app.post("/ai/test-gemini", dependencies=[Depends(verify_token)])
async def test_gemini_endpoint(req: TestGeminiRequest):
    import asyncio
    from detection.gemini_scorer import test_gemini_connection

    return await asyncio.to_thread(test_gemini_connection, req.api_key, model=req.model)


@app.get("/ai/best-local-model", dependencies=[Depends(verify_token)])
async def best_local_model_endpoint(ollama_url: Optional[str] = None):
    import asyncio
    from detection.gemini_scorer import detect_best_local_ollama_model_info

    return await asyncio.to_thread(detect_best_local_ollama_model_info, ollama_url=ollama_url)


@app.get("/memes/catalog", dependencies=[Depends(verify_token)])
async def memes_catalog_endpoint(
    giphy_api_key: Optional[str] = None,
    scrapebadger_api_key: Optional[str] = None,
    game_id: Optional[str] = None,
):
    import asyncio
    from processing.meme_pack import get_trending_meme_catalog

    return await asyncio.to_thread(
        get_trending_meme_catalog,
        giphy_api_key=giphy_api_key,
        scrapebadger_api_key=scrapebadger_api_key,
        game_id=game_id,
    )


@app.post("/memes/auto-plan", dependencies=[Depends(verify_token)])
async def memes_auto_plan_endpoint(req: AutoMemePlanRequest):
    import asyncio
    from processing.auto_meme import auto_plan_clip_memes

    try:
        return await asyncio.to_thread(
            auto_plan_clip_memes,
            video_path=req.video_path,
            start_ms=req.start_ms,
            end_ms=req.end_ms,
            mood=req.mood,
            game_id=req.game_id,
            transcript=req.transcript,
            preset=req.preset,
            whop_mode=req.whop_mode,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/memes/render", dependencies=[Depends(verify_token)])
async def memes_render_endpoint(req: AutoMemeRenderRequest):
    import asyncio
    from processing.auto_meme import render_auto_meme_clip

    try:
        return await asyncio.to_thread(
            render_auto_meme_clip,
            video_path=req.video_path,
            output_path=req.output_path,
            plan=req.plan,
            burn_captions=req.burn_captions,
            caption_segments=req.caption_segments,
            vertical_9x16=req.vertical_9x16,
            normalize_lufs=req.normalize_lufs,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/eval/trending-calibration", dependencies=[Depends(verify_token)])
async def eval_trending_calibration_endpoint(req: TrendingCalibrationRequest):
    import asyncio
    from eval.trending_calibration import run_trending_calibration

    return await asyncio.to_thread(
        run_trending_calibration,
        db_path=req.db_path,
        game_id=req.game_id,
        channels=req.channels,
    )


# ── Self-Test ────────────────────────────────────────────────────────────────

def _run_self_test() -> None:
    """Verify bundled assets, ML runtime, and VAD ONNX model inside frozen builds."""
    sfx_dir = resource_dir(__file__) / "sfx"
    sfx_files = list(sfx_dir.glob("*.wav")) + list(sfx_dir.glob("*.mp3")) if sfx_dir.exists() else []
    if not sfx_files:
        raise RuntimeError(f"Bundled SFX assets missing in {sfx_dir}")

    import cv2  # noqa: F401
    import librosa  # noqa: F401
    import scenedetect  # noqa: F401
    from faster_whisper.vad import get_vad_model

    vad = get_vad_model()
    if vad is None:
        raise RuntimeError("faster_whisper VAD model failed to initialize")

    print(
        json.dumps(
            {
                "status": "ok",
                "sfx_count": len(sfx_files),
                "vad_loaded": True,
            }
        ),
        flush=True,
    )


# ── Entrypoint ───────────────────────────────────────────────────────────────

def main():
    global LAUNCH_TOKEN, PARENT_PID

    prepend_bundled_bin_to_path()

    parser = argparse.ArgumentParser(description="GamePilot Clipper Sidecar")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_STANDALONE_PORT,
        help="Port to bind (default: 8017, 0 = ephemeral)",
    )
    parser.add_argument("--token", type=str, default=None, help="Per-launch auth token")
    parser.add_argument("--parent-pid", type=int, default=None, help="Tauri parent PID for watchdog")
    parser.add_argument("--self-test", action="store_true", help="Verify bundled assets and ML runtime, then exit")
    args = parser.parse_args()

    if args.self_test:
        _run_self_test()
        return

    LAUNCH_TOKEN = args.token
    PARENT_PID = args.parent_pid

    import socket
    if args.port == 0:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
    else:
        port = args.port

    handshake = json.dumps({
        "port": port,
        "token": LAUNCH_TOKEN or "",
        "pid": os.getpid(),
        "version": "0.1.0",
    })
    print(handshake, flush=True)

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
