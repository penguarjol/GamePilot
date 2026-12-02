"""Zero-Key VOD Benchmark, Temporal IoU Evaluator, & Signal-Diff Forensics (GamePilot v3.6.0).

Provides:
- Zero-key Twitch public GQL clip fetcher (user(login).clips & game(name).clips)
- Zero-key YouTube macroMarkersListEntity (MARKER_TYPE_HEATMAP) + chapterRenderer parser
- Leak-free tIoU metrics, GT deduplication, greedy matching, and local SQLite VOD evaluator
- Deterministic signal-diff forensics & human-gated bounded skill patch proposals
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

from detection.game_skills import _BOUNDS, _DEFAULT_PARAMS, _WEIGHT_KEYS

TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
TWITCH_PUBLIC_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"

_TWITCH_USER_CLIPS_QUERY = """
query UserClips($login: String!, $first: Int!, $period: ClipsPeriod!) {
  user(login: $login) {
    id
    login
    clips(first: $first, criteria: { period: $period }) {
      edges {
        node {
          id
          slug
          title
          url
          viewCount
          durationSeconds
          videoOffsetSeconds
          createdAt
          video {
            id
          }
        }
      }
    }
  }
}
"""

_TWITCH_GAME_CLIPS_QUERY = """
query GameClips($name: String!, $first: Int!, $period: ClipsPeriod!) {
  game(name: $name) {
    id
    name
    clips(first: $first, criteria: { period: $period }) {
      edges {
        node {
          id
          slug
          title
          url
          viewCount
          durationSeconds
          videoOffsetSeconds
          createdAt
          broadcaster {
            login
          }
          video {
            id
          }
        }
      }
    }
  }
}
"""

_YT_BOT_GATE_SIGNALS = (
    "g-recaptcha",
    "consent.youtube.com",
    "our systems have detected unusual traffic",
    "sign in to confirm you're not a bot",
    "sign in to confirm you\u2019re not a bot",
    "verify you are human",
)

_YT_VIDEO_ID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})")


def _default_db_path() -> str:
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        return str(Path(appdata) / "com.gamepilot.app" / "gamepilot.db")
    return str(Path.home() / ".gamepilot" / "gamepilot.db")


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


# ==============================================================================
# 1. Zero-Key Twitch Public GQL Fetcher
# ==============================================================================
def fetch_twitch_clips(
    channel_login: Optional[str] = None,
    game_name: Optional[str] = None,
    first: int = 20,
    period: str = "LAST_WEEK",
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Fetch public Twitch clip metadata via Twitch GQL (zero API key required).

    Supports either `channel_login` (`user(login).clips`) or `game_name` (`game(name).clips`).
    Gracefully handles timeouts, offline networks, and non-200 responses.
    """
    login = (channel_login or "").strip()
    game = (game_name or "").strip()
    if not login and not game:
        return {
            "ok": False,
            "source": "twitch_gql",
            "clips": [],
            "error": "Either channel_login or game_name must be provided.",
        }

    limit = max(1, min(100, int(first)))
    valid_periods = {"LAST_DAY", "LAST_WEEK", "LAST_MONTH", "ALL_TIME"}
    eff_period = period.upper() if str(period).upper() in valid_periods else "LAST_WEEK"

    if login:
        query = _TWITCH_USER_CLIPS_QUERY
        variables = {"login": login, "first": limit, "period": eff_period}
        mode = "user"
    else:
        query = _TWITCH_GAME_CLIPS_QUERY
        variables = {"name": game, "first": limit, "period": eff_period}
        mode = "game"

    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        TWITCH_GQL_URL,
        data=payload,
        headers={
            "Client-ID": TWITCH_PUBLIC_CLIENT_ID,
            "Content-Type": "application/json",
            "User-Agent": "GamePilot/3.6.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw_body)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return {
            "ok": False,
            "source": f"twitch_gql:{mode}",
            "clips": [],
            "error": f"Twitch GQL request failed: {exc}",
        }

    data = parsed.get("data") if isinstance(parsed, dict) else None
    container = (data or {}).get(mode) if isinstance(data, dict) else None
    edges = ((container or {}).get("clips") or {}).get("edges") or []

    clips: list[dict[str, Any]] = []
    for edge in edges:
        node = (edge or {}).get("node") if isinstance(edge, dict) else None
        if not isinstance(node, dict):
            continue
        vid = node.get("video") if isinstance(node.get("video"), dict) else {}
        broadcaster = node.get("broadcaster") if isinstance(node.get("broadcaster"), dict) else {}
        clips.append({
            "id": str(node.get("id") or ""),
            "slug": str(node.get("slug") or ""),
            "title": str(node.get("title") or ""),
            "url": str(node.get("url") or ""),
            "viewCount": int(node.get("viewCount") or 0),
            "durationSeconds": int(node.get("durationSeconds") or 0),
            "videoOffsetSeconds": (
                int(node["videoOffsetSeconds"])
                if node.get("videoOffsetSeconds") is not None
                else None
            ),
            "video_id": str(vid.get("id") or "") if vid else "",
            "broadcaster": str(broadcaster.get("login") or login),
            "created_at": str(node.get("createdAt") or ""),
        })

    return {
        "ok": True,
        "source": f"twitch_gql:{mode}",
        "query_target": login or game,
        "period": eff_period,
        "clips": clips,
        "error": None,
    }


# ==============================================================================
# 2. Zero-Key YouTube Heatmap + Chapter Marker Parser
# ==============================================================================
def _iter_json_objects_after_key(text: str, key: str) -> list[dict[str, Any]]:
    """Extract top-level JSON objects immediately following `\"<key>\":` using JSONDecoder."""
    decoder = json.JSONDecoder()
    needle = f'"{key}"'
    results: list[dict[str, Any]] = []
    idx = 0
    n = len(text)
    while idx < n:
        pos = text.find(needle, idx)
        if pos < 0:
            break
        colon = text.find(":", pos + len(needle))
        if colon < 0:
            break
        j = colon + 1
        while j < n and text[j] in " \t\r\n":
            j += 1
        if j < n and text[j] == "{":
            try:
                obj, end = decoder.raw_decode(text, j)
                if isinstance(obj, dict):
                    results.append(obj)
                idx = end
                continue
            except json.JSONDecodeError:
                pass
        idx = pos + len(needle)
    return results


def extract_gt_peaks_from_heatmap(
    heatmap: list[dict[str, Any]],
    max_peaks: int = 8,
    min_intensity: float = 0.45,
) -> list[dict[str, Any]]:
    """Convert YouTube heatmap buckets into deduplicated ground-truth highlight windows."""
    if not heatmap or len(heatmap) < 3:
        return []
    vals = [float(b.get("value", 0.0)) for b in heatmap]
    n = len(heatmap)
    peaks_raw: list[dict[str, Any]] = []

    for i in range(n):
        v = vals[i]
        left_ok = (i == 0) or (v >= vals[i - 1])
        right_ok = (i == n - 1) or (v >= vals[i + 1])
        if v >= min_intensity and left_ok and right_ok:
            lo = i
            while lo > 0 and vals[lo - 1] >= 0.35 and (i - lo) < 3:
                lo -= 1
            hi = i
            while hi < n - 1 and vals[hi + 1] >= 0.35 and (hi - i) < 3:
                hi += 1
            start_s = float(heatmap[lo].get("start_time", 0.0))
            end_s = float(heatmap[hi].get("end_time", start_s + 1.0))
            if end_s - start_s < 10.0:
                mid = 0.5 * (start_s + end_s)
                start_s = max(0.0, mid - 7.5)
                end_s = mid + 7.5
            peak_ms = int(
                round(
                    0.5 * (float(heatmap[i].get("start_time", start_s)) + float(heatmap[i].get("end_time", end_s))) * 1000.0
                )
            )
            peaks_raw.append({
                "start_ms": int(round(start_s * 1000.0)),
                "end_ms": int(round(end_s * 1000.0)),
                "peak_ms": peak_ms,
                "intensity": round(v, 3),
            })

    peaks_raw.sort(key=lambda x: float(x["intensity"]), reverse=True)
    selected: list[dict[str, Any]] = []
    for p in peaks_raw:
        if any(compute_tiou(p["start_ms"], p["end_ms"], s["start_ms"], s["end_ms"]) > 0.25 for s in selected):
            continue
        selected.append(p)
        if len(selected) >= max_peaks:
            break
    return selected


def parse_youtube_markers_from_html(html: str) -> dict[str, Any]:
    """Parse YouTube `macroMarkersListEntity` (MARKER_TYPE_HEATMAP) and `chapterRenderer` from HTML.

    Never attempts to bypass bot/consent gates; returns `blocked=True` with a clear message if gated.
    """
    if not html or not isinstance(html, str):
        return {
            "ok": False,
            "blocked": False,
            "error": "Empty HTML provided.",
            "heatmap": [],
            "chapters": [],
            "gt_peaks": [],
        }

    lower = html.lower()
    if any(sig in lower for sig in _YT_BOT_GATE_SIGNALS):
        return {
            "ok": False,
            "blocked": True,
            "error": "YouTube page is gated by a bot or consent check; markers cannot be extracted.",
            "heatmap": [],
            "chapters": [],
            "gt_peaks": [],
        }

    heatmap: list[dict[str, Any]] = []
    marker_entities = _iter_json_objects_after_key(html, "macroMarkersListEntity")
    for entity in marker_entities:
        mlist = entity.get("markersList") if isinstance(entity.get("markersList"), dict) else entity
        mtype = str(mlist.get("markerType") or "")
        if mtype and mtype != "MARKER_TYPE_HEATMAP":
            continue
        markers = mlist.get("markers") or []
        for m in markers:
            if not isinstance(m, dict):
                continue
            if "startMillis" not in m and "intensityScoreNormalized" not in m:
                continue
            try:
                start_ms = float(m.get("startMillis", 0))
                dur_ms = float(m.get("durationMillis", 0))
                intensity = float(m.get("intensityScoreNormalized", 0.0))
            except (TypeError, ValueError):
                continue
            heatmap.append({
                "start_ms": int(round(start_ms)),
                "end_ms": int(round(start_ms + max(0.0, dur_ms))),
                "start_time": round(start_ms / 1000.0, 3),
                "end_time": round((start_ms + max(0.0, dur_ms)) / 1000.0, 3),
                "value": round(intensity, 4),
            })
        if heatmap:
            break

    chapters: list[dict[str, Any]] = []
    seen_chapters: set[tuple[int, str]] = set()
    for ch in _iter_json_objects_after_key(html, "chapterRenderer"):
        start_raw = ch.get("timeRangeStartMillis")
        if start_raw is None:
            continue
        try:
            start_ms = int(round(float(start_raw)))
        except (TypeError, ValueError):
            continue
        title_obj = ch.get("title")
        title = ""
        if isinstance(title_obj, dict):
            if "simpleText" in title_obj:
                title = str(title_obj["simpleText"])
            elif isinstance(title_obj.get("runs"), list):
                title = "".join(str(r.get("text", "")) for r in title_obj["runs"] if isinstance(r, dict))
        elif isinstance(title_obj, str):
            title = title_obj
        title = title.strip()
        key = (start_ms, title)
        if key not in seen_chapters:
            seen_chapters.add(key)
            chapters.append({
                "start_ms": start_ms,
                "start_s": round(start_ms / 1000.0, 2),
                "title": title,
            })

    chapters.sort(key=lambda c: c["start_ms"])
    gt_peaks = extract_gt_peaks_from_heatmap(heatmap)

    return {
        "ok": True,
        "blocked": False,
        "error": None,
        "heatmap": heatmap,
        "chapters": chapters,
        "gt_peaks": gt_peaks,
    }


def fetch_youtube_markers(video_id_or_url: str, timeout_s: float = 10.0) -> dict[str, Any]:
    """Fetch a public YouTube watch page and parse heatmap + chapter markers (no bot-gate bypass)."""
    raw = (video_id_or_url or "").strip()
    if not raw:
        return {
            "ok": False,
            "blocked": False,
            "error": "No YouTube video ID or URL provided.",
            "heatmap": [],
            "chapters": [],
            "gt_peaks": [],
        }

    m = _YT_VIDEO_ID_RE.search(raw)
    vid = m.group(1) if m else raw
    url = f"https://www.youtube.com/watch?v={vid}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GamePilot/3.6.0",
            "Accept-Language": "en-US,en;q=0.9",
        },
        method="GET",
    )

    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            "ok": False,
            "blocked": False,
            "error": f"YouTube fetch failed: {exc}",
            "heatmap": [],
            "chapters": [],
            "gt_peaks": [],
        }

    result = parse_youtube_markers_from_html(html)
    result["video_id"] = vid
    result["url"] = url
    return result


# ==============================================================================
# 3. Leak-Free Temporal IoU Metrics & Local Multi-Clip VOD Evaluator
# ==============================================================================
def compute_tiou(s1: int, e1: int, s2: int, e2: int) -> float:
    """Compute 1D Temporal Intersection-over-Union in [0.0, 1.0]."""
    a1, b1 = int(s1), int(e1)
    a2, b2 = int(s2), int(e2)
    inter = max(0, min(b1, b2) - max(a1, a2))
    union = max(b1, b2) - min(a1, a2)
    return float(inter) / float(union) if union > 0 else 0.0


def _get_start_end_ms(item: dict[str, Any]) -> tuple[int, int]:
    if "start_ms" in item and "end_ms" in item:
        return int(item["start_ms"]), int(item["end_ms"])
    s = int(item.get("start_time_ms", 0))
    e = int(item.get("end_time_ms", s + int(item.get("duration_ms", 0))))
    return s, e


def dedup_gt_intervals(
    intervals: list[dict[str, Any]],
    thresh: float = 0.7,
) -> list[dict[str, Any]]:
    """Deduplicate overlapping ground-truth intervals with tIoU >= `thresh`."""
    if not intervals:
        return []

    def _priority(iv: dict[str, Any]) -> float:
        for k in ("intensity", "composite_score", "score", "confidence"):
            if iv.get(k) is not None:
                try:
                    return float(iv[k])
                except (TypeError, ValueError):
                    pass
        return 0.0

    ordered = sorted(intervals, key=_priority, reverse=True)
    kept: list[dict[str, Any]] = []
    for iv in ordered:
        s1, e1 = _get_start_end_ms(iv)
        if any(compute_tiou(s1, e1, *_get_start_end_ms(k)) >= thresh for k in kept):
            continue
        kept.append(dict(iv))
    return kept


def greedy_match_tiou(
    preds: list[dict[str, Any]],
    gts: list[dict[str, Any]],
    thresh: float,
) -> tuple[int, list[float]]:
    """1-to-1 greedy matching between predicted and ground-truth windows by descending tIoU."""
    if not preds or not gts:
        return 0, []

    pairs: list[tuple[float, int, int]] = []
    for pi, p in enumerate(preds):
        ps, pe = _get_start_end_ms(p)
        for gi, g in enumerate(gts):
            gs, ge = _get_start_end_ms(g)
            iou = compute_tiou(ps, pe, gs, ge)
            if iou >= thresh:
                pairs.append((iou, pi, gi))

    pairs.sort(reverse=True)
    used_p: set[int] = set()
    used_g: set[int] = set()
    matched: list[float] = []
    for iou, pi, gi in pairs:
        if pi not in used_p and gi not in used_g:
            used_p.add(pi)
            used_g.add(gi)
            matched.append(round(float(iou), 4))
    return len(matched), matched


def evaluate_local_vods(
    db_path: Optional[str] = None,
    game_id: Optional[str] = None,
    min_clips_per_vod: int = 3,
    dedup_thresh: float = 0.7,
    detector_fn: Optional[Callable[[dict[str, Any]], list[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """Evaluate local multi-clip VODs in `gamepilot.db` on tIoU@0.2, tIoU@0.3, tIoU@0.5.

    Read-only SQLite access. Deduplicates approved clips per source_video using
    `dedup_gt_intervals(thresh=dedup_thresh)` as ground-truth windows.
    """
    resolved_path = db_path or _default_db_path()
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(f"SQLite database not found: {resolved_path}")

    conn = sqlite3.connect(f"file:{resolved_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "clips" not in tables:
            raise RuntimeError(f"Database missing 'clips' table: {resolved_path}")

        target_game = (game_id or "").strip().lower() or None
        vod_rows = cur.execute(
            """
            SELECT source_video,
                   COALESCE(NULLIF(LOWER(TRIM(game_id)), ''), 'unknown') AS gid,
                   COUNT(*) AS total_clips,
                   SUM(CASE WHEN LOWER(TRIM(status)) = 'approved' THEN 1 ELSE 0 END) AS approved_clips
            FROM clips
            WHERE source_video IS NOT NULL AND TRIM(source_video) != ''
            GROUP BY source_video
            HAVING approved_clips >= 1 AND total_clips >= ?
            ORDER BY approved_clips DESC, total_clips DESC
            """,
            (int(min_clips_per_vod),),
        ).fetchall()

        per_vod: list[dict[str, Any]] = []
        by_game_acc: dict[str, dict[str, int]] = defaultdict(
            lambda: {"vods": 0, "gt": 0, "h02": 0, "h03": 0, "h05": 0}
        )
        tot_gt = tot_h02 = tot_h03 = tot_h05 = 0

        for vrow in vod_rows:
            sv = str(vrow["source_video"])
            gid = str(vrow["gid"])
            if target_game and gid != target_game:
                continue

            clip_rows = cur.execute(
                """
                SELECT id, start_time_ms, end_time_ms, duration_ms, composite_score, status, title
                FROM clips
                WHERE source_video = ?
                ORDER BY composite_score DESC
                """,
                (sv,),
            ).fetchall()

            all_clips = [
                {
                    "id": str(r["id"]),
                    "start_time_ms": int(r["start_time_ms"] or 0),
                    "end_time_ms": int(r["end_time_ms"] or (int(r["start_time_ms"] or 0) + int(r["duration_ms"] or 0))),
                    "duration_ms": int(r["duration_ms"] or 0),
                    "composite_score": float(r["composite_score"] if r["composite_score"] is not None else 50.0),
                    "status": str(r["status"] or "").strip().lower(),
                    "title": str(r["title"] or ""),
                }
                for r in clip_rows
            ]

            approved_raw = [
                {
                    "start_ms": c["start_time_ms"],
                    "end_ms": c["end_time_ms"],
                    "composite_score": c["composite_score"],
                    "title": c["title"],
                }
                for c in all_clips
                if c["status"] == "approved"
            ]
            gts = dedup_gt_intervals(approved_raw, thresh=dedup_thresh)
            if not gts:
                continue

            if detector_fn is not None:
                preds = detector_fn({
                    "source_video": sv,
                    "game_id": gid,
                    "gt_intervals": gts,
                    "db_clips": all_clips,
                })
            else:
                # Leak-free ranking evaluation: take top-K by composite_score alone (no status leakage)
                k = max(len(gts), min(10, len(all_clips)))
                preds = sorted(all_clips, key=lambda c: c["composite_score"], reverse=True)[:k]

            h02, _ = greedy_match_tiou(preds, gts, 0.2)
            h03, _ = greedy_match_tiou(preds, gts, 0.3)
            h05, _ = greedy_match_tiou(preds, gts, 0.5)

            n_gt = len(gts)
            tot_gt += n_gt
            tot_h02 += h02
            tot_h03 += h03
            tot_h05 += h05

            ga = by_game_acc[gid]
            ga["vods"] += 1
            ga["gt"] += n_gt
            ga["h02"] += h02
            ga["h03"] += h03
            ga["h05"] += h05

            per_vod.append({
                "source_video": sv,
                "game_id": gid,
                "total_db_clips": len(all_clips),
                "gt_count": n_gt,
                "pred_count": len(preds),
                "hits_02": h02,
                "hits_03": h03,
                "hits_05": h05,
                "tiou_02": round(100.0 * h02 / n_gt, 1),
                "tiou_03": round(100.0 * h03 / n_gt, 1),
                "tiou_05": round(100.0 * h05 / n_gt, 1),
            })
    finally:
        conn.close()

    by_game: dict[str, dict[str, Any]] = {}
    for gid, st in sorted(by_game_acc.items()):
        denom = max(1, st["gt"])
        by_game[gid] = {
            "vods": st["vods"],
            "gt_count": st["gt"],
            "tiou_02": round(100.0 * st["h02"] / denom, 1),
            "tiou_03": round(100.0 * st["h03"] / denom, 1),
            "tiou_05": round(100.0 * st["h05"] / denom, 1),
        }

    denom_tot = max(1, tot_gt)
    return {
        "db_path": resolved_path,
        "game_filter": (game_id or "").strip().lower() or None,
        "vod_count": len(per_vod),
        "total_gt": tot_gt,
        "tiou_02": round(100.0 * tot_h02 / denom_tot, 1) if tot_gt else 0.0,
        "tiou_03": round(100.0 * tot_h03 / denom_tot, 1) if tot_gt else 0.0,
        "tiou_05": round(100.0 * tot_h05 / denom_tot, 1) if tot_gt else 0.0,
        "by_game": by_game,
        "per_vod": per_vod,
    }


# ==============================================================================
# 4. Deterministic Signal-Diff Forensics & Bounded Skill Patch Proposals
# ==============================================================================
def _dist_stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "mean": 0.0, "median": 0.0, "std": 0.0}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "count": int(len(arr)),
        "mean": round(float(np.mean(arr)), 3),
        "median": round(float(np.median(arr)), 3),
        "std": round(float(np.std(arr)), 3),
    }


def run_signal_diff_forensics(
    db_path: Optional[str] = None,
    game_id: Optional[str] = None,
) -> dict[str, Any]:
    """Compute deterministic feature distribution diffs between rejected/missed vs approved clips."""
    resolved_path = db_path or _default_db_path()
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(f"SQLite database not found: {resolved_path}")

    conn = sqlite3.connect(f"file:{resolved_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        clip_cols = {r[1] for r in cur.execute("PRAGMA table_info(clips)").fetchall()}
        wanted = [
            "id", "game_id", "status", "composite_score", "duration_ms",
            "mood_scores", "format_recommendation", "rationale",
        ]
        sel = [c for c in wanted if c in clip_cols]
        rows = cur.execute(f"SELECT {', '.join(sel)} FROM clips").fetchall()
    finally:
        conn.close()

    target_game = (game_id or "").strip().lower() or None

    approved_scores: list[float] = []
    rejected_scores: list[float] = []
    approved_durs: list[float] = []
    rejected_durs: list[float] = []
    mood_axes = ("skill", "funny", "montage", "viral")
    approved_moods: dict[str, list[float]] = {m: [] for m in mood_axes}
    rejected_moods: dict[str, list[float]] = {m: [] for m in mood_axes}
    fmt_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"approved": 0, "rejected": 0})

    for row in rows:
        rd = {k: row[k] for k in row.keys()}
        gid = str(rd.get("game_id") or "unknown").strip().lower() or "unknown"
        if target_game and gid != target_game:
            continue

        status = str(rd.get("status") or "").strip().lower()
        if status not in ("approved", "rejected"):
            continue

        score = float(rd.get("composite_score") if rd.get("composite_score") is not None else 50.0)
        dur_ms = float(rd.get("duration_ms") or 0.0)
        moods = _safe_json_dict(rd.get("mood_scores"))
        rationale = _safe_json_dict(rd.get("rationale"))
        fmt_rec = str(
            rd.get("format_recommendation")
            or rationale.get("format_recommendation")
            or "unknown"
        ).strip().lower() or "unknown"

        if status == "approved":
            approved_scores.append(score)
            if dur_ms > 0:
                approved_durs.append(dur_ms)
            for m in mood_axes:
                if moods.get(m) is not None:
                    approved_moods[m].append(float(moods[m]))
            fmt_counts[fmt_rec]["approved"] += 1
        else:
            rejected_scores.append(score)
            if dur_ms > 0:
                rejected_durs.append(dur_ms)
            for m in mood_axes:
                if moods.get(m) is not None:
                    rejected_moods[m].append(float(moods[m]))
            fmt_counts[fmt_rec]["rejected"] += 1

    app_sc_stats = _dist_stats(approved_scores)
    rej_sc_stats = _dist_stats(rejected_scores)
    app_dur_stats = _dist_stats(approved_durs)
    rej_dur_stats = _dist_stats(rejected_durs)

    mood_diffs: dict[str, dict[str, Any]] = {}
    for m in mood_axes:
        a_st = _dist_stats(approved_moods[m])
        r_st = _dist_stats(rejected_moods[m])
        mood_diffs[m] = {
            "approved": a_st,
            "rejected": r_st,
            "delta_mean": round(a_st["mean"] - r_st["mean"], 3),
        }

    format_breakdown: dict[str, dict[str, Any]] = {}
    for fmt, cnts in sorted(fmt_counts.items()):
        tot = cnts["approved"] + cnts["rejected"]
        format_breakdown[fmt] = {
            "approved": cnts["approved"],
            "rejected": cnts["rejected"],
            "total": tot,
            "approval_rate": round(cnts["approved"] / float(max(1, tot)), 4),
        }

    flags: list[str] = []
    if len(approved_scores) >= 3 and len(rejected_scores) >= 3:
        if app_sc_stats["mean"] - rej_sc_stats["mean"] < 3.0:
            flags.append("weak_composite_separation")
        if app_dur_stats["mean"] - rej_dur_stats["mean"] > 4000.0:
            flags.append("approved_clips_longer_than_rejected")
        elif rej_dur_stats["mean"] - app_dur_stats["mean"] > 4000.0:
            flags.append("rejected_clips_longer_than_approved")

    return {
        "db_path": resolved_path,
        "game_id": target_game or "all",
        "total_approved": len(approved_scores),
        "total_rejected": len(rejected_scores),
        "feature_diffs": {
            "composite_score": {
                "approved": app_sc_stats,
                "rejected": rej_sc_stats,
                "delta_mean": round(app_sc_stats["mean"] - rej_sc_stats["mean"], 3),
                "delta_median": round(app_sc_stats["median"] - rej_sc_stats["median"], 3),
            },
            "duration_ms": {
                "approved": app_dur_stats,
                "rejected": rej_dur_stats,
                "delta_mean": round(app_dur_stats["mean"] - rej_dur_stats["mean"], 3),
                "delta_median": round(app_dur_stats["median"] - rej_dur_stats["median"], 3),
            },
            "mood_scores": mood_diffs,
        },
        "format_recommendation": format_breakdown,
        "diagnostic_flags": flags,
    }


def _clamp_bound(key: str, val: float) -> float:
    lo, hi = _BOUNDS[key]
    return round(max(lo, min(hi, float(val))), 3)


def propose_skill_update_from_forensics(
    forensics: dict[str, Any],
    current_skill: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Generate a bounded, human-gated game skill patch proposal from signal-diff forensics.

    NEVER auto-applies changes (`requires_human_approval=True`, `auto_applied=False`).
    """
    base = dict(_DEFAULT_PARAMS)
    if isinstance(current_skill, dict):
        base.update(current_skill)

    n_app = int(forensics.get("total_approved") or 0)
    n_rej = int(forensics.get("total_rejected") or 0)
    diffs = forensics.get("feature_diffs") or {}
    reasons: list[str] = []
    patch: dict[str, Any] = {}

    if n_app < 2 or n_rej < 2:
        return {
            "status": "insufficient_data",
            "requires_human_approval": True,
            "auto_applied": False,
            "bounds_checked": True,
            "game_id": forensics.get("game_id", base.get("game_id", "generic")),
            "sample_size": {"approved": n_app, "rejected": n_rej},
            "proposed_patch": {},
            "reasons": ["Need at least 2 approved and 2 rejected clips before proposing skill adjustments."],
        }

    # 1. Duration-driven causal pad adjustment (bounded by game_skills._BOUNDS)
    dur_delta = float((diffs.get("duration_ms") or {}).get("delta_mean") or 0.0)
    cur_pre = float(base.get("clip_pre_pad_s", 6.0))
    cur_post = float(base.get("clip_post_pad_s", 5.0))
    if dur_delta > 4000.0:
        new_pre = _clamp_bound("clip_pre_pad_s", cur_pre + 1.5)
        if new_pre != cur_pre:
            patch["clip_pre_pad_s"] = new_pre
            reasons.append(f"Approved clips average {dur_delta / 1000.0:.1f}s longer; expand pre-pad within bounds.")
    elif dur_delta < -4000.0:
        new_post = _clamp_bound("clip_post_pad_s", cur_post - 1.0)
        if new_post != cur_post:
            patch["clip_post_pad_s"] = new_post
            reasons.append(f"Rejected clips average {-dur_delta / 1000.0:.1f}s longer; tighten post-pad within bounds.")

    # 2. Mood-driven weight adjustment (normalized to sum == 1.0)
    mood_diffs = diffs.get("mood_scores") or {}
    skill_d = float((mood_diffs.get("skill") or {}).get("delta_mean") or 0.0)
    funny_d = float((mood_diffs.get("funny") or {}).get("delta_mean") or 0.0)
    montage_d = float((mood_diffs.get("montage") or {}).get("delta_mean") or 0.0)

    weights = {k: float(base.get(k, _DEFAULT_PARAMS[k])) for k in _WEIGHT_KEYS}
    weight_changed = False
    if skill_d >= 5.0 or montage_d >= 5.0:
        weights["motion_weight"] += 0.05
        weight_changed = True
        reasons.append("Approved clips show stronger skill/montage scores; nudge motion_weight up.")
    if funny_d >= 5.0:
        weights["reaction_weight"] += 0.05
        weight_changed = True
        reasons.append("Approved clips show stronger funny/reaction scores; nudge reaction_weight up.")
    elif funny_d <= -5.0:
        weights["audio_weight"] = max(0.08, weights["audio_weight"] - 0.04)
        weight_changed = True
        reasons.append("Rejected clips over-index on raw loudness/funny axis; nudge audio_weight down.")

    if weight_changed:
        w_sum = sum(max(0.05, v) for v in weights.values())
        for k in _WEIGHT_KEYS:
            patch[k] = round(max(0.05, weights[k]) / w_sum, 4)

    # 3. False-positive rate check -> tighten audio threshold if rejected dominates
    if n_rej >= max(4, n_app * 2):
        cur_db = float(base.get("audio_threshold_db", -17.0))
        new_db = _clamp_bound("audio_threshold_db", cur_db + 1.5)
        if new_db != cur_db:
            patch["audio_threshold_db"] = new_db
            reasons.append("High rejection ratio (>2:1); raise audio_threshold_db within safe bounds to cut noise.")

    return {
        "status": "proposed" if patch else "no_change_needed",
        "requires_human_approval": True,
        "auto_applied": False,
        "bounds_checked": True,
        "game_id": forensics.get("game_id", base.get("game_id", "generic")),
        "sample_size": {"approved": n_app, "rejected": n_rej},
        "proposed_patch": patch,
        "reasons": reasons or ["Current skill parameters align with approved/rejected distributions."],
    }
