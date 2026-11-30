"""Automatic NVIDIA CUDA runtime detection and one-time cuBLAS DLL provisioning."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

_CUBLAS_PACKAGE = "nvidia-cublas-cu12"
_CUBLAS_VERSION = "12.4.5.8"
_REQUIRED_WINDOWS_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll")

_DLL_DIR_HANDLES: list[object] = []
_DOWNLOAD_LOCK = threading.Lock()


def has_nvidia_gpu() -> bool:
    """Return True if CTranslate2 detects at least one NVIDIA CUDA device."""
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def cuda_runtime_dir() -> Path:
    """Return the per-user directory where GamePilot caches CUDA runtime DLLs."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "GamePilot" / "cuda-runtime"
    return Path.home() / ".cache" / "gamepilot" / "cuda-runtime"


def register_cuda_runtime_dir(runtime_dir: Optional[Path] = None) -> Optional[Path]:
    """Register the cached CUDA runtime directory in the Windows DLL search path."""
    target = runtime_dir or cuda_runtime_dir()
    if not target.is_dir():
        return None
    if sys.platform == "win32":
        if not all((target / dll).is_file() for dll in _REQUIRED_WINDOWS_DLLS):
            return None
        target_str = str(target)
        current_path = os.environ.get("PATH", "")
        parts = [p for p in current_path.split(os.pathsep) if p]
        if target_str not in parts:
            os.environ["PATH"] = os.pathsep.join([target_str, *parts]) if parts else target_str
        if hasattr(os, "add_dll_directory"):
            try:
                handle = os.add_dll_directory(target_str)
                _DLL_DIR_HANDLES.append(handle)
            except OSError:
                pass
    return target


def is_cuda_ready() -> bool:
    """Return True if an NVIDIA GPU is present and required cuBLAS DLLs can be loaded."""
    if not has_nvidia_gpu():
        return False
    register_cuda_runtime_dir()
    if sys.platform == "win32":
        for dll in _REQUIRED_WINDOWS_DLLS:
            try:
                ctypes.WinDLL(dll)
            except OSError:
                return False
    return True


def _resolve_cublas_wheel() -> tuple[str, str, int]:
    """Fetch official PyPI download URL, sha256, and byte size for nvidia-cublas-cu12."""
    url = f"https://pypi.org/pypi/{_CUBLAS_PACKAGE}/{_CUBLAS_VERSION}/json"
    with urllib.request.urlopen(url, timeout=15) as resp:
        meta = json.loads(resp.read().decode("utf-8"))
    for entry in meta.get("urls", []):
        filename = entry.get("filename", "").lower()
        if filename.endswith(".whl") and "win_amd64" in filename:
            return (
                entry["url"],
                entry.get("digests", {}).get("sha256", ""),
                int(entry.get("size", 0)),
            )
    raise RuntimeError(f"No Windows wheel found for {_CUBLAS_PACKAGE}=={_CUBLAS_VERSION}")


def ensure_cuda_runtime(
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> bool:
    """Ensure cuBLAS 12 DLLs are available when an NVIDIA GPU is present.

    Downloads the official nvidia-cublas-cu12 wheel once into %LOCALAPPDATA%\\GamePilot\\cuda-runtime
    and extracts only cublas64_12.dll and cublasLt64_12.dll. Returns True when CUDA is ready.
    """
    if is_cuda_ready():
        return True
    if sys.platform != "win32" or not has_nvidia_gpu():
        return False

    with _DOWNLOAD_LOCK:
        if is_cuda_ready():
            return True

        target_dir = cuda_runtime_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        whl_path = Path(tempfile.mktemp(suffix=".whl", prefix="gp_cublas_"))

        try:
            if progress_cb:
                progress_cb(0.0, "Preparing one-time NVIDIA GPU acceleration download...")
            whl_url, expected_sha256, total_size = _resolve_cublas_wheel()

            hasher = hashlib.sha256()
            downloaded = 0
            last_report = 0

            req = urllib.request.Request(whl_url, headers={"User-Agent": "GamePilot-Sidecar/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp, open(whl_path, "wb") as out:
                if total_size <= 0:
                    total_size = int(resp.headers.get("Content-Length") or 0)
                while True:
                    if cancel_event and cancel_event.is_set():
                        return False
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb and (downloaded - last_report >= 2 * 1024 * 1024 or downloaded == total_size):
                        last_report = downloaded
                        dl_mb = downloaded / (1024 * 1024)
                        if total_size > 0:
                            tot_mb = total_size / (1024 * 1024)
                            frac = min(0.92, downloaded / total_size * 0.92)
                            progress_cb(frac, f"Downloading NVIDIA GPU acceleration ({dl_mb:.0f} / {tot_mb:.0f} MB)...")
                        else:
                            progress_cb(0.5, f"Downloading NVIDIA GPU acceleration ({dl_mb:.0f} MB)...")

            if expected_sha256 and hasher.hexdigest().lower() != expected_sha256.lower():
                raise RuntimeError("Downloaded cuBLAS wheel failed SHA-256 verification")

            if progress_cb:
                progress_cb(0.94, "Extracting NVIDIA GPU acceleration libraries...")

            extracted: set[str] = set()
            with zipfile.ZipFile(whl_path, "r") as zf:
                for member in zf.infolist():
                    name = Path(member.filename).name
                    if name in _REQUIRED_WINDOWS_DLLS:
                        tmp_dst = target_dir / f"{name}.tmp"
                        final_dst = target_dir / name
                        with zf.open(member, "r") as src, open(tmp_dst, "wb") as dst:
                            while True:
                                buf = src.read(1024 * 1024)
                                if not buf:
                                    break
                                dst.write(buf)
                        os.replace(tmp_dst, final_dst)
                        extracted.add(name)

            if not all(dll in extracted for dll in _REQUIRED_WINDOWS_DLLS):
                raise RuntimeError(f"Expected {_REQUIRED_WINDOWS_DLLS}, extracted {sorted(extracted)}")

            register_cuda_runtime_dir(target_dir)
            ready = is_cuda_ready()
            if progress_cb and ready:
                progress_cb(1.0, "NVIDIA GPU acceleration ready (CUDA)")
            return ready
        except Exception as exc:
            try:
                print(f"[sidecar] CUDA runtime auto-setup failed, falling back to CPU: {exc}", file=sys.stderr, flush=True)
            except OSError:
                pass
            return False
        finally:
            whl_path.unlink(missing_ok=True)
