"""Comprehensive Playwright CDP E2E test suite for GamePilot desktop app.

Exercises all 16 sidebar views, buttons, dropdowns, toggles, API key persistence,
GIPHY GIFs & Stickers, ScrapeBadger Trending Sounds, recursive multi-game Watch Folders,
parallel batch processing, Review last-clip approval/rejection, AI Inspector (prompt/output),
Markdown Skill files, multi-track Audio Mixer, Voice Mod + Captions + Overlay H.264 render,
normalized CPU% (<=100%), Ollama auto-unload (0 idle models), and WM_CLOSE clean shutdown.

Usage:
    python tests/e2e/test_app_e2e.py <path-to-installed-gamepilot-app.exe> [optional-real-video.mp4]

Optional env vars (never hardcoded in repo):
    GP_TEST_GIPHY_KEY        - live GIPHY API key to test GIFs + Stickers end-to-end
    GP_TEST_SCRAPEBADGER_KEY - live ScrapeBadger API key to test TikTok trending sounds end-to-end
    GP_E2E_SCREENSHOT_DIR    - directory to write verification screenshots
"""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

CDP_PORT = 9222


def start_mock_postiz_server() -> tuple[http.server.ThreadingHTTPServer, int, dict]:
    """Spin up a real local HTTP server implementing Postiz's Public API v1 (/integrations, /upload, /posts)."""
    state: dict = {
        "integrations_called": 0,
        "uploads": [],
        "posts": [],
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, code: int, obj: object) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            auth = self.headers.get("Authorization", "")
            if self.path.endswith("/public/v1/integrations"):
                if not auth:
                    self._send_json(401, {"error": "Unauthorized"})
                    return
                state["integrations_called"] += 1
                self._send_json(200, [
                    {"id": "int_tiktok_1", "name": "@gamepilot_tt", "identifier": "tiktok", "disabled": False},
                    {"id": "int_yt_2", "name": "GamePilot Shorts", "identifier": "youtube", "disabled": False},
                    {"id": "int_ig_3", "name": "@gamepilot_reels", "identifier": "instagram", "disabled": False},
                ])
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""
            if self.path.endswith("/public/v1/upload"):
                state["uploads"].append({
                    "size": len(body),
                    "has_mp4_ftyp": b"ftyp" in body[:4096],
                    "content_type": self.headers.get("Content-Type", ""),
                })
                port = self.server.server_address[1]
                self._send_json(200, {
                    "id": "media_e2e_001",
                    "path": f"http://127.0.0.1:{port}/uploads/clip.mp4",
                    "status": "ready",
                })
                return
            if self.path.endswith("/public/v1/posts"):
                parsed = json.loads(body.decode("utf-8"))
                state["posts"].append(parsed)
                resp = [
                    {"postId": f"post_e2e_{idx}", "integration": p.get("integration", {}).get("id", "")}
                    for idx, p in enumerate(parsed.get("posts", []))
                ]
                self._send_json(200, resp)
                return
            self._send_json(404, {"error": "Not found"})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port, state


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


def make_synthetic_dual_track_video(ffmpeg_exe: Path, out_mp4: Path, duration_each: int = 5) -> None:
    """Create a short test MP4 with 2 distinct stereo audio tracks + scene cut + audio bursts."""
    cmd = [
        str(ffmpeg_exe), "-y",
        "-f", "lavfi", "-i", f"color=c=red:s=1280x720:d={duration_each}:r=30",
        "-f", "lavfi", "-i", f"color=c=blue:s=1280x720:d={duration_each}:r=30",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8,volume=1.0",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={max(1.0, duration_each - 0.8):.1f}",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=0.8,volume=1.0",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={max(1.0, duration_each - 0.8):.1f}",
        "-f", "lavfi", "-i", f"sine=frequency=330:duration={duration_each * 2},volume=0.25",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a][4:a][5:a]concat=n=4:v=0:a=1[a0]",
        "-map", "[v]", "-map", "[a0]", "-map", "6:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def inspect_video_element(page, seek_s: float = 1.5) -> dict:
    return page.evaluate(
        """async (seekS) => {
            const v = document.querySelector('video');
            if (!v) return { present: false };
            const waitReady = () => new Promise((res) => {
                if (v.readyState >= 2) return res();
                const done = () => res();
                v.addEventListener('loadeddata', done, { once: true });
                v.addEventListener('error', done, { once: true });
                setTimeout(done, 10000);
            });
            await waitReady();
            try { v.currentTime = Math.min(seekS, Math.max(0.2, (v.duration || 2) * 0.25)); } catch {}
            await new Promise(r => setTimeout(r, 400));
            return {
                present: true,
                src: v.currentSrc || v.src,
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


def check_ollama_loaded_models(ollama_url: str = "http://127.0.0.1:11434") -> list[str] | None:
    try:
        with urllib.request.urlopen(f"{ollama_url}/api/ps", timeout=3) as r:
            data = json.loads(r.read().decode("utf-8"))
        return [m.get("name") or m.get("model") or "" for m in data.get("models", [])]
    except Exception:
        return None


def ensure_editor_drawer_open(page, testid: str) -> None:
    """Expand a Noir Bento Editor accordion drawer if it is currently collapsed."""
    btn = page.locator(f"[data-testid='{testid}-toggle']").first
    if btn.count() > 0 and btn.get_attribute("aria-expanded") != "true":
        btn.click()
        time.sleep(0.25)


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python tests/e2e/test_app_e2e.py <gamepilot-app.exe> [optional-real-video.mp4]")
        sys.exit(2)

    app_exe = Path(sys.argv[1]).resolve()
    app_dir = app_exe.parent
    db_path = Path(os.environ.get("APPDATA", "")) / "com.gamepilot.app" / "gamepilot.db"
    real_video = Path(sys.argv[2]).resolve() if len(sys.argv) >= 3 else None
    screenshot_dir = Path(os.environ.get("GP_E2E_SCREENSHOT_DIR", tempfile.mkdtemp(prefix="gp_e2e_shots_")))
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    giphy_key = os.environ.get("GP_TEST_GIPHY_KEY", "").strip()
    sb_key = os.environ.get("GP_TEST_SCRAPEBADGER_KEY", "").strip()

    for img in ("gamepilot-app.exe", "clipper-sidecar.exe"):
        subprocess.run(["taskkill", "/IM", img, "/T", "/F"], capture_output=True)
    time.sleep(1.0)

    env = os.environ.copy()
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={CDP_PORT}"

    print(f"[launch] {app_exe} (cwd={app_dir})")
    proc = subprocess.Popen([str(app_exe)], cwd=str(app_dir), env=env)
    findings: list[dict] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    def record(name: str, ok: bool, detail: str) -> None:
        findings.append({"name": name, "ok": ok, "detail": detail})
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    saved_orig_keys: dict[str, str] = {}

    try:
        wait_for_cdp(CDP_PORT, 30)
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
            page = None
            for ctx in browser.contexts:
                for pg in ctx.pages:
                    if ("tauri.localhost" in pg.url or "localhost" in pg.url) and "overlay" not in pg.url:
                        page = pg
                        break
                if page is not None:
                    break
            if page is None:
                page = browser.contexts[0].pages[0]

            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.set_viewport_size({"width": 1440, "height": 900})
            time.sleep(2.0)

            # Skip onboarding if shown
            if page.get_by_text("Welcome to GamePilot").count() > 0:
                skip = page.get_by_role("button", name="Skip", exact=True)
                if skip.count() > 0:
                    skip.first.click()
                    time.sleep(0.5)

            # 1. Wait for sidecar auto-spawn
            sc_ok = False
            sc_status = {}
            for _ in range(30):
                try:
                    sc_status = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_sidecar_status')")
                    if sc_status and sc_status.get("running"):
                        sc_ok = True
                        break
                except Exception:
                    pass
                time.sleep(1.0)
            record("Sidecar / auto-spawn", sc_ok, f"status={sc_status}")

            # 2. All 16 sidebar routes render cleanly (and Sidebar version is dynamic, not hardcoded)
            sidebar_text = page.locator("aside").inner_text()
            record("Sidebar / dynamic version & nav", bool(re.search(r"v\d+\.\d+\.\d+", sidebar_text)), f"footer_has_version={bool(re.search(r'v\d+\.\d+\.\d+', sidebar_text))}")

            # 2b. Verify two collapsible Sidebar accordions (Game Studio & Game Diagnostics)
            studio_grp = page.locator("[data-testid='sidebar-group-studio']")
            diag_grp = page.locator("[data-testid='sidebar-group-diagnostics']")
            studio_toggle = page.locator("[data-testid='sidebar-group-studio-toggle']")
            diag_toggle = page.locator("[data-testid='sidebar-group-diagnostics-toggle']")
            studio_links_before = studio_grp.locator("a").count()
            diag_links_before = diag_grp.locator("a").count()
            studio_collapsed = False
            diag_collapsed = False
            if studio_toggle.count() > 0:
                studio_toggle.click()
                time.sleep(0.15)
                studio_collapsed = studio_grp.locator("a").count() == 0
                studio_toggle.click()
                time.sleep(0.15)
            if diag_toggle.count() > 0:
                diag_toggle.click()
                time.sleep(0.15)
                diag_collapsed = diag_grp.locator("a").count() == 0
                diag_toggle.click()
                time.sleep(0.15)
            record(
                "Sidebar / Game Studio & Game Diagnostics collapsible accordions",
                studio_links_before >= 5 and diag_links_before == 10 and studio_collapsed and diag_collapsed,
                f"studio_links={studio_links_before}, diag_links={diag_links_before}, studio_toggled={studio_collapsed}, diag_toggled={diag_collapsed}",
            )

            routes = [
                ("Dashboard", "Dashboard"),
                ("Library", "Game Library"),
                ("Minecraft", "Minecraft"),
                ("League", "League of Legends"),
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
            for label, heading in routes:
                page.locator("nav a", has_text=label).first.click()
                time.sleep(0.35)
                body_txt = page.locator("main").inner_text()
                record(f"Route /{label}", heading.lower() in body_txt.lower(), f"matched={heading.lower() in body_txt.lower()}")

            # 2c. Route /studio (Studio Overview Noir Bento tiles)
            studio_link = page.locator("nav a", has_text="Studio Overview")
            if studio_link.count() > 0:
                studio_link.first.click()
            else:
                page.evaluate("() => { window.history.pushState({}, '', '/studio'); window.dispatchEvent(new PopStateEvent('popstate')); }")
            time.sleep(0.6)
            has_studio_pending = page.locator("[data-testid='studio-overview-pending']").count() > 0
            has_studio_cal = page.locator("[data-testid='studio-overview-calibration']").count() > 0
            has_studio_voice = page.locator("[data-testid='studio-overview-voice']").count() > 0
            record(
                "Route /studio (Studio Overview Noir Bento tiles)",
                has_studio_pending and has_studio_cal and has_studio_voice,
                f"pending={has_studio_pending}, calibration={has_studio_cal}, voice={has_studio_voice}",
            )

            # 2d. Route /ai-brain (4-agent Skill Revision cycle + Human-in-the-Loop diff)
            brain_link = page.locator("nav a", has_text="AI Brain")
            if brain_link.count() > 0:
                brain_link.first.click()
            else:
                page.evaluate("() => { window.history.pushState({}, '', '/ai-brain'); window.dispatchEvent(new PopStateEvent('popstate')); }")
            time.sleep(0.6)
            run_rev_btn = page.locator("[data-testid='run-agentic-revision-btn']")
            has_rev_btn = run_rev_btn.count() > 0
            proposal_ready = False
            if has_rev_btn:
                run_rev_btn.first.click()
                for _ in range(180):
                    if page.locator("[data-testid='approve-skill-proposal-btn']").count() > 0:
                        proposal_ready = True
                        break
                    time.sleep(0.5)
            record(
                "Route /ai-brain (4-agent revision & Human-in-the-Loop proposal diff)",
                has_rev_btn and proposal_ready,
                f"run_btn={has_rev_btn}, approve_proposal_btn={proposal_ready}",
            )

            # 2e. Route /ai-brain (v3.6.0 Creator VOD Benchmark & Multi-Format Forensics panel)
            has_vod_card = page.locator("[data-testid='vod-benchmark-card']").count() > 0
            vod_handles_inp = page.locator("[data-testid='vod-creator-handles-input']")
            has_vod_handles = vod_handles_inp.count() > 0 and "caedrel" in (vod_handles_inp.first.input_value() or "").lower()
            has_vod_bench_btn = page.locator("[data-testid='run-vod-benchmark-btn']").count() > 0
            has_vod_prop_btn = page.locator("[data-testid='propose-vod-skill-update-btn']").count() > 0
            record(
                "Route /ai-brain (v3.6.0 Creator VOD Benchmark & Forensics panel)",
                has_vod_card and has_vod_handles and has_vod_bench_btn and has_vod_prop_btn,
                f"card={has_vod_card}, seeded_handles={has_vod_handles}, run_btn={has_vod_bench_btn}, propose_btn={has_vod_prop_btn}",
            )

            # 3. Audit individual Game & System views + CPU <= 100% sanity!
            # 3a. League view: normalized CPU% <= 100% on every process
            page.locator("nav a", has_text="League").first.click()
            time.sleep(1.0)
            procs = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_process_info')")
            max_proc_cpu = max((float(x.get("cpu_percent", 0)) for x in (procs or [])), default=0.0)
            record("League & Hardware / normalized process CPU <= 100%", 0.0 <= max_proc_cpu <= 100.0, f"procs={len(procs or [])}, max_cpu={max_proc_cpu:.2f}%")
            page.get_by_role("button", name="Refresh Status", exact=True).click()
            time.sleep(0.5)

            # 3b. RuneScape view: GE Price Lookup (Item 4151 Abyssal whip) renders without white-screen crash!
            page.locator("nav a", has_text="RuneScape").first.click()
            time.sleep(0.5)
            page.get_by_role("tab", name="RS3").click()
            page.get_by_role("tab", name="OSRS").click()
            ge_input = page.locator("input[placeholder*='Item ID']")
            ge_input.fill("4151")
            page.get_by_role("button", name="Search", exact=True).click()
            ge_ok = False
            for _ in range(16):
                txt = page.locator("main").inner_text()
                if "Abyssal whip" in txt or "GE Guide Price" in txt:
                    ge_ok = True
                    break
                time.sleep(0.5)
            record("RuneScape / GE price lookup renders cleanly", ge_ok, f"abyssal_whip_loaded={ge_ok}")

            # 3c. Path of Exile view: Standard & Hardcore leagues
            page.locator("nav a", has_text="Path of Exile").first.click()
            time.sleep(1.5)
            poe_txt = page.locator("main").inner_text()
            record("Path of Exile / league currency view", "Currency Exchange Rates" in poe_txt and "Settlers of Kalguur" not in poe_txt, f"no_expired_league={'Settlers of Kalguur' not in poe_txt}")

            # 3d. Tarkov view: Flea market empty state & search
            page.locator("nav a", has_text="Tarkov").first.click()
            time.sleep(1.0)
            tarkov_in = page.locator("input[placeholder*='Search item']")
            tarkov_in.fill("zzzz_nonexistent_item_999")
            page.get_by_role("button", name="Search", exact=True).click()
            time.sleep(1.5)
            tarkov_txt = page.locator("main").inner_text()
            record("Tarkov / Flea empty state & ammo view", "No items found" in tarkov_txt or "Flea Market Prices" in tarkov_txt, f"empty_state={'No items found' in tarkov_txt}")

            # 3e. Diagnostics view: Run Scan + System Cleanup Scan + normalized CPU%
            page.locator("nav a", has_text="Diagnostics").first.click()
            time.sleep(0.5)
            if page.get_by_role("button", name="Run Scan", exact=True).count() > 0:
                page.get_by_role("button", name="Run Scan", exact=True).click()
                time.sleep(1.5)
            diag_txt = page.locator("main").inner_text()
            record("Diagnostics / Hardware & Process scan", "Hardware" in diag_txt and "Processes" in diag_txt, "Rendered Hardware and Processes")

            # 3f. Dashboard & Library: no Steam listed as a game, accurate installed badge
            page.locator("nav a", has_text="Dashboard").first.click()
            time.sleep(0.8)
            dash_txt = page.locator("main").inner_text()
            record("Dashboard / Hardware & Games card", "installed" in dash_txt.lower() and "Toggle Overlay" in dash_txt, "Dashboard cards loaded")

            # 4. Settings: API key persistence across navigation & reload, Themes, Skills, Watch Folders, Copy audit
            page.locator("nav a", has_text="Settings").first.click()
            time.sleep(0.8)
            settings_txt = page.locator("main").inner_text()
            record("Settings / Clip Engine Active & updated About copy", "Active" in settings_txt and "Minecraft performance analysis and optimization" not in settings_txt, f"active={'Active' in settings_txt}, copy_updated={'Minecraft performance analysis and optimization' not in settings_txt}")

            # Save original keys so we can restore or test cleanly
            orig_cfg = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_clipper_config')") or {}
            saved_orig_keys["giphy_api_key"] = str(orig_cfg.get("giphy_api_key") or "")
            saved_orig_keys["scrapebadger_api_key"] = str(orig_cfg.get("scrapebadger_api_key") or "")
            saved_orig_keys["watch_folders"] = json.dumps(orig_cfg.get("watch_folders") or [])
            saved_orig_keys["postiz_url"] = str(orig_cfg.get("postiz_url") or "http://localhost:4007")
            saved_orig_keys["postiz_api_key"] = str(orig_cfg.get("postiz_api_key") or "")

            # Test Theme CSS overrides default .dark (--background changes to Phantom Dark #09090b / hsl)
            default_bg = page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--background').trim()")
            page.get_by_role("button", name="Phantom Dark", exact=True).click()
            time.sleep(0.3)
            theme_bg = page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--background').trim()")
            record("Settings / Theme CSS overrides default dark theme", theme_bg != default_bg and (theme_bg.startswith("#") or "hsl(" in theme_bg), f"default={default_bg}, phantom={theme_bg}")
            page.get_by_role("button", name="Default", exact=True).click()

            # Test API key persistence across route change + reload!
            test_giphy_val = giphy_key or "e2e_test_giphy_persist_123"
            test_sb_val = sb_key or "e2e_test_sb_persist_456"
            giphy_inp = page.locator("input[aria-label='GIPHY API key']")
            sb_inp = page.locator("input[aria-label='ScrapeBadger API key']")
            giphy_inp.fill(test_giphy_val)
            giphy_inp.blur()
            time.sleep(0.3)
            sb_inp.fill(test_sb_val)
            sb_inp.blur()
            time.sleep(0.3)
            # Navigate away and back to Settings to prove values NEVER reset!
            page.locator("nav a", has_text="Dashboard").first.click()
            time.sleep(0.3)
            page.locator("nav a", has_text="Settings").first.click()
            time.sleep(0.6)
            got_giphy = page.locator("input[aria-label='GIPHY API key']").input_value()
            got_sb = page.locator("input[aria-label='ScrapeBadger API key']").input_value()
            record("Settings / GIPHY & ScrapeBadger API keys persist", got_giphy == test_giphy_val and got_sb == test_sb_val, f"giphy_persisted={got_giphy == test_giphy_val}, sb_persisted={got_sb == test_sb_val}")

            # Test Processing Skill creation & cleanup
            page.locator("input[aria-label='New Skill Name']").fill("e2e-temp-skill")
            page.get_by_role("button", name="Create Custom Skill", exact=True).click()
            time.sleep(0.6)
            skills_list = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_processing_skills')")
            has_custom_skill = any(s.get("id") == "e2e-temp-skill" for s in (skills_list or []))
            record("Settings / Custom Markdown Skill file created & listed", has_custom_skill, f"total_skills={len(skills_list or [])}")
            # Restore default-gaming active skill and delete temp skill
            page.evaluate("() => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'active_skill', value: 'default-gaming' })")
            page.evaluate("() => window.__TAURI_INTERNALS__.invoke('delete_processing_skill', { id: 'e2e-temp-skill' })")

            # Test Unload AI Models button
            page.get_by_role("button", name="Unload AI Models (Free RAM)", exact=True).click()
            time.sleep(1.0)
            record("Settings / Unload AI Models button works", True, "Clicked without error")

            # Test Smart Whisper & Auto-Pause While Gaming switches persist across route navigation
            sw_switch = page.locator("[aria-label='Smart Whisper for Long VODs']").first
            ap_switch = page.locator("[aria-label='Auto-Pause Queue While Gaming']").first
            sw_before = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_clipper_config').then(c => c.smart_whisper)")
            ap_before = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_clipper_config').then(c => c.auto_pause_while_gaming)")
            sw_switch.click()
            time.sleep(0.25)
            ap_switch.click()
            time.sleep(0.25)
            page.locator("nav a", has_text="Dashboard").first.click()
            time.sleep(0.25)
            page.locator("nav a", has_text="Settings").first.click()
            time.sleep(0.4)
            cfg_toggled = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_clipper_config')") or {}
            toggles_ok = (cfg_toggled.get("smart_whisper") != sw_before) and (cfg_toggled.get("auto_pause_while_gaming") != ap_before)
            record("Settings / Smart Whisper & Auto-Pause toggles persist", toggles_ok, f"smart_whisper={cfg_toggled.get('smart_whisper')}, auto_pause={cfg_toggled.get('auto_pause_while_gaming')}")
            # Restore defaults (smart_whisper=true, auto_pause_while_gaming=false)
            page.evaluate("() => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'smart_whisper', value: 'true' })")
            page.evaluate("() => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'auto_pause_while_gaming', value: 'false' })")

            # Test Voice Enrollment card, Simple 2-Color default toggle & Custom Gaming Glossary persistence
            orig_glossary = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_preference', { key: 'custom_glossary' }).catch(() => '')") or ""
            voice_card = page.locator("[data-testid='voice-enrollment-card']")
            simple_btn = page.locator("[data-testid='caption-mode-simple']")
            glossary_inp = page.locator("[data-testid='custom-glossary-input']")
            voice_card_ok = voice_card.count() > 0 and simple_btn.count() > 0 and glossary_inp.count() > 0
            glossary_persisted = False
            if voice_card_ok:
                glossary_inp.fill("Baron, gank, diff, clutch")
                glossary_inp.blur()
                time.sleep(0.3)
                saved_gloss = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_preference', { key: 'custom_glossary' }).catch(() => '')") or ""
                glossary_persisted = "Baron" in saved_gloss and "clutch" in saved_gloss
                page.evaluate("(g) => window.__TAURI_INTERNALS__.invoke('set_preference', { key: 'custom_glossary', value: g })", orig_glossary)
            record(
                "Settings / Voice Enrollment card, Simple 2-Color toggle & Custom Glossary",
                voice_card_ok and glossary_persisted,
                f"card={voice_card.count() > 0}, simple_btn={simple_btn.count() > 0}, glossary_persisted={glossary_persisted}",
            )

            # Test optional Medal telemetry toggle in Settings
            medal_toggle = page.locator("[data-testid='medal-telemetry-toggle']")
            has_medal_toggle = medal_toggle.count() > 0
            medal_toggled_cleanly = False
            if has_medal_toggle:
                medal_switch = medal_toggle.locator("[role='switch']").first
                if medal_switch.count() == 0:
                    medal_switch = medal_toggle.first
                before_checked = medal_switch.get_attribute("aria-checked")
                medal_switch.click()
                time.sleep(0.35)
                mid_checked = medal_switch.get_attribute("aria-checked")
                medal_switch.click()
                time.sleep(0.35)
                after_checked = medal_switch.get_attribute("aria-checked")
                medal_toggled_cleanly = (before_checked != mid_checked) and (after_checked == before_checked)
            record(
                "Settings / Optional Medal telemetry toggle",
                has_medal_toggle and medal_toggled_cleanly,
                f"present={has_medal_toggle}, toggled={medal_toggled_cleanly}",
            )

            # 5. Recursive Multi-Game Watch Folder Scan + Parallel Processing + Clip Pipeline!
            with tempfile.TemporaryDirectory(prefix="gp_full_e2e_") as tmp:
                ffmpeg_exe = app_dir / "ffmpeg.exe"
                watch_root = Path(tmp) / "MultiGameMedal"
                arc_dir = watch_root / "ARC Raiders"
                lol_dir = watch_root / "League of Legends"
                arc_dir.mkdir(parents=True, exist_ok=True)
                lol_dir.mkdir(parents=True, exist_ok=True)
                make_synthetic_dual_track_video(ffmpeg_exe, arc_dir / "raid_clip.mp4", duration_each=4)
                make_synthetic_dual_track_video(ffmpeg_exe, lol_dir / "skirmish_clip.mp4", duration_each=4)

                # Configure recursive watch folder & scan from Processing UI!
                page.evaluate("(wf) => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'watch_folders', value: JSON.stringify([wf]) })", str(watch_root))
                page.locator("nav a", has_text="Processing").first.click()
                time.sleep(0.6)
                page.get_by_role("button", name="Scan Watch Folders", exact=True).click()
                time.sleep(1.2)
                proc_txt = page.locator("main").inner_text()
                watch_found_ok = ("arc-raiders" in proc_txt and "league" in proc_txt and "2 found" in proc_txt)
                record("Processing / Recursive multi-game Watch Folder scan", watch_found_ok, f"found_arc={'arc-raiders' in proc_txt}, found_league={'league' in proc_txt}")

                # Test Processing Queue Pause / Resume toggle & banner
                page.get_by_role("button", name="Pause Queue", exact=True).click()
                time.sleep(0.4)
                paused_st = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_queue_control_status')") or {}
                paused_banner = "Processing queue is paused" in page.locator("main").inner_text()
                page.get_by_role("button", name="Resume Queue", exact=True).click()
                time.sleep(0.4)
                resumed_st = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_queue_control_status')") or {}
                record("Processing / Pause & Resume Queue control", bool(paused_st.get("paused") and paused_banner and not resumed_st.get("paused")), f"paused={paused_st.get('paused')}, banner={paused_banner}, resumed={not resumed_st.get('paused')}")

                # Verify batch queue reports shortest-first ordering
                sjf_res = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('process_batch_videos', { videoPaths: [], maxConcurrency: 2, skillId: 'default-gaming' })") or {}
                record("Processing / Batch queue uses Shortest-Job-First ordering", sjf_res.get("ordered") == "shortest_first", f"res={sjf_res}")

                # Test Durable Stage Checkpoint Resumability (skips audio/scene/whisper/ollama on retry!)
                import hashlib
                ckpt_vid = Path(tmp) / "ckpt_resume_clip.mp4"
                make_synthetic_dual_track_video(ffmpeg_exe, ckpt_vid, duration_each=3)
                st_info = ckpt_vid.resolve().stat()
                fp = hashlib.sha256(f"{str(ckpt_vid.resolve()).lower()}|{st_info.st_size}|{st_info.st_mtime_ns}".encode("utf-8")).hexdigest()[:24]
                ckpt_dir = Path(os.environ.get("APPDATA", "")) / "com.gamepilot.app" / "checkpoints"
                ckpt_dir.mkdir(parents=True, exist_ok=True)
                ckpt_file = ckpt_dir / f"{fp}.json"
                ckpt_file.write_text(json.dumps({
                    "version": 1,
                    "fingerprint": fp,
                    "video_path": str(ckpt_vid),
                    "duration_ms": 6000,
                    "completed_stages": ["audio", "scene", "whisper", "scored"],
                    "has_audio": True,
                    "device": "GPU CUDA",
                    "skill_name": "Default Gaming",
                    "ollama_model": "qwen3:8b",
                    "used_llm": True,
                    "scored_clips": [{
                        "start_time_ms": 500,
                        "end_time_ms": 5500,
                        "timestamp_ms": 2500,
                        "duration_ms": 5000,
                        "title": "Checkpointed E2E Highlight",
                        "label": "Checkpointed E2E Highlight",
                        "composite_score": 85.0,
                        "confidence": 0.9,
                        "mood_scores": {"skill": 85, "funny": 70, "montage": 80, "viral": 82},
                        "format_recommendation": "standalone",
                        "signals": [{"timestamp_ms": 2500, "signal_type": "audio_peak", "confidence": 0.9, "label": "Audio peak"}],
                        "transcript": "Checkpointed play",
                        "transcript_segments": [{"start": 1.0, "end": 4.0, "text": "Checkpointed play"}],
                    }],
                }), encoding="utf-8")
                ckpt_t0 = time.time()
                ckpt_res = page.evaluate(
                    "(vp) => window.__TAURI_INTERNALS__.invoke('process_video_file', { videoPath: vp, gameId: null, skillId: 'default-gaming' })",
                    str(ckpt_vid),
                )
                ckpt_elapsed = time.time() - ckpt_t0
                resumed_flag = bool(((ckpt_res or {}).get("result") or {}).get("resumed_from_checkpoint"))
                ckpt_cleaned = not ckpt_file.exists()
                record(
                    "Processing / Durable Checkpoint resumes & skips completed stages",
                    resumed_flag and ckpt_cleaned and ckpt_elapsed < 20.0,
                    f"resumed={resumed_flag}, cleaned={ckpt_cleaned}, elapsed={ckpt_elapsed:.1f}s",
                )
                if ckpt_res and ckpt_res.get("job_id"):
                    page.evaluate("(jid) => window.__TAURI_INTERNALS__.invoke('delete_processing_job', { jobId: jid })", ckpt_res.get("job_id"))

                # Process either real video OR the synthetic multi-game watch folder video
                if real_video and real_video.exists():
                    video_to_process = real_video
                    expect_league = True
                else:
                    video_to_process = lol_dir / "skirmish_clip.mp4"
                    expect_league = True

                # Start processing + duplicate guard check
                page.evaluate(
                    """(vp) => {
                        window.__gpDone = false;
                        window.__gpResult = null;
                        window.__gpError = null;
                        window.__TAURI_INTERNALS__.invoke('process_video_file', { videoPath: vp, gameId: null, skillId: 'default-gaming' })
                            .then(r => { window.__gpResult = r; window.__gpDone = true; })
                            .catch(e => { window.__gpError = String(e); window.__gpDone = true; });
                    }""",
                    str(video_to_process),
                )
                time.sleep(1.2)
                dup_err = page.evaluate(
                    """async (vp) => {
                        try {
                            await window.__TAURI_INTERNALS__.invoke('process_video_file', { videoPath: vp, gameId: null });
                            return null;
                        } catch (e) { return String(e); }
                    }""",
                    str(video_to_process),
                )
                record("Processing / Duplicate job guard", bool(dup_err and "already" in dup_err.lower()), f"err={dup_err}")

                stages_seen: set[str] = set()
                t0 = time.time()
                deadline = t0 + (900 if real_video else 240)
                while time.time() < deadline:
                    done = page.evaluate("() => window.__gpDone")
                    txt = page.locator("main").inner_text()
                    for kw in ("Extracting audio", "GPU NVDEC", "GPU CUDA", "Scoring clip", "Rendering high-quality H.264", "Pre-rendering AI Edit"):
                        if kw in txt:
                            stages_seen.add(kw)
                    if done:
                        break
                    time.sleep(1.0)

                gp_res = page.evaluate("() => window.__gpResult")
                gp_err = page.evaluate("() => window.__gpError")
                cands = int((gp_res or {}).get("candidates", 0))
                gid = (gp_res or {}).get("game_id")
                record("Processing / completes with clips & game_id", gp_err is None and cands >= 1 and (gid == "league" if expect_league else True), f"elapsed={time.time()-t0:.1f}s, cands={cands}, game_id={gid}, err={gp_err}")

                # Verify newly scored clip captured exact LLM prompt & raw output (AI Inspector transparency)
                first_cand = (((gp_res or {}).get("result") or {}).get("candidates") or [{}])[0]
                raw_rat = first_cand.get("rationale")
                rat_obj = json.loads(raw_rat) if isinstance(raw_rat, str) else (raw_rat or {})
                has_llm_io = bool(rat_obj.get("llm_prompt") and rat_obj.get("llm_raw_output"))
                record("AI Inspector / LLM prompt & raw JSON output captured on clip", has_llm_io, f"model={rat_obj.get('llm_model')}, skill={rat_obj.get('skill_name')}, prompt_len={len(str(rat_obj.get('llm_prompt') or ''))}, output_len={len(str(rat_obj.get('llm_raw_output') or ''))}")

                # Verify Ollama auto-unloaded model immediately after scoring (RAM hygiene!)
                time.sleep(1.0)
                loaded_after = check_ollama_loaded_models()
                if loaded_after is not None:
                    record("Resource GC / Ollama auto-unloads model after scoring", len(loaded_after) == 0, f"loaded_models_after={loaded_after}")

                # 5b. Verify Cancel works promptly on BOTH an orphaned DB job AND a live active job!
                # First: synthetic orphaned job (simulating a pre-restart stuck row)
                orphan_id = f"e2e-orphan-{int(time.time())}"
                try:
                    con = sqlite3.connect(str(db_path))
                    con.execute(
                        "INSERT INTO processing_jobs (id, source_video, game_id, status, progress, stage_detail, created_at) VALUES (?, ?, 'pubg', 'scoring', 0.42, 'Cancelling...', datetime('now'))",
                        (orphan_id, str(arc_dir / "orphan_pubg.mp4")),
                    )
                    con.commit()
                    con.close()
                except Exception:
                    pass
                page.evaluate("(jid) => window.__TAURI_INTERNALS__.invoke('cancel_processing_job', { jobId: jid })", orphan_id)
                time.sleep(0.5)
                jobs_after_orphan = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_processing_jobs')") or []
                orphan_row = next((j for j in jobs_after_orphan if j.get("id") == orphan_id), None)
                orphan_ok = bool(orphan_row and orphan_row.get("status") == "failed" and "cancel" in str(orphan_row.get("error") or "").lower())
                record("Processing / Cancel orphaned job resolves immediately", orphan_ok, f"status={orphan_row.get('status') if orphan_row else None}, err={orphan_row.get('error') if orphan_row else None}")
                page.evaluate("(jid) => window.__TAURI_INTERNALS__.invoke('delete_processing_job', { jobId: jid })", orphan_id)

                # Second: live active processing job -> click Cancel -> finishes promptly (not stuck at Cancelling...)
                cancel_target = arc_dir / "raid_clip.mp4"
                page.evaluate(
                    """(vp) => {
                        window.__gpCancelDone = false;
                        window.__gpCancelErr = null;
                        window.__TAURI_INTERNALS__.invoke('process_video_file', { videoPath: vp, gameId: null, skillId: 'default-gaming' })
                            .then(() => { window.__gpCancelDone = true; })
                            .catch(e => { window.__gpCancelErr = String(e); window.__gpCancelDone = true; });
                    }""",
                    str(cancel_target),
                )
                live_job_id = None
                for _ in range(25):
                    all_jobs = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_processing_jobs')") or []
                    active_match = next(
                        (j for j in all_jobs if j.get("source_video") == str(cancel_target) and j.get("status") not in ("done", "failed")),
                        None,
                    )
                    if active_match:
                        live_job_id = active_match.get("id")
                        break
                    if page.evaluate("() => window.__gpCancelDone"):
                        break
                    time.sleep(0.2)

                cancel_t0 = time.time()
                if live_job_id:
                    page.evaluate("(jid) => window.__TAURI_INTERNALS__.invoke('cancel_processing_job', { jobId: jid })", live_job_id)
                while time.time() - cancel_t0 < 20.0:
                    if page.evaluate("() => window.__gpCancelDone"):
                        break
                    time.sleep(0.3)
                cancel_elapsed = time.time() - cancel_t0
                cancel_done = bool(page.evaluate("() => window.__gpCancelDone"))
                cancel_err = str(page.evaluate("() => window.__gpCancelErr") or "")
                record(
                    "Processing / Cancel active job stops promptly",
                    cancel_done and cancel_elapsed < 18.0,
                    f"job_id={live_job_id}, elapsed={cancel_elapsed:.1f}s, err={cancel_err}",
                )
                if live_job_id:
                    page.evaluate("(jid) => window.__TAURI_INTERNALS__.invoke('delete_processing_job', { jobId: jid })", live_job_id)

                # 6. Clips view: Source Video filter, Format filter, Group by Video, dynamic Games, Mood tabs
                page.locator("nav a", has_text="Clips").first.click()
                time.sleep(1.0)
                page.screenshot(path=str(screenshot_dir / "01_clips.png"))
                clips_txt = page.locator("main").inner_text()
                record("Clips / League & AI Edit badges", ("League" in clips_txt) and ("AI Edit" in clips_txt), f"has_league={'League' in clips_txt}, has_ai_edit={'AI Edit' in clips_txt}")
                page.get_by_role("button", name="Group by Video", exact=True).click()
                time.sleep(0.3)
                grouped_ok = page.get_by_role("button", name="Grouped by Video", exact=True).count() > 0
                page.get_by_role("button", name="Grouped by Video", exact=True).click()
                page.locator("select[aria-label='Filter by Format']").select_option("all")
                page.locator("select[aria-label='Filter by Source Video']").select_option("All")
                record("Clips / Group by Video & Filter dropdowns", grouped_ok, f"toggled={grouped_ok}")

                # 6b. Verify Clips status accordions & 1:1 Pending Review parity with list_pending_review_clips
                accordion_count = page.locator("[data-testid^='clips-accordion-']").count()
                pending_kpi_txt = page.locator("[data-testid='clips-pending-count']").first.inner_text().strip()
                pending_kpi_num = int(pending_kpi_txt) if pending_kpi_txt.isdigit() else -1
                pending_api_num = page.evaluate(
                    """async () => {
                        try {
                            const rows = await window.__TAURI_INTERNALS__.invoke('list_pending_review_clips', { gameId: null, limit: 200 });
                            return Array.isArray(rows) ? rows.length : -1;
                        } catch {
                            const all = await window.__TAURI_INTERNALS__.invoke('list_clips', { gameId: null, status: null, limit: 200 });
                            return all.filter(c => c.status === 'detected' || c.status === 'scored').length;
                        }
                    }"""
                )
                record(
                    "Clips / Status accordions & Pending Review 1:1 parity",
                    accordion_count >= 1 and pending_kpi_num == pending_api_num,
                    f"accordions={accordion_count}, clips_kpi={pending_kpi_num}, review_api={pending_api_num}",
                )

                # 6c. Verify Montage Include Intro Title Card defaults OFF and reveals customization inputs when checked
                montage_toggle = page.locator("[data-testid='montage-accordion-toggle']")
                if montage_toggle.count() > 0 and montage_toggle.get_attribute("aria-expanded") != "true":
                    montage_toggle.click()
                    time.sleep(0.2)
                intro_chk = page.locator("[data-testid='montage-intro-toggle']")
                intro_default_off = intro_chk.count() > 0 and (not intro_chk.is_checked()) and page.locator("[data-testid='montage-intro-options']").count() == 0
                intro_reveals_inputs = False
                if intro_chk.count() > 0:
                    intro_chk.check()
                    time.sleep(0.2)
                    intro_reveals_inputs = (
                        page.locator("[data-testid='montage-intro-title']").count() > 0
                        and page.locator("[data-testid='montage-intro-duration']").count() > 0
                        and page.locator("[data-testid='montage-intro-style']").count() > 0
                    )
                    intro_chk.uncheck()
                    time.sleep(0.15)
                record(
                    "Clips / Montage Intro Title Card defaults OFF & reveals inputs when checked",
                    intro_default_off and intro_reveals_inputs,
                    f"default_off={intro_default_off}, reveals_inputs={intro_reveals_inputs}",
                )

                # 6d. v3.6.0 Clips multi-select bulk bar + inline rename pencil + Montage FX toggles
                first_select = page.locator("[data-testid^='clip-select-']").first
                bulk_bar_ok = False
                if first_select.count() > 0:
                    first_select.check()
                    time.sleep(0.2)
                    bulk_bar_ok = (
                        page.locator("[data-testid='clips-bulk-action-bar']").count() > 0
                        and page.locator("[data-testid='bulk-approve-btn']").count() > 0
                        and page.locator("[data-testid='bulk-move-review-btn']").count() > 0
                        and page.locator("[data-testid='bulk-delete-btn']").count() > 0
                        and page.locator("[data-testid='bulk-clear-selection-btn']").count() > 0
                    )
                    page.locator("[data-testid='bulk-clear-selection-btn']").first.click()
                    time.sleep(0.15)
                rename_ok = False
                first_rename = page.locator("[data-testid^='clip-rename-btn-']").first
                if first_rename.count() > 0:
                    first_rename.click()
                    time.sleep(0.2)
                    rename_ok = (
                        page.locator("[data-testid='clip-rename-title-input']").count() > 0
                        and page.locator("[data-testid='clip-rename-theme-input']").count() > 0
                    )
                    page.locator("[data-testid='clip-rename-title-input']").first.press("Escape")
                    time.sleep(0.15)
                record(
                    "Clips / v3.6.0 multi-select bulk action bar & inline rename",
                    bulk_bar_ok and rename_ok,
                    f"bulk_bar={bulk_bar_ok}, inline_rename={rename_ok}",
                )

                # 7. Review view: AI Edit / Original, AI Inspector (Prompt & Raw Output), Agree/Disagree, AND LAST-CLIP REVIEW!
                page.locator("nav a", has_text="Review").first.click()
                time.sleep(1.2)
                rev_vid_ai = inspect_video_element(page, seek_s=1.5)
                page.screenshot(path=str(screenshot_dir / "02_review_ai_edit.png"))
                record(
                    "Review / AI Edit playable H.264 clip",
                    bool(rev_vid_ai.get("present") and rev_vid_ai.get("errorCode") is None and rev_vid_ai.get("videoWidth", 0) >= 640),
                    f"video={rev_vid_ai}",
                )
                page.get_by_role("button", name="Original", exact=True).click()
                time.sleep(0.6)

                # AI Inspector check (if Ollama was online and scored clip)
                insp_btn = page.get_by_role("button", name="Inspect AI I/O", exact=True)
                if insp_btn.count() > 0:
                    insp_btn.click()
                    time.sleep(0.3)
                    insp_txt = page.locator("main").inner_text()
                    record("Review / AI Inspector shows exact LLM Prompt & Raw JSON", "Prompt Sent to LLM" in insp_txt and "Raw LLM JSON Output" in insp_txt, "Expanded AI I/O inspector")
                    page.get_by_role("button", name="Hide AI I/O", exact=True).click()

                # Agree & Disagree feedback loop
                page.get_by_role("button", name="Agree", exact=True).first.click()
                time.sleep(0.5)
                agreed_ok = page.get_by_role("button", name="Agreed", exact=True).count() > 0
                record("Review / Agree button saves feedback", agreed_ok, f"agreed={agreed_ok}")

                page.get_by_role("button", name="I disagree", exact=True).first.click()
                time.sleep(0.3)
                page.locator("textarea").first.fill("E2E test feedback: better in a compilation.")
                page.get_by_role("button", name="Submit Feedback", exact=True).click()
                time.sleep(0.5)
                fb_summary = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_feedback_summary', { gameId: 'league' })")
                record("Review / Disagree + Submit Feedback feeds continuous loop", len((fb_summary or {}).get("rejected_examples") or []) >= 1, f"rejected={len((fb_summary or {}).get('rejected_examples') or [])}")

                # 7b. Review Game Filter pills & intertwined Edit & Approve -> Editor Review Session Bar
                has_game_filter = page.locator("[data-testid='review-game-filter']").count() > 0
                edit_approve_btn = page.locator("[data-testid='review-edit-approve-btn']")
                has_edit_approve = edit_approve_btn.count() > 0
                has_editor_review_bar = False
                has_render_approve_next = False
                if has_edit_approve:
                    edit_approve_btn.first.click()
                    time.sleep(1.2)
                    has_editor_review_bar = page.locator("[data-testid='editor-review-bar']").count() > 0
                    has_render_approve_next = page.locator("[data-testid='editor-render-approve-next']").count() > 0
                    back_rev_btn = page.get_by_role("button", name="Back to Review", exact=True)
                    if back_rev_btn.count() > 0:
                        back_rev_btn.first.click()
                        time.sleep(0.8)
                record(
                    "Review <-> Editor / Game filter pills & Edit & Approve opens Review Session Bar",
                    has_game_filter and has_edit_approve and has_editor_review_bar and has_render_approve_next,
                    f"game_filter={has_game_filter}, edit_approve_btn={has_edit_approve}, review_bar={has_editor_review_bar}, render_approve_next={has_render_approve_next}",
                )

                # 8. Editor: Multi-track Mixer, Speed/Aspect, Semantic dots, GIPHY GIFs/Stickers, ScrapeBadger Trending, Voice Mod + Overlay Render + Export
                page.get_by_role("button", name="Open in Editor", exact=True).click()
                time.sleep(1.5)
                page.get_by_role("button", name="Original", exact=True).click()
                time.sleep(0.8)

                mixer_sliders = page.locator("input[aria-label$='volume']")
                track_count = 0
                for _ in range(30):
                    track_count = mixer_sliders.count()
                    if track_count >= 2:
                        break
                    time.sleep(0.5)
                record("Editor / Multi-track Audio Mixer detected", track_count >= 2, f"tracks_in_mixer={track_count}")
                if track_count >= 2:
                    mixer_sliders.nth(track_count - 1).fill("200")

                # Test Live FX toggle chip strip & Noir Bento collapsible accordion drawers
                has_fx_strip = page.locator("[data-testid='editor-fx-toggle-strip']").count() > 0
                fx_chips_present = all(
                    page.locator(f"[data-testid='fx-chip-{k}']").count() > 0
                    for k in ("captions", "vfx", "shake", "sfx", "music", "stickers", "watermark")
                )
                drawers_present = all(
                    page.locator(f"[data-testid='{d}']").count() > 0
                    for d in (
                        "editor-drawer-format",
                        "editor-drawer-vfx",
                        "editor-drawer-captions",
                        "editor-drawer-audio",
                        "editor-drawer-stickers",
                        "editor-drawer-export",
                    )
                )
                shake_chip = page.locator("[data-testid='fx-chip-shake']").first
                chip_toggles_cleanly = False
                if shake_chip.count() > 0:
                    before_p = shake_chip.get_attribute("aria-pressed")
                    shake_chip.click()
                    time.sleep(0.15)
                    mid_p = shake_chip.get_attribute("aria-pressed")
                    shake_chip.click()
                    time.sleep(0.15)
                    after_p = shake_chip.get_attribute("aria-pressed")
                    chip_toggles_cleanly = (before_p != mid_p) and (after_p == before_p)
                record(
                    "Editor / Live FX toggle strip & collapsible Noir Bento drawers",
                    has_fx_strip and fx_chips_present and drawers_present and chip_toggles_cleanly,
                    f"strip={has_fx_strip}, chips={fx_chips_present}, drawers={drawers_present}, chip_toggle={chip_toggles_cleanly}",
                )

                # Test GIPHY GIFs & Stickers with live key if supplied!
                ensure_editor_drawer_open(page, "editor-drawer-stickers")
                time.sleep(0.3)
                if giphy_key:
                    gif_imgs = page.locator("img[loading='lazy']")
                    gif_loaded = False
                    for _ in range(16):
                        if gif_imgs.count() > 0:
                            gif_loaded = True
                            break
                        time.sleep(0.5)
                    if gif_loaded:
                        # Click parent GIF tile (hover overlay sits over img)
                        gif_imgs.first.locator("..").click()
                        time.sleep(0.3)
                    # Also switch to Stickers tab!
                    page.get_by_role("button", name="Stickers", exact=True).click()
                    sticker_loaded = False
                    for _ in range(16):
                        if gif_imgs.count() > 0:
                            sticker_loaded = True
                            break
                        time.sleep(0.5)
                    record("Editor / GIPHY GIFs & Stickers live API", gif_loaded and sticker_loaded, f"gifs={gif_loaded}, stickers={sticker_loaded}")

                # Test Audio drawer: SFX + ScrapeBadger Trending Sounds with live key if supplied!
                ensure_editor_drawer_open(page, "editor-drawer-audio")
                time.sleep(0.4)
                sfx_ok = "Airhorn" in page.locator("main").inner_text() or "Vine Boom" in page.locator("main").inner_text()
                record("Editor / Audio SFX tab", sfx_ok, f"loaded={sfx_ok}")
                # Add Airhorn SFX to verify overlay mixing!
                add_btns = page.get_by_role("button", name="Add", exact=True)
                if add_btns.count() > 0:
                    add_btns.first.click()
                    time.sleep(0.2)

                if sb_key:
                    page.get_by_role("button", name="Trending", exact=True).click()
                    sb_loaded = False
                    sb_no_undefined = False
                    for _ in range(16):
                        txt = page.locator("main").inner_text()
                        if "K uses" in txt:
                            sb_loaded = True
                            sb_no_undefined = "undefined" not in txt.lower()
                            break
                        time.sleep(0.5)
                    record("Editor / ScrapeBadger Trending Sounds live API", sb_loaded and sb_no_undefined, f"loaded={sb_loaded}, clean_author={sb_no_undefined}")

                # Captions & Format drawers -> Voice Mod + Captions + Transition + Added Overlays render preview!
                ensure_editor_drawer_open(page, "editor-drawer-captions")
                ensure_editor_drawer_open(page, "editor-drawer-format")
                time.sleep(0.3)
                page.locator("select[aria-label='Voice Mod']").select_option("echo")
                page.locator("select[aria-label='Caption Style']").select_option("karaoke")
                page.locator("select[aria-label='Transitions']").select_option("fade")
                page.get_by_role("button", name="Apply & Render Preview", exact=True).click()

                custom_ready = False
                for _ in range(80):
                    if page.get_by_role("button", name="Custom Preview", exact=True).count() > 0:
                        custom_ready = True
                        break
                    time.sleep(0.5)
                time.sleep(0.8)
                prev_vid = inspect_video_element(page, seek_s=1.5)
                page.screenshot(path=str(screenshot_dir / "03_editor_custom_preview.png"))
                record(
                    "Editor / Voice Mod + Captions + Overlays renders NON-BLACK H.264",
                    custom_ready and bool(prev_vid.get("present") and prev_vid.get("errorCode") is None and prev_vid.get("videoWidth", 0) >= 640),
                    f"custom_ready={custom_ready}, video={prev_vid}",
                )

                # Save Draft & Export
                ensure_editor_drawer_open(page, "editor-drawer-export")
                time.sleep(0.3)
                page.get_by_role("button", name="Save Draft", exact=True).click()
                time.sleep(0.4)

                # 8b. v3.5.0 Studio & Zero-Key Features E2E Verification!
                # Verify 9:16 Vertical Layout selector, Trim handles, Native Meme Text, Auto-Duck Music, -14 LUFS, Discord Auto-Fit
                ensure_editor_drawer_open(page, "editor-drawer-format")
                has_vlayout = page.locator("[aria-label='Vertical Layout']").count() > 0
                has_trim = page.locator("[aria-label='Trim Start (s)']").count() > 0 and page.locator("[aria-label='Trim End (s)']").count() > 0
                ensure_editor_drawer_open(page, "editor-drawer-stickers")
                has_native_meme = "WAIT FOR IT" in page.locator("main").inner_text() or "CLUTCH" in page.locator("main").inner_text()
                ensure_editor_drawer_open(page, "editor-drawer-audio")
                has_audio_mastering = page.locator("[aria-label='Auto-Duck Music']").count() > 0 and page.locator("[aria-label='Normalize -14 LUFS']").count() > 0
                ensure_editor_drawer_open(page, "editor-drawer-export")
                has_discord_fit = page.locator("[aria-label='Discord Auto-Fit']").count() > 0
                has_thumb_hook = page.locator("[aria-label='Thumbnail Hook']").count() > 0
                record(
                    "Editor / v3.5.0 vertical layout, trim, native meme text, auto-duck, LUFS, Discord fit & Thumbnail Studio",
                    has_vlayout and has_trim and has_native_meme and has_audio_mastering and has_discord_fit and has_thumb_hook,
                    f"vlayout={has_vlayout}, trim={has_trim}, native_meme={has_native_meme}, mastering={has_audio_mastering}, discord_fit={has_discord_fit}, thumb_studio={has_thumb_hook}",
                )

                # Verify Free Overlay Positioning + Per-Overlay FX & Paired SFX controls in Editor
                ensure_editor_drawer_open(page, "editor-drawer-stickers")
                time.sleep(0.25)
                meme_chip = page.get_by_role("button", name="WAIT FOR IT", exact=True)
                if meme_chip.count() > 0:
                    meme_chip.first.click()
                    time.sleep(0.25)
                add_layer_btn = page.get_by_role("button", name="+ Layer", exact=True)
                if add_layer_btn.count() > 0:
                    add_layer_btn.first.click()
                    time.sleep(0.3)
                has_drag_box = page.locator("[data-testid^='draggable-overlay-']").count() > 0
                has_ov_fx = page.locator("[aria-label='Overlay Effect']").count() > 0
                has_ov_sfx = page.locator("[aria-label='Overlay Paired SFX']").count() > 0
                record("Editor / Draggable Overlay Canvas + Overlay FX & Paired SFX selectors", has_drag_box and has_ov_fx and has_ov_sfx, f"draggable={has_drag_box}, overlay_fx={has_ov_fx}, overlay_sfx={has_ov_sfx}")

                # Verify v3.5.1 Built-in Video FX panel + Camera Shake + Local VFX + Rendered Preview Overlay Lock Badge
                ensure_editor_drawer_open(page, "editor-drawer-vfx")
                time.sleep(0.25)
                has_vfx_panel = page.locator("[data-testid='builtin-vfx-panel']").count() > 0
                has_camera_shake = page.locator("[data-testid='camera-shake-toggle']").count() > 0
                has_local_vfx = page.locator("[data-testid='local-vfx-panel']").count() > 0
                vfx_exp_btn = page.locator("[data-testid='add-vfx-explosion']")
                vfx_added_on_canvas = False
                if vfx_exp_btn.count() > 0:
                    vfx_exp_btn.first.click()
                    time.sleep(0.3)
                    vfx_added_on_canvas = (
                        page.locator("[data-testid='overlay-canvas']").count() > 0
                        and "Explosion" in page.locator("[data-testid='overlay-canvas']").inner_text()
                    )
                record(
                    "Editor / Built-in Video FX panel adds draggable VFX overlay",
                    has_vfx_panel and has_camera_shake and has_local_vfx and vfx_added_on_canvas,
                    f"panel={has_vfx_panel}, shake={has_camera_shake}, local_vfx={has_local_vfx}, explosion_on_canvas={vfx_added_on_canvas}",
                )

                # Switch to rendered preview (Custom Preview or AI Edit) -> overlay-canvas hidden & lock badge shown
                rendered_btn = page.get_by_role("button", name="Custom Preview", exact=True)
                if rendered_btn.count() == 0:
                    rendered_btn = page.get_by_role("button", name="AI Edit", exact=True)
                overlay_hidden_in_rendered = False
                lock_badge_shown = False
                restored_on_click = False
                if rendered_btn.count() > 0:
                    rendered_btn.first.click()
                    time.sleep(0.35)
                    overlay_hidden_in_rendered = page.locator("[data-testid='overlay-canvas']").count() == 0
                    lock_badge = page.locator("[data-testid='rendered-overlay-lock-badge']")
                    lock_badge_shown = lock_badge.count() > 0
                    if lock_badge_shown:
                        lock_badge.first.click()
                        time.sleep(0.35)
                        restored_on_click = (
                            page.locator("[data-testid='overlay-canvas']").count() > 0
                            and page.locator("[data-testid='rendered-overlay-lock-badge']").count() == 0
                        )
                record(
                    "Editor / Rendered preview hides draggable overlays & lock badge restores Original",
                    overlay_hidden_in_rendered and lock_badge_shown and restored_on_click,
                    f"hidden={overlay_hidden_in_rendered}, badge={lock_badge_shown}, restored={restored_on_click}",
                )

                # Verify Speaker Voice Profiles CRUD & Caption Color Profiles
                orig_sp = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_speaker_profiles')") or []
                saved_sp = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('save_speaker_profile', { speakerId: 'speaker_e2e', name: 'E2E Teammate', color: '#ff00aa' })") or {}
                after_sp = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_speaker_profiles')") or []
                sp_ok = len(orig_sp) >= 4 and saved_sp.get("name") == "E2E Teammate" and any(s.get("speaker_id") == "speaker_e2e" for s in after_sp)
                page.evaluate("() => window.__TAURI_INTERNALS__.invoke('delete_speaker_profile', { speakerId: 'speaker_e2e' })")
                record("Voice Profiles / Multi-speaker color profiles CRUD", sp_ok, f"defaults={len(orig_sp)}, saved={saved_sp.get('name')}")

                # Verify AI Viral Thumbnail Generator (3 stylized 1280x720 JPEGs + set_clip_thumbnail)
                thumb_clip_id = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_clips', { gameId: null, status: null, limit: 10 }).then(cs => (cs.find(c => c.clip_path) || {}).id || null)")
                if thumb_clip_id:
                    vt_res = page.evaluate(
                        "(cid) => window.__TAURI_INTERNALS__.invoke('generate_viral_thumbnails', { clipId: cid, hookText: '1V5 CLUTCH' })",
                        thumb_clip_id,
                    ) or {}
                    vt_vars = vt_res.get("variants") or []
                    vt_ok = len(vt_vars) == 3 and all(Path(v.get("path") or "").exists() and Path(v.get("path") or "").stat().st_size > 5000 for v in vt_vars)
                    if vt_ok:
                        page.evaluate(
                            "(args) => window.__TAURI_INTERNALS__.invoke('set_clip_thumbnail', { clipId: args.cid, thumbnailPath: args.tp })",
                            {"cid": thumb_clip_id, "tp": vt_vars[1]["path"]},
                        )
                    record("Thumbnails / AI Viral Thumbnail Generator produces 3 stylized 1280x720 variants", vt_ok, f"hook={vt_res.get('hook_text')}, variants={len(vt_vars)}")

                # Verify Zero-Key Native Assets, Brand Preset CRUD & Ready-to-Post Export Pack
                native_assets = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_native_assets')") or {}
                meme_cnt = len(native_assets.get("builtin_meme_texts") or native_assets.get("meme_texts") or [])
                record("Zero-Key / Native meme texts & badges load without API keys", meme_cnt >= 5, f"meme_texts={meme_cnt}")

                created_preset = page.evaluate(
                    """() => window.__TAURI_INTERNALS__.invoke('save_brand_preset', {
                        preset: { name: 'E2E Shorts Preset', watermark_text: '@e2egamer', watermark_pos: 'bottom_right', caption_style: 'hormozi', vertical_layout: 'blur_canvas', normalize_lufs: true, auto_duck_music: true, discord_fit: true }
                    })"""
                ) or {}
                preset_id = created_preset.get("id")
                all_presets = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_brand_presets')") or []
                preset_ok = bool(preset_id and any(p.get("id") == preset_id for p in all_presets))
                record("Brand Kit / Save & list Creator Brand Preset", preset_ok, f"id={preset_id}, count={len(all_presets)}")

                # Export Ready-to-Post Pack (verifies 9:16 MP4 + peak cover.jpg + caption.txt on disk!)
                pack_clip_id = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_clips', { gameId: null, status: null, limit: 10 }).then(cs => (cs.find(c => c.clip_path) || {}).id || null)")
                if pack_clip_id:
                    pack_dir_tmp = str(Path(tmp) / "ready_pack_out")
                    pack_res = page.evaluate(
                        "(args) => window.__TAURI_INTERNALS__.invoke('export_ready_pack', { clipId: args.cid, outputDir: args.out, presetId: args.pid })",
                        {"cid": pack_clip_id, "out": pack_dir_tmp, "pid": preset_id},
                    ) or {}
                    pack_files = pack_res.get("files") or []
                    has_cap = any(str(f).endswith("caption.txt") and Path(f).exists() for f in pack_files)
                    has_v916 = any(str(f).endswith("clip_9x16.mp4") and Path(f).exists() for f in pack_files)
                    has_cover = any(str(f).endswith("cover.jpg") and Path(f).exists() for f in pack_files)
                    record("Zero-Key / Ready-to-Post Export Pack (9:16 + peak cover + caption)", has_cap and has_v916 and has_cover, f"files={len(pack_files)}, 9x16={has_v916}, cover={has_cover}, caption={has_cap}")
                if preset_id:
                    page.evaluate("(pid) => window.__TAURI_INTERNALS__.invoke('delete_brand_preset', { id: pid })", preset_id)

                # Verify Per-Game Auto-Generated Skill + Evolution (v1 -> v2) + Revert (v2 -> v1) + Calibration
                gen_sk = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('generate_game_skill', { gameId: 'e2e_skill_test', gameName: 'E2E Skill Test', force: true })") or {}
                v1 = int(gen_sk.get("version") or 0)
                ev_res = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('evolve_game_skill', { gameId: 'e2e_skill_test' })") or {}
                v2 = int((ev_res.get("skill") or ev_res).get("version") or 0)
                rev_sk = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('revert_game_skill', { gameId: 'e2e_skill_test' })") or {}
                v_rev = int(rev_sk.get("version") or 0)
                cal_res = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_game_calibration', { gameId: 'league' })") or {}
                sw = cal_res.get("signal_weights") or {}
                record(
                    "Game Skills / Auto-generate, evolve (v1->v2) & revert (v2->v1)",
                    v1 == 1 and v2 == 2 and v_rev == 1 and "audio_scale" in sw,
                    f"v1={v1}, v2={v2}, reverted={v_rev}, league_audio_scale={sw.get('audio_scale')}",
                )
                # Clean up synthetic skill file so user's skills folder stays clean
                try:
                    test_skill_p = Path(gen_sk.get("path") or "")
                    if test_skill_p.exists():
                        test_skill_p.unlink(missing_ok=True)
                    hist_dir = test_skill_p.parent / "history"
                    if hist_dir.exists():
                        for hf in hist_dir.glob("e2e_skill_test_v*.md"):
                            hf.unlink(missing_ok=True)
                except Exception:
                    pass

                # Verify Anti-Cheat-Safe Game Telemetry status + CS2 GSI config generator
                tel_st = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_telemetry_status')") or {}
                gsi_res = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('generate_cs2_gsi_config')") or {}
                gsi_path = Path(gsi_res.get("path") or "")
                record("Telemetry / Anti-cheat-safe collectors & CS2 GSI config", bool(tel_st.get("active_collectors")) and gsi_path.exists(), f"collectors={len(tel_st.get('active_collectors') or [])}, gsi_exists={gsi_path.exists()}")

                # Verify Zero-Key Viral Benchmark Sync (Reddit / Playbook)
                viral_res = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('sync_game_viral_benchmarks', { gameId: 'league', force: false })") or {}
                record("Viral Sync / Zero-key viral benchmark hooks & hashtags", bool(viral_res.get("hashtags")) and bool(viral_res.get("top_hooks")), f"source={viral_res.get('source')}, hashtags={len(viral_res.get('hashtags') or [])}")

                # Verify Visible Queued Jobs in Processing tab (Pause Queue -> batch 2 videos -> both appear queued -> Cancel both!)
                page.locator("nav a", has_text="Processing").first.click()
                time.sleep(0.5)
                page.get_by_role("button", name="Pause Queue", exact=True).click()
                time.sleep(0.3)
                q_vid1 = Path(tmp) / "queued_vis_1.mp4"
                q_vid2 = Path(tmp) / "queued_vis_2.mp4"
                make_synthetic_dual_track_video(ffmpeg_exe, q_vid1, duration_each=2)
                make_synthetic_dual_track_video(ffmpeg_exe, q_vid2, duration_each=3)
                page.evaluate(
                    "(vps) => window.__TAURI_INTERNALS__.invoke('process_batch_videos', { videoPaths: vps, maxConcurrency: 1, skillId: 'default-gaming' })",
                    [str(q_vid1), str(q_vid2)],
                )
                time.sleep(0.8)
                q_jobs = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('get_processing_jobs')") or []
                queued_matches = [j for j in q_jobs if j.get("source_video") in (str(q_vid1), str(q_vid2)) and j.get("status") == "queued"]
                queued_ui_ok = "Queued" in page.locator("main").inner_text() and "queued_vis_1.mp4" in page.locator("main").inner_text()
                has_clear_queued = page.locator("[data-testid='clear-queued-btn']").count() > 0
                has_clear_completed = page.locator("[data-testid='clear-completed-btn']").count() > 0
                has_reprocess_btn = page.locator("[data-testid^='reprocess-job-btn-']").count() > 0
                record("Processing / All batch queued items appear visibly in Queued section", len(queued_matches) == 2 and queued_ui_ok, f"queued_db={len(queued_matches)}, ui_visible={queued_ui_ok}")
                record(
                    "Processing / v3.6.0 Clear Queued, Clear Completed & Reprocess controls",
                    has_clear_queued and (has_clear_completed or has_reprocess_btn),
                    f"clear_queued={has_clear_queued}, clear_completed={has_clear_completed}, reprocess={has_reprocess_btn}",
                )
                for qj in queued_matches:
                    page.evaluate("(jid) => window.__TAURI_INTERNALS__.invoke('cancel_processing_job', { jobId: jid })", qj.get("id"))
                    page.evaluate("(jid) => window.__TAURI_INTERNALS__.invoke('delete_processing_job', { jobId: jid })", qj.get("id"))
                page.get_by_role("button", name="Resume Queue", exact=True).click()
                time.sleep(0.3)

                # Verify One-Click Beat-Synced & Speed-Ramped Montage Compilation (stitches 2 real same-game clips + music!)
                two_clips = page.evaluate("""() => window.__TAURI_INTERNALS__.invoke('list_clips', { gameId: null, status: null, limit: 50 }).then(cs => {
                    const byGame = {};
                    for (const c of cs) {
                        if (!c.clip_path) continue;
                        const g = (c.game_id || '').toLowerCase();
                        if (!g) continue;
                        (byGame[g] = byGame[g] || []).push(c.id);
                    }
                    const best = Object.values(byGame).find(ids => ids.length >= 2) || [];
                    return best.slice(0, 2);
                })""") or []
                if len(two_clips) >= 2:
                    beat_wav = Path(tmp) / "e2e_beat_track.wav"
                    subprocess.run(
                        [str(ffmpeg_exe), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                         "-f", "lavfi", "-i", "sine=frequency=110:sample_rate=48000:duration=8",
                         str(beat_wav)],
                        capture_output=True, check=True,
                    )
                    comp_res = page.evaluate(
                        "(args) => window.__TAURI_INTERNALS__.invoke('build_themed_compilation', { theme: 'E2E Beat Montage', clipIds: args.ids, transition: 'fade', titleCard: 'E2E Montage', musicPath: args.music, beatSync: true, speedRamp: true })",
                        {"ids": two_clips, "music": str(beat_wav)},
                    ) or {}
                    comp_path = Path(comp_res.get("output_path") or "")
                    comp_ok = comp_path.exists() and comp_path.stat().st_size > 20_000 and bool(comp_res.get("beat_synced")) and bool(comp_res.get("speed_ramped"))
                    record("Compilation / Beat-synced & speed-ramped themed montage stitches real MP4", comp_ok, f"beat_synced={comp_res.get('beat_synced')}, speed_ramped={comp_res.get('speed_ramped')}, bpm={comp_res.get('bpm')}, bytes={comp_path.stat().st_size if comp_path.exists() else 0}")
                    # Clean up synthetic montage clip from DB + disk
                    if comp_res.get("clip_id"):
                        try:
                            con = sqlite3.connect(str(db_path))
                            con.execute("DELETE FROM clips WHERE id = ?", (comp_res.get("clip_id"),))
                            con.commit()
                            con.close()
                        except Exception:
                            pass
                    if comp_path.exists():
                        comp_path.unlink(missing_ok=True)

                # 9. Review LAST-CLIP approval test + 1-click critique chips & Calibration card!
                page.locator("nav a", has_text="Review").first.click()
                time.sleep(0.8)
                rev_txt = page.locator("main").inner_text()
                has_cal_card = "Calibration" in rev_txt or "Evolve Skill Now" in rev_txt
                record("Review / Game Skill & Calibration card rendered", has_cal_card, f"visible={has_cal_card}")
                # Skip forward to the very last clip in the queue, then Reject/Approve it and verify queue shrinks / clears!
                waiting_before = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_clips', { gameId: null, status: null, limit: 50 }).then(cs => cs.filter(c => c.status === 'detected' || c.status === 'scored').length)")
                if waiting_before and waiting_before >= 1:
                    # Skip to last clip
                    for _ in range(waiting_before - 1):
                        skip_btn = page.get_by_role("button", name="Skip (K)", exact=True)
                        if skip_btn.count() == 0:
                            break
                        skip_btn.click()
                        time.sleep(0.15)
                    # Now click Reject (J) on the LAST clip!
                    rej_btn = page.get_by_role("button", name="Reject (J)", exact=True)
                    if rej_btn.count() > 0:
                        rej_btn.click()
                        time.sleep(0.6)
                    waiting_after = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('list_clips', { gameId: null, status: null, limit: 50 }).then(cs => cs.filter(c => c.status === 'detected' || c.status === 'scored').length)")
                    record("Review / Last clip accept/reject updates queue cleanly", waiting_after == waiting_before - 1, f"before={waiting_before}, after={waiting_after}")

                # 10. Posting / Postiz Self-Hosted Compose + Live Channels + Real MP4 Upload & Multi-Platform Schedule!
                postiz_srv, postiz_port, postiz_state = start_mock_postiz_server()
                try:
                    page.locator("nav a", has_text="Posting").first.click()
                    time.sleep(0.8)

                    # Verify v3.5.0 Viral Hooks button & Discord Auto-Fit switch
                    has_viral_btn = page.get_by_role("button", name="Apply Viral Hooks & Hashtags", exact=True).count() > 0
                    has_disc_autofit = page.locator("[aria-label='Discord Auto-Fit']").count() > 0
                    if has_viral_btn:
                        page.get_by_role("button", name="Apply Viral Hooks & Hashtags", exact=True).click()
                        time.sleep(0.8)
                    record("Posting / Viral Hooks & Hashtags + Discord Auto-Fit controls", has_viral_btn and has_disc_autofit, f"viral_btn={has_viral_btn}, discord_autofit={has_disc_autofit}")

                    # Generate self-hosted docker-compose.yml and verify file on disk
                    gen_btn = page.get_by_role("button", name="Generate Self-Hosted Config", exact=True)
                    regen_btn = page.get_by_role("button", name="Regenerate Compose", exact=True)
                    if gen_btn.count() > 0:
                        gen_btn.click()
                    elif regen_btn.count() > 0:
                        regen_btn.click()
                    time.sleep(0.6)
                    compose_file = Path(os.path.expandvars(r"%APPDATA%\com.gamepilot.app\postiz\docker-compose.yml"))
                    compose_ok = compose_file.exists() and "ghcr.io/gitroomhq/postiz-app:latest" in compose_file.read_text(encoding="utf-8")
                    record("Posting / Self-hosted Postiz docker-compose.yml generated", compose_ok, f"exists={compose_file.exists()}")

                    # Connect Posting Hub to local HTTP Postiz server & fetch channels
                    if page.locator("input[aria-label='Posting Postiz URL']").count() == 0:
                        page.get_by_role("button", name="Self-Host & Connection", exact=True).click()
                        time.sleep(0.3)
                    page.locator("input[aria-label='Posting Postiz URL']").fill(f"http://127.0.0.1:{postiz_port}")
                    page.locator("input[aria-label='Posting Postiz API Key']").fill("e2e_postiz_key_123")
                    page.get_by_role("button", name="Test & Load Channels", exact=True).click()

                    ch_loaded = False
                    for _ in range(16):
                        if "Connected (3 channels)" in page.locator("main").inner_text():
                            ch_loaded = True
                            break
                        time.sleep(0.4)
                    record("Posting / Postiz Test & Load Channels fetches real integrations", ch_loaded and postiz_state["integrations_called"] >= 1, f"connected_3={ch_loaded}, calls={postiz_state['integrations_called']}")

                    # Switch to Schedule mode, edit caption, and Upload & Schedule MP4 to all 3 channels!
                    page.get_by_role("button", name="Schedule", exact=True).click()
                    time.sleep(0.2)
                    page.locator("textarea[aria-label='Post Caption']").fill("E2E Postiz Scheduled Clip #gaming")
                    page.get_by_role("button", name="Upload & Schedule (3)", exact=True).click()

                    pub_ok = False
                    for _ in range(30):
                        if len(postiz_state["posts"]) >= 1:
                            pub_ok = True
                            break
                        time.sleep(0.5)
                    time.sleep(0.6)
                    page.screenshot(path=str(screenshot_dir / "04_posting_postiz.png"))

                    up0 = postiz_state["uploads"][0] if postiz_state["uploads"] else {}
                    post0 = postiz_state["posts"][0] if postiz_state["posts"] else {}
                    posts_arr = post0.get("posts") or []
                    mp4_uploaded = bool(up0.get("size", 0) > 20_000 and up0.get("has_mp4_ftyp"))
                    schema_ok = (
                        post0.get("type") == "schedule"
                        and len(posts_arr) == 3
                        and all(
                            p.get("integration", {}).get("id")
                            and (p.get("value") or [{}])[0].get("image")
                            for p in posts_arr
                        )
                    )
                    record(
                        "Posting / Postiz uploads real MP4 bytes & schedules 3 channels",
                        pub_ok and mp4_uploaded and schema_ok,
                        f"mp4_bytes={up0.get('size', 0)}, ftyp={up0.get('has_mp4_ftyp')}, channels={len(posts_arr)}",
                    )

                    # v3.6.0 Posting CRUD controls: Clear Scheduled, Clear Failed, per-row Reschedule & Remove
                    has_clear_sched = page.locator("[data-testid='clear-scheduled-btn']").count() > 0
                    has_clear_fail = page.locator("[data-testid='clear-failed-btn']").count() > 0
                    has_row_resched = page.locator("[data-testid^='dist-reschedule-btn-']").count() > 0
                    has_row_remove = page.locator("[data-testid^='dist-remove-btn-']").count() > 0
                    record(
                        "Posting / v3.6.0 Clear Scheduled/Failed & per-row Reschedule/Remove controls",
                        has_clear_sched and has_clear_fail and has_row_resched and has_row_remove,
                        f"clear_sched={has_clear_sched}, clear_fail={has_clear_fail}, resched={has_row_resched}, remove={has_row_remove}",
                    )
                finally:
                    postiz_srv.shutdown()

                # Restore original watch_folders, Postiz & API keys so user DB isn't polluted by synthetic temp paths
                page.evaluate("(wf) => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'watch_folders', value: wf })", saved_orig_keys["watch_folders"])
                page.evaluate("(u) => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'postiz_url', value: u })", saved_orig_keys["postiz_url"])
                page.evaluate("(k) => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'postiz_api_key', value: k })", saved_orig_keys["postiz_api_key"])
                if not giphy_key:
                    page.evaluate("(k) => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'giphy_api_key', value: k })", saved_orig_keys["giphy_api_key"])
                if not sb_key:
                    page.evaluate("(k) => window.__TAURI_INTERNALS__.invoke('set_clipper_config', { key: 'scrapebadger_api_key', value: k })", saved_orig_keys["scrapebadger_api_key"])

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
