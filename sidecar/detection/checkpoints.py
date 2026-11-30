"""Durable per-stage checkpoint storage for long-running video detection jobs.

Provides Temporal-style crash/restart resumability directly on the local filesystem
without external daemons: each completed stage ('audio', 'scene', 'whisper', 'scored')
is atomically persisted and keyed by (video_path, file_size, mtime_ns).
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

CHECKPOINT_SCHEMA_VERSION = 1


def video_fingerprint(video_path: str) -> str:
    """Stable hash of normalized path + size + mtime_ns so modified files invalidate cache."""
    p = Path(video_path).resolve()
    try:
        st = p.stat()
        sig = f"{str(p).lower()}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        sig = str(p).lower()
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]


def checkpoint_file_path(checkpoint_dir: str, video_path: str) -> Path:
    root = Path(checkpoint_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{video_fingerprint(video_path)}.json"


def load_checkpoint(checkpoint_dir: Optional[str], video_path: str) -> Optional[dict]:
    """Load an existing valid checkpoint for video_path, or None if missing/stale."""
    if not checkpoint_dir:
        return None
    fp = video_fingerprint(video_path)
    path = Path(checkpoint_dir) / f"{fp}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (
            isinstance(data, dict)
            and data.get("version") == CHECKPOINT_SCHEMA_VERSION
            and data.get("fingerprint") == fp
        ):
            return data
    except Exception:
        return None
    return None


def save_checkpoint(checkpoint_dir: Optional[str], video_path: str, state: dict) -> Optional[Path]:
    """Atomically persist stage checkpoint state (write temp + os.replace)."""
    if not checkpoint_dir:
        return None
    target = checkpoint_file_path(checkpoint_dir, video_path)
    payload = dict(state)
    payload["version"] = CHECKPOINT_SCHEMA_VERSION
    payload["fingerprint"] = video_fingerprint(video_path)
    payload["video_path"] = str(video_path)
    payload["updated_at"] = time.time()

    fd, tmp_name = tempfile.mkstemp(prefix=".ckpt_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp_name, str(target))
        return target
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return None


def clear_checkpoint(checkpoint_dir: Optional[str], video_path: str) -> bool:
    """Remove a video's checkpoint once its job finishes completely."""
    if not checkpoint_dir:
        return False
    path = Path(checkpoint_dir) / f"{video_fingerprint(video_path)}.json"
    try:
        if path.exists():
            path.unlink()
            return True
    except OSError:
        pass
    return False
