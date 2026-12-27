#!/usr/bin/env python3
"""GamePilot verification driver CLI (gp_verify.py).

Drives either:
  - desktop: built Windows Tauri binary (`src-tauri/target/debug/gamepilot-app.exe`) over WebView2 CDP
  - web:     isolated Vite preview (`dist/`) + isolated FastAPI sidecar (`sidecar/api.py`)

Tracks exact child PIDs in `.verify-state/<run_id>/session.json` so `cleanup`
never kills by process name and never removes `.verify-evidence/<run_id>/`.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]
STATE_ROOT = REPO_ROOT / ".verify-state"
EVIDENCE_ROOT = REPO_ROOT / ".verify-evidence"
DEFAULT_DESKTOP_EXE = REPO_ROOT / "src-tauri" / "target" / "debug" / "gamepilot-app.exe"
SIDECAR_PYTHON = REPO_ROOT / "sidecar" / ".venv" / "Scripts" / "python.exe"
BUNDLED_FFMPEG = REPO_ROOT / "src-tauri" / "binaries" / "ffmpeg-x86_64-pc-windows-msvc.exe"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
        return f'"{pid}"' in proc.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_pid_tree(pid: int | None) -> None:
    if not pid or not _pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, token: str | None = None, timeout: float = 10.0) -> tuple[int, Any]:
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = token
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")
    except Exception as e:
        return 0, str(e)


def _session_path(run_id: str) -> Path:
    return STATE_ROOT / run_id / "session.json"


def _load_session(run_id: str) -> dict[str, Any]:
    p = _session_path(run_id)
    if not p.is_file():
        raise SystemExit(f"Session not found for run_id={run_id!r} ({p}). Run `launch` first.")
    return json.loads(p.read_text(encoding="utf-8"))


def _resolve_run_id(run_id: str | None) -> str:
    if run_id:
        return run_id
    latest = STATE_ROOT / "latest_run_id"
    if latest.is_file():
        return latest.read_text(encoding="utf-8").strip()
    raise SystemExit("No --run-id given and no active session in .verify-state/latest_run_id.")


def _start_isolated_sidecar(run_dir: Path) -> tuple[int, int, str]:
    token = secrets.token_hex(16)
    py = str(SIDECAR_PYTHON if SIDECAR_PYTHON.is_file() else Path(sys.executable))
    env = os.environ.copy()
    if BUNDLED_FFMPEG.is_file():
        bin_dir = run_dir / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        ff = bin_dir / "ffmpeg.exe"
        if not ff.exists():
            shutil.copy2(str(BUNDLED_FFMPEG), str(ff))
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")

    log_path = run_dir / "sidecar.log"
    log_f = open(log_path, "wb")
    proc = subprocess.Popen(
        [py, str(REPO_ROOT / "sidecar" / "api.py"), "--port", "0", "--token", token],
        cwd=str(REPO_ROOT / "sidecar"),
        stdout=subprocess.PIPE,
        stderr=log_f,
        env=env,
    )
    deadline = time.time() + 20.0
    port = 0
    while time.time() < deadline:
        line = proc.stdout.readline().decode("utf-8", errors="replace").strip() if proc.stdout else ""
        if line.startswith("{") and '"port"' in line:
            try:
                hs = json.loads(line)
                port = int(hs["port"])
                break
            except Exception:
                pass
        if proc.poll() is not None:
            raise RuntimeError(f"Sidecar exited early (rc={proc.returncode}); see {log_path}")
        time.sleep(0.1)
    if not port:
        _kill_pid_tree(proc.pid)
        raise RuntimeError(f"Sidecar handshake timed out; see {log_path}")
    # Wait for /health == ready
    for _ in range(40):
        code, payload = _http_json(f"http://127.0.0.1:{port}/health", timeout=2.0)
        if code == 200 and isinstance(payload, dict) and payload.get("status") == "ready":
            return proc.pid, port, token
        time.sleep(0.25)
    _kill_pid_tree(proc.pid)
    raise RuntimeError(f"Sidecar /health did not become ready on port {port}")


def _with_page(session: dict[str, Any], fn):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        if session["mode"] == "desktop":
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{session['cdp_port']}")
            page = None
            deadline = time.time() + 10.0
            while time.time() < deadline:
                all_pages = [pg for ctx in browser.contexts for pg in ctx.pages]
                cand = next(
                    (pg for pg in all_pages if ("tauri.localhost" in pg.url or "localhost" in pg.url) and "overlay" not in pg.url),
                    None,
                )
                if cand is not None:
                    page = cand
                    break
                time.sleep(0.3)
            if page is None:
                all_pages = [pg for ctx in browser.contexts for pg in ctx.pages]
                page = all_pages[0]
            try:
                return fn(page)
            finally:
                browser.close()
        else:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            url = session["url"]
            cur_route = session.get("current_route") or "/"
            target = url.rstrip("/") + (cur_route if cur_route.startswith("/") else "/" + cur_route)
            page.goto(target, wait_until="networkidle", timeout=20000)
            page.wait_for_timeout(400)
            try:
                return fn(page)
            finally:
                browser.close()


def _locate(page, *, testid: str | None = None, role: str | None = None, name: str | None = None, text: str | None = None):
    if testid:
        return page.get_by_test_id(testid).first
    if role and name:
        return page.get_by_role(role, name=name).first
    if role:
        return page.get_by_role(role).first
    if text:
        return page.get_by_text(text).first
    raise SystemExit("Provide --testid, --role [--name], or --text.")


def cmd_launch(args: argparse.Namespace) -> None:
    run_id = args.run_id or f"run-{int(time.time())}"
    run_dir = STATE_ROOT / run_id
    ev_dir = EVIDENCE_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    ev_dir.mkdir(parents=True, exist_ok=True)

    sidecar_pid, sidecar_port, sidecar_token = _start_isolated_sidecar(run_dir)
    session: dict[str, Any] = {
        "run_id": run_id,
        "mode": args.mode,
        "started_at": time.time(),
        "evidence_dir": str(ev_dir),
        "sidecar_pid": sidecar_pid,
        "sidecar_port": sidecar_port,
        "sidecar_token": sidecar_token,
        "current_route": "/",
    }

    if args.mode == "desktop":
        exe = Path(args.exe) if args.exe else DEFAULT_DESKTOP_EXE
        if not exe.is_file():
            _kill_pid_tree(sidecar_pid)
            raise SystemExit(
                f"Desktop binary not found at {exe}. Build it first with:\n"
                "  cargo build --manifest-path src-tauri/Cargo.toml --features custom-protocol"
            )
        cdp_port = _free_port()
        wv_dir = run_dir / "webview2"
        wv_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={cdp_port}"
        env["WEBVIEW2_USER_DATA_FOLDER"] = str(wv_dir)
        log_f = open(run_dir / "desktop.log", "wb")
        proc = subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, stdout=log_f, stderr=log_f)
        session["app_pid"] = proc.pid
        session["cdp_port"] = cdp_port
        session["exe"] = str(exe)

        ready = False
        for _ in range(60):
            code, targets = _http_json(f"http://127.0.0.1:{cdp_port}/json/list", timeout=1.5)
            if code == 200 and isinstance(targets, list):
                main_t = [
                    t for t in targets
                    if t.get("type") == "page"
                    and ("tauri.localhost" in t.get("url", "") or "localhost" in t.get("url", ""))
                    and "overlay" not in t.get("url", "")
                    and t.get("title")
                ]
                if main_t:
                    ready = True
                    break
            time.sleep(0.4)
        if not ready:
            _kill_pid_tree(proc.pid)
            _kill_pid_tree(sidecar_pid)
            raise SystemExit(f"Desktop WebView2 app did not finish loading on CDP port {cdp_port}")
        time.sleep(0.8)  # allow initial React mount to settle
    else:
        dist_dir = REPO_ROOT / "dist"
        if not (dist_dir / "index.html").is_file():
            _kill_pid_tree(sidecar_pid)
            raise SystemExit("dist/index.html missing. Run `pnpm build` first.")
        web_port = _free_port()
        py = str(SIDECAR_PYTHON if SIDECAR_PYTHON.is_file() else Path(sys.executable))
        log_f = open(run_dir / "web.log", "wb")
        proc = subprocess.Popen(
            [py, "-m", "http.server", str(web_port), "--bind", "127.0.0.1", "--directory", str(dist_dir)],
            stdout=log_f,
            stderr=log_f,
        )
        session["app_pid"] = proc.pid
        session["web_port"] = web_port
        session["url"] = f"http://127.0.0.1:{web_port}"
        ready = False
        for _ in range(30):
            code, _ = _http_json(session["url"], timeout=1.5)
            if code == 200:
                ready = True
                break
            time.sleep(0.2)
        if not ready:
            _kill_pid_tree(proc.pid)
            _kill_pid_tree(sidecar_pid)
            raise SystemExit(f"Static dist server failed on port {web_port}")

    _session_path(run_id).write_text(json.dumps(session, indent=2), encoding="utf-8")
    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    (STATE_ROOT / "latest_run_id").write_text(run_id, encoding="utf-8")
    print(json.dumps({"status": "launched", "run_id": run_id, "mode": args.mode, "evidence_dir": str(ev_dir), "sidecar_port": sidecar_port}, indent=2))


def cmd_doctor(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)
    app_alive = _pid_alive(s.get("app_pid"))
    sc_alive = _pid_alive(s.get("sidecar_pid"))
    sc_code, sc_health = _http_json(f"http://127.0.0.1:{s['sidecar_port']}/health", timeout=3.0)

    ui_ok = False
    ui_title = ""
    ui_url = ""
    if app_alive:
        try:
            def _probe(page):
                return page.title(), page.url, page.locator("body").inner_text()[:180]
            ui_title, ui_url, _ = _with_page(s, _probe)
            ui_ok = bool(ui_title)
        except Exception as e:
            ui_title = f"ERROR: {e}"

    ok = app_alive and sc_alive and sc_code == 200 and ui_ok
    report = {
        "healthy": ok,
        "run_id": run_id,
        "mode": s["mode"],
        "app_pid": s.get("app_pid"),
        "app_alive": app_alive,
        "sidecar_pid": s.get("sidecar_pid"),
        "sidecar_alive": sc_alive,
        "sidecar_health": sc_health if sc_code == 200 else f"HTTP {sc_code}",
        "ui_ok": ui_ok,
        "ui_title": ui_title,
        "ui_url": ui_url,
        "evidence_dir": s["evidence_dir"],
    }
    print(json.dumps(report, indent=2))
    if not ok:
        raise SystemExit(1)


def cmd_nav(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)
    route = args.route if args.route.startswith("/") else f"/{args.route}"

    def _go(page):
        # Dismiss any first-run onboarding/whats-new modal if present in a fresh WebView2 profile
        try:
            modal = page.locator("div.fixed.inset-0.z-50").first
            if modal.is_visible(timeout=400):
                for lbl in ("Skip", "Dismiss", "Close", "Maybe Later", "Got it", "Continue", "Get Started"):
                    btn = modal.get_by_role("button", name=lbl).first
                    if btn.is_visible(timeout=200):
                        btn.click(timeout=2000)
                        page.wait_for_timeout(300)
                        break
        except Exception:
            pass

        if args.nav_label:
            page.get_by_role("link", name=args.nav_label).first.click(timeout=8000)
        else:
            page.evaluate("(r) => { window.location.hash = '#' + r; }", route)
        page.wait_for_timeout(500)
        return page.url

    final_url = _with_page(s, _go)
    s["current_route"] = route
    _session_path(run_id).write_text(json.dumps(s, indent=2), encoding="utf-8")
    print(json.dumps({"navigated": route, "url": final_url}))


def cmd_click(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)

    def _do(page):
        loc = _locate(page, testid=args.testid, role=args.role, name=args.name, text=args.text)
        loc.scroll_into_view_if_needed(timeout=8000)
        loc.click(timeout=8000)
        page.wait_for_timeout(args.wait_ms)
        return loc.inner_text()[:120]

    txt = _with_page(s, _do)
    print(json.dumps({"clicked": txt}))


def cmd_fill(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)

    def _do(page):
        loc = _locate(page, testid=args.testid, role=args.role, name=args.name, text=args.text)
        loc.fill(args.value, timeout=8000)
        page.wait_for_timeout(200)
        return loc.input_value()

    val = _with_page(s, _do)
    print(json.dumps({"filled": val}))


def cmd_snapshot(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)
    out = Path(s["evidence_dir"]) / args.out
    out.parent.mkdir(parents=True, exist_ok=True)

    def _snap(page):
        testids = page.evaluate(
            "() => Array.from(document.querySelectorAll('[data-testid]')).map(el => el.getAttribute('data-testid'))"
        )
        body = page.locator("body").inner_text()
        return {"url": page.url, "title": page.title(), "testids": sorted(set(testids)), "visible_text": body}

    data = _with_page(s, _snap)
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps({"snapshot": str(out), "n_testids": len(data["testids"])}))


def cmd_screenshot(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)
    out = Path(s["evidence_dir"]) / args.out
    out.parent.mkdir(parents=True, exist_ok=True)

    def _shot(page):
        page.screenshot(path=str(out), full_page=args.full_page)

    _with_page(s, _shot)
    print(json.dumps({"screenshot": str(out), "bytes": out.stat().st_size}))


def cmd_sidecar_post(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)
    body = json.loads(args.json) if args.json else {}
    for item in (args.kv or []):
        if "=" in item:
            k, v = item.split("=", 1)
            try:
                body[k] = json.loads(v)
            except Exception:
                body[k] = v
    ep = args.endpoint if args.endpoint.startswith("/") else f"/{args.endpoint}"
    code, resp = _http_json(
        f"http://127.0.0.1:{s['sidecar_port']}{ep}",
        method="POST",
        body=body,
        token=s["sidecar_token"],
        timeout=30.0,
    )
    print(json.dumps({"http_status": code, "response": resp}, indent=2))
    if code >= 400 or code == 0:
        raise SystemExit(1)


def cmd_cleanup(args: argparse.Namespace) -> None:
    run_id = _resolve_run_id(args.run_id)
    s = _load_session(run_id)
    _kill_pid_tree(s.get("app_pid"))
    _kill_pid_tree(s.get("sidecar_pid"))
    shutil.rmtree(STATE_ROOT / run_id, ignore_errors=True)
    latest = STATE_ROOT / "latest_run_id"
    if latest.is_file() and latest.read_text(encoding="utf-8").strip() == run_id:
        latest.unlink(missing_ok=True)
    print(json.dumps({"cleaned_run_id": run_id, "evidence_preserved": s["evidence_dir"]}))


def main() -> None:
    parser = argparse.ArgumentParser(description="GamePilot verification driver")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_l = sub.add_parser("launch")
    p_l.add_argument("--mode", choices=["desktop", "web"], default="desktop")
    p_l.add_argument("--run-id", default=None)
    p_l.add_argument("--exe", default=None)
    p_l.set_defaults(func=cmd_launch)

    p_d = sub.add_parser("doctor")
    p_d.add_argument("--run-id", default=None)
    p_d.set_defaults(func=cmd_doctor)

    p_n = sub.add_parser("nav")
    p_n.add_argument("route")
    p_n.add_argument("--nav-label", default=None)
    p_n.add_argument("--run-id", default=None)
    p_n.set_defaults(func=cmd_nav)

    p_c = sub.add_parser("click")
    p_c.add_argument("--testid", default=None)
    p_c.add_argument("--role", default=None)
    p_c.add_argument("--name", default=None)
    p_c.add_argument("--text", default=None)
    p_c.add_argument("--wait-ms", type=int, default=400)
    p_c.add_argument("--run-id", default=None)
    p_c.set_defaults(func=cmd_click)

    p_f = sub.add_parser("fill")
    p_f.add_argument("--testid", default=None)
    p_f.add_argument("--role", default=None)
    p_f.add_argument("--name", default=None)
    p_f.add_argument("--text", default=None)
    p_f.add_argument("--value", required=True)
    p_f.add_argument("--run-id", default=None)
    p_f.set_defaults(func=cmd_fill)

    p_s = sub.add_parser("snapshot")
    p_s.add_argument("--out", required=True)
    p_s.add_argument("--run-id", default=None)
    p_s.set_defaults(func=cmd_snapshot)

    p_sh = sub.add_parser("screenshot")
    p_sh.add_argument("--out", required=True)
    p_sh.add_argument("--full-page", action="store_true")
    p_sh.add_argument("--run-id", default=None)
    p_sh.set_defaults(func=cmd_screenshot)

    p_sp = sub.add_parser("sidecar-post")
    p_sp.add_argument("endpoint")
    p_sp.add_argument("--json", default=None)
    p_sp.add_argument("--kv", action="append", default=[])
    p_sp.add_argument("--run-id", default=None)
    p_sp.set_defaults(func=cmd_sidecar_post)

    p_cl = sub.add_parser("cleanup")
    p_cl.add_argument("--run-id", default=None)
    p_cl.set_defaults(func=cmd_cleanup)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
