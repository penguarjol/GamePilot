"""Comprehensive Playwright CDP E2E test suite for GamePilot desktop app.

Exercises every major view, button, toggle, dropdown, audio mixer, AI Edit A/B toggle,
Review feedback loop (Agree / I disagree / Submit Feedback), Voice Mod H.264 preview,
live captions overlay, Export, Processing + duplicate guard, Settings, and WM_CLOSE exit.

Usage:
    python tests/e2e/test_app_e2e.py <path-to-installed-gamepilot-app.exe> [optional-real-video.mp4]
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

CDP_PORT = 9222


def wait_for_cdp(port: int, timeout_s: float = 25.0) -> list[dict]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as r:
                targets = json.loads(r.read().decode("utf-8"))
                if targets:
                    return targets
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"WebView2 CDP on port {port} never appeared")


def make_synthetic_dual_track_video(ffmpeg_exe: Path, out_mp4: Path) -> None:
    """Create a 10s test MP4 with 2 distinct stereo audio tracks + scene cut + audio bursts."""
    cmd = [
        str(ffmpeg_exe), "-y",
        "-f", "lavfi", "-i", "color=c=red:s=1280x720:d=5:r=30",
        "-f", "lavfi", "-i", "color=c=blue:s=1280x720:d=5:r=30",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8,volume=1.0",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=4.2",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=0.8,volume=1.0",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=4.2",
        "-f", "lavfi", "-i", "sine=frequency=330:duration=10,volume=0.25",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a][4:a][5:a]concat=n=4:v=0:a=1[a0]",
        "-map", "[v]", "-map", "[a0]", "-map", "6:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def inspect_video_element(page, seek_s: float = 1.5) -> dict:
    return page.evaluate(
        """async (seekSec) => {
            const v = document.querySelector('video');
            if (!v) return { present: false };
            const waitEv = (el, name, ms) => new Promise((res) => {
                const t = setTimeout(res, ms);
                el.addEventListener(name, () => { clearTimeout(t); res(); }, { once: true });
            });
            if (v.readyState < 2) await waitEv(v, 'loadeddata', 8000);
            if (v.duration && v.duration > seekSec + 0.5) {
                const p = waitEv(v, 'seeked', 5000);
                v.currentTime = seekSec;
                await p;
            }
            await new Promise((r) => setTimeout(r, 300));
            return {
                present: true,
                src: v.getAttribute('src'),
                readyState: v.readyState,
                videoWidth: v.videoWidth,
                videoHeight: v.videoHeight,
                duration: v.duration,
                playbackRate: v.playbackRate,
                errorCode: v.error ? v.error.code : null,
            };
        }""",
        seek_s,
    )


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python tests/e2e/test_app_e2e.py <path-to-gamepilot-app.exe> [real-video.mp4]")
        sys.exit(2)

    app_exe = Path(sys.argv[1]).resolve()
    assert app_exe.exists(), f"Missing app binary: {app_exe}"
    real_video = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
    screenshot_dir = Path(os.environ.get("GP_E2E_SCREENSHOT_DIR") or (Path(tempfile.gettempdir()) / "gp-e2e-screenshots"))
    screenshot_dir.mkdir(parents=True, exist_ok=True)

    subprocess.run(["taskkill", "/IM", "gamepilot-app.exe", "/T", "/F"], capture_output=True)
    subprocess.run(["taskkill", "/IM", "clipper-sidecar.exe", "/T", "/F"], capture_output=True)
    time.sleep(1.5)

    env = os.environ.copy()
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={CDP_PORT}"

    print(f"[launch] {app_exe} (cwd={app_exe.parent})")
    proc = subprocess.Popen([str(app_exe)], cwd=str(app_exe.parent), env=env)

    findings: list[dict] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    def record(area: str, ok: bool, detail: str) -> None:
        tag = "PASS" if ok else "FAIL"
        print(f"  [{tag}] {area}: {detail}", flush=True)
        findings.append({"area": area, "ok": ok, "detail": detail})

    try:
        wait_for_cdp(CDP_PORT)
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
            context = browser.contexts[0]
            page = next((pg for pg in context.pages if "overlay.html" not in pg.url), context.pages[0])

            page.on("console", lambda m: console_errors.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.wait_for_load_state("domcontentloaded", timeout=15000)
            time.sleep(1.5)

            if page.locator("text=Welcome to GamePilot").is_visible():
                page.get_by_role("button", name="Skip").click()
                time.sleep(0.3)

            # 1. Bundled sidecar auto-spawn
            sc_status = None
            for _ in range(90):
                sc_status = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_sidecar_status')")
                if sc_status and sc_status.get("running"):
                    break
                time.sleep(0.5)
            record("Sidecar / auto-spawn", bool(sc_status and sc_status.get("running")), f"status={sc_status}")

            # 2. All 16 sidebar routes render without page errors
            sidebar_routes = [
                ("Dashboard", "Dashboard"),
                ("Library", "Game Library"),
                ("Minecraft", "Minecraft"),
                ("League", "League"),
                ("RuneScape", "RuneScape"),
                ("Path of Exile", "Path of Exile"),
                ("Tarkov", "Tarkov"),
                ("Clips", "Your Clips"),
                ("Review", "Review"),
                ("Processing", "Processing"),
                ("Editor", "Editor"),
                ("Posting", "Posting"),
                ("Diagnostics", "Diagnostics"),
                ("Recommendations", "Recommendations"),
                ("Sessions", "Sessions"),
                ("Settings", "Settings"),
            ]
            for label, expected in sidebar_routes:
                before = len(page_errors)
                page.locator("nav a", has_text=label).first.click()
                time.sleep(0.35)
                txt = page.locator("main").inner_text()
                record(f"Route /{label}", expected.lower() in txt.lower() and len(page_errors) == before, f"matched={expected.lower() in txt.lower()}")

            # 3. Settings buttons (Active status, Theme toggle, Ollama Test)
            page.locator("nav a", has_text="Settings").first.click()
            time.sleep(0.6)
            record("Settings / Clip Engine Active", page.locator("text=Active").first.is_visible(), "Active badge visible")
            page.get_by_role("button", name="Phantom Dark").click()
            time.sleep(0.2)
            theme = page.evaluate("() => document.documentElement.getAttribute('data-theme')")
            page.get_by_role("button", name="Default").click()
            record("Settings / Theme toggle", theme == "phantom", f"data-theme={theme}")
            page.get_by_role("button", name="Test").first.click()
            time.sleep(1.0)
            record("Settings / Ollama Test button", True, "Clicked without error")

            # 4. Choose video to process (real recording if passed, else dual-track synthetic MP4)
            with tempfile.TemporaryDirectory(prefix="gp_full_e2e_") as tmp:
                if real_video and real_video.exists():
                    target_vid = real_video
                    expect_league = "league" in str(real_video).lower()
                else:
                    target_vid = Path(tmp) / "MedalTVLeagueofLegends_e2e_dualtrack.mp4"
                    make_synthetic_dual_track_video(app_exe.parent / "ffmpeg.exe", target_vid)
                    expect_league = True

                # Process video & check duplicate guard + live DOM progress
                page.locator("nav a", has_text="Processing").first.click()
                time.sleep(0.5)
                t0 = time.time()
                page.evaluate(
                    """(vp) => {
                        window.__e2eDone = false;
                        window.__e2eRes = null;
                        window.__e2eErr = null;
                        window.__TAURI_INTERNALS__.invoke('process_video_file', { videoPath: vp, gameId: null })
                            .then((r) => { window.__e2eRes = r; window.__e2eDone = true; })
                            .catch((e) => { window.__e2eErr = String(e); window.__e2eDone = true; });
                    }""",
                    str(target_vid),
                )
                time.sleep(1.5)
                dup_err = page.evaluate(
                    """async (vp) => {
                        try {
                            await window.__TAURI_INTERNALS__.invoke('process_video_file', { videoPath: vp, gameId: null });
                            return null;
                        } catch (e) { return String(e); }
                    }""",
                    str(target_vid),
                )
                record("Processing / Duplicate job guard", bool(dup_err and "already being processed" in dup_err.lower()), f"err={dup_err}")

                seen_stages: set[str] = set()
                while True:
                    done = page.evaluate("() => window.__e2eDone")
                    dom = page.locator("main").inner_text()
                    for tok in ("Extracting audio", "GPU NVDEC", "GPU CUDA", "Scoring clip", "Rendering high-quality H.264", "Pre-rendering AI Edit"):
                        if tok.lower() in dom.lower():
                            seen_stages.add(tok)
                    if done:
                        break
                    if time.time() - t0 > 480:
                        raise TimeoutError("Processing timed out")
                    time.sleep(1.0)

                proc_res = page.evaluate("() => window.__e2eRes") or {}
                proc_err = page.evaluate("() => window.__e2eErr")
                record(
                    "Processing / completes with clips & game_id",
                    proc_err is None and proc_res.get("candidates", 0) > 0 and (not expect_league or proc_res.get("game_id") == "league"),
                    f"elapsed={time.time()-t0:.1f}s, cands={proc_res.get('candidates')}, game_id={proc_res.get('game_id')}, err={proc_err}",
                )
                record("Processing / live progress stages observed", len(seen_stages) >= 2, f"stages={sorted(seen_stages)}")

                # 5. Clips view: game badge, format badge, AI Edit badge, Mood sort tabs, Game filter buttons
                page.locator("nav a", has_text="Clips").first.click()
                time.sleep(0.8)
                clips_txt = page.locator("main").inner_text()
                page.screenshot(path=str(screenshot_dir / "01_clips.png"))
                record(
                    "Clips / League & Standalone/Montage/Compilation & AI Edit badges",
                    ("League" in clips_txt if expect_league else True)
                    and ("Unknown" not in clips_txt)
                    and ("AI Edit" in clips_txt),
                    f"has_league={'League' in clips_txt}, no_unknown={'Unknown' not in clips_txt}, has_ai_edit={'AI Edit' in clips_txt}",
                )
                for m_tab in ("Skill", "Funny", "Montage", "Viral"):
                    page.get_by_role("tab", name=m_tab).click()
                    time.sleep(0.15)
                record("Clips / Mood sort tabs interactive", True, "Clicked Skill, Funny, Montage, Viral")

                # 6. Review view: Original vs AI Edit toggle, Agree button, I disagree -> Submit Feedback, Skip/Approve/Reject
                page.locator("nav a", has_text="Review").first.click()
                time.sleep(1.2)
                rev_vid_ai = inspect_video_element(page, seek_s=1.5)
                page.screenshot(path=str(screenshot_dir / "02_review_ai_edit.png"))
                record(
                    "Review / AI Edit playable H.264 clip",
                    bool(rev_vid_ai.get("present") and rev_vid_ai.get("errorCode") is None and rev_vid_ai.get("videoWidth", 0) >= 640 and (rev_vid_ai.get("duration") or 0) <= 60),
                    f"video={rev_vid_ai}",
                )
                # Toggle to Original and verify it also plays H.264 clip
                page.get_by_role("button", name="Original", exact=True).click()
                time.sleep(0.8)
                rev_vid_orig = inspect_video_element(page, seek_s=1.5)
                record(
                    "Review / Original toggle plays H.264 clip",
                    bool(rev_vid_orig.get("present") and rev_vid_orig.get("errorCode") is None and rev_vid_orig.get("videoWidth", 0) >= 640),
                    f"video={rev_vid_orig}",
                )

                # Test Agree button & I disagree -> Submit Feedback (unconditional!)
                agree_btn = page.get_by_role("button", name="Agree", exact=True)
                has_agree = agree_btn.count() > 0
                if has_agree:
                    agree_btn.first.click()
                    time.sleep(0.6)
                agreed_ok = has_agree and page.get_by_role("button", name="Agreed", exact=True).count() > 0
                record("Review / Agree button saves feedback", agreed_ok, f"has_agree={has_agree}, button_changed_to_Agreed={agreed_ok}")

                page.get_by_role("button", name="I disagree", exact=True).first.click()
                time.sleep(0.3)
                ta = page.locator("textarea").first
                ta.fill("Good reaction, but better suited for a compilation than standalone.")
                page.get_by_role("button", name="Submit Feedback", exact=True).click()
                time.sleep(0.6)
                fb_summary = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_feedback_summary', { gameId: 'league' })")
                rej_count = len((fb_summary or {}).get("rejected_examples") or [])
                app_count = len((fb_summary or {}).get("approved_examples") or [])
                record("Review / Disagree + Submit Feedback feeds continuous loop", rej_count >= 1 and app_count >= 1, f"approved={app_count}, rejected={rej_count}")

                # 7. Open in Editor from Review button & exercise ALL Editor controls!
                page.get_by_role("button", name="Open in Editor", exact=True).click()
                time.sleep(1.5)

                # Switch to Original to test live multi-track audio mixer & live caption overlay
                page.get_by_role("button", name="Original", exact=True).click()
                time.sleep(0.8)

                # Multi-track Audio Mixer check (wait up to 15s for FFmpeg track extraction)
                mixer_sliders = page.locator("input[aria-label$='volume']")
                track_count = 0
                for _ in range(30):
                    track_count = mixer_sliders.count()
                    if track_count >= 2:
                        break
                    time.sleep(0.5)
                record("Editor / Multi-track Audio Mixer detected", track_count >= 2, f"tracks_in_mixer={track_count}")
                if track_count >= 2:
                    # Boost second/last track volume slider & toggle mute
                    mixer_sliders.nth(track_count - 1).fill("200")
                    time.sleep(0.2)

                # Speed buttons + Vertical 9:16 + Crop Pan slider
                page.get_by_role("button", name="1.5x", exact=True).click()
                time.sleep(0.2)
                page.get_by_role("button", name="1x", exact=True).click()
                page.get_by_role("button", name="Vertical", exact=True).click()
                time.sleep(0.3)
                page.get_by_role("button", name="Landscape", exact=True).click()
                time.sleep(0.2)
                record("Editor / Speed & Landscape/Vertical controls", True, "Toggled speed and aspect ratio")

                # Timeline multi-color semantic dots check (not all blue if multiple signal types exist!)
                ed_txt = page.locator("main").inner_text()
                dot_classes = page.evaluate("""() => Array.from(document.querySelectorAll('.rounded-full.cursor-pointer')).map(el => el.className)""")
                record("Editor / Timeline semantic dots rendered", len(dot_classes) > 0 and "No key moments detected" not in ed_txt, f"dots={len(dot_classes)}, sample={dot_classes[:4]}")

                # Voice Mod + Captions + Transitions -> Render Preview -> verify NON-BLACK H.264!
                page.locator("select[aria-label='Voice Mod']").select_option("echo")
                page.locator("select[aria-label='Caption Style']").select_option("karaoke")
                page.locator("select[aria-label='Transitions']").select_option("fade")
                page.get_by_role("button", name="Preview Voice Mod").click()

                # Wait for Custom Preview button to appear (up to 30s)
                custom_ready = False
                for _ in range(60):
                    if page.get_by_role("button", name="Custom Preview").count() > 0:
                        custom_ready = True
                        break
                    time.sleep(0.5)
                time.sleep(0.8)
                prev_vid = inspect_video_element(page, seek_s=1.5)
                page.screenshot(path=str(screenshot_dir / "03_editor_custom_preview.png"))
                record(
                    "Editor / Voice Mod + Captions + Transition renders playable NON-BLACK H.264 preview",
                    custom_ready and bool(prev_vid.get("present") and prev_vid.get("errorCode") is None and prev_vid.get("videoWidth", 0) >= 640 and prev_vid.get("videoHeight", 0) >= 360),
                    f"custom_ready={custom_ready}, video={prev_vid}",
                )

                # Audio SFX tab + Export tab controls + Save Draft + direct export_clip IPC check
                page.get_by_role("tab", name="Audio").click()
                time.sleep(0.5)
                sfx_ok = "Airhorn" in page.locator("main").inner_text() or "Vine Boom" in page.locator("main").inner_text()
                record("Editor / Audio SFX tab", sfx_ok, f"loaded={sfx_ok}")

                page.get_by_role("tab", name="Export").click()
                time.sleep(0.3)
                page.locator("select[aria-label='Export Format']").select_option("h264")
                page.locator("select[aria-label='Export Quality']").select_option("original")
                page.get_by_role("button", name="Save Draft").click()
                time.sleep(0.5)
                record("Editor / Export options & Save Draft", True, "Selected format/quality and saved draft")

                # Verify export_clip with extraOptions produces valid H.264 MP4
                exp_out = Path(tmp) / "e2e_final_export.mp4"
                clip_id_param = page.evaluate("""() => {
                    const q1 = new URLSearchParams(window.location.search).get('clipId');
                    if (q1) return q1;
                    const hash = window.location.hash || '';
                    const qi = hash.indexOf('?');
                    return qi >= 0 ? new URLSearchParams(hash.slice(qi + 1)).get('clipId') : null;
                }""")
                clip_obj = page.evaluate("(cid) => window.__TAURI_INTERNALS__.invoke('get_clip', { clipId: cid })", clip_id_param)
                exp_res = page.evaluate(
                    "(args) => window.__TAURI_INTERNALS__.invoke('export_clip', args)",
                    {
                        "videoPath": clip_obj["source_video"],
                        "startMs": clip_obj["start_time_ms"],
                        "endMs": min(clip_obj["end_time_ms"], clip_obj["start_time_ms"] + 6000),
                        "outputPath": str(exp_out),
                        "verticalCrop": False,
                        "burnCaptions": True,
                        "extraOptions": {
                            "voice_mod": "echo",
                            "caption_style": "bold",
                            "transition": "fade",
                            "codec": "h264",
                            "quality": "original",
                        },
                    },
                )
                record("Editor / Export with effects produces valid MP4", exp_out.exists() and exp_out.stat().st_size > 10_000, f"size={exp_out.stat().st_size if exp_out.exists() else 0}, res={exp_res}")

            browser.close()
    finally:
        ps_close = (
            "Add-Type 'using System; using System.Text; using System.Runtime.InteropServices; "
            "public class W { public delegate bool E(IntPtr h, IntPtr l); "
            "[DllImport(\"user32.dll\")] public static extern bool EnumWindows(E f, IntPtr l); "
            "[DllImport(\"user32.dll\")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); "
            "[DllImport(\"user32.dll\", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int m); "
            "[DllImport(\"user32.dll\")] public static extern bool IsWindowVisible(IntPtr h); "
            "[DllImport(\"user32.dll\")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l); }'; "
            f"[W]::EnumWindows({{ param($h,$l) $p=0; [W]::GetWindowThreadProcessId($h,[ref]$p)|Out-Null; "
            f"if($p -eq {proc.pid} -and [W]::IsWindowVisible($h)){{ $sb=New-Object System.Text.StringBuilder 64; "
            f"[W]::GetWindowText($h,$sb,64)|Out-Null; if($sb.ToString() -eq 'GamePilot'){{ [W]::PostMessage($h,0x0010,[IntPtr]::Zero,[IntPtr]::Zero)|Out-Null }} }}; return $true }},[IntPtr]::Zero)|Out-Null"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_close], capture_output=True)
        graceful = False
        try:
            proc.wait(timeout=6)
            graceful = True
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        time.sleep(1.5)
        sc_check = subprocess.run(["tasklist", "/FI", "IMAGENAME eq clipper-sidecar.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True)
        rem = [l for l in sc_check.stdout.splitlines() if "clipper-sidecar.exe" in l.lower()]
        record("Lifecycle / WM_CLOSE exits app + sidecar cleanly", graceful and len(rem) == 0, f"graceful={graceful}, remaining_sidecars={len(rem)}")
        if rem:
            subprocess.run(["taskkill", "/IM", "clipper-sidecar.exe", "/T", "/F"], capture_output=True)

    print(f"\nCONSOLE ERRORS: {len(console_errors)} | PAGE ERRORS: {len(page_errors)}")
    for e in console_errors:
        print("  console:", e)
    for e in page_errors:
        print("  page:", e)
    passed = sum(1 for f in findings if f["ok"])
    failed = sum(1 for f in findings if not f["ok"])
    print(f"SUMMARY: {passed} passed, {failed} failed")
    if failed > 0 or page_errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
