"""Leakage-free Grouped-CV & Temporal Holdout Backtest Harness for GamePilot.

Reconciles `clips.status IN ('approved', 'rejected')` with deduplicated `clip_feedback`
(latest row per `clip_id`), extracts features via `detection.ranker`, and compares:
  - Baseline: existing `composite_score` (0-100)
  - Candidate: Calibrated Hierarchical Bradley-Terry `PersonalizedClipRanker`

Run from `sidecar/`:
    python -m eval.run_backtest
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold

# Ensure sidecar root is importable when invoked as `python -m eval.run_backtest`
_SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(_SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(_SIDECAR_DIR))

from detection.ranker import PersonalizedClipRanker, extract_feature_vector


def default_db_path() -> str:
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


def load_canonical_dataset(
    db_path: str,
    game_id: Optional[str] = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load deduplicated labeled clips from SQLite, reconciling clips.status and clip_feedback."""
    if not db_path or not os.path.exists(db_path):
        raise FileNotFoundError(f"SQLite database not found: {db_path}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()

        # Check available tables
        tables = {
            r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "clips" not in tables:
            raise RuntimeError(f"Database missing 'clips' table: {db_path}")

        dedup_feedback: dict[str, dict[str, Any]] = {}
        total_fb_rows = 0
        if "clip_feedback" in tables:
            total_fb_rows = int(cur.execute("SELECT COUNT(*) FROM clip_feedback").fetchone()[0])
            fb_rows = cur.execute(
                """
                SELECT clip_id, action, rating, written_reason, feedback_at
                FROM (
                    SELECT clip_id, action, rating, written_reason, feedback_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY clip_id
                               ORDER BY feedback_at DESC, rowid DESC
                           ) AS rn
                    FROM clip_feedback
                )
                WHERE rn = 1
                """
            ).fetchall()
            for row in fb_rows:
                dedup_feedback[str(row["clip_id"])] = {
                    "action": str(row["action"] or "").strip().lower(),
                    "rating": row["rating"],
                    "written_reason": row["written_reason"],
                    "feedback_at": row["feedback_at"],
                }

        clip_cols = {r[1] for r in cur.execute("PRAGMA table_info(clips)").fetchall()}
        wanted_cols = [
            "id", "game_id", "source_video", "status", "composite_score",
            "decima_confidence", "title", "transcript", "rationale",
            "mood_scores", "duration_ms", "start_time_ms", "end_time_ms",
            "format_recommendation", "created_at",
        ]
        select_cols = [c for c in wanted_cols if c in clip_cols]
        rows = cur.execute(f"SELECT {', '.join(select_cols)} FROM clips").fetchall()
    finally:
        conn.close()

    target_game = (game_id or "").strip().lower() or None
    records: list[dict[str, Any]] = []
    status_only_count = 0
    feedback_matched_count = 0

    for row in rows:
        rd = {k: row[k] for k in row.keys()}
        cid = str(rd.get("id") or "")
        status = str(rd.get("status") or "").strip().lower()
        fb = dedup_feedback.get(cid)

        label: Optional[int] = None
        if status == "approved":
            label = 1
        elif status == "rejected":
            label = 0
        elif fb is not None:
            if fb["action"] in ("approve", "approved"):
                label = 1
            elif fb["action"] in ("reject", "rejected"):
                label = 0

        if label is None:
            continue

        gid = str(rd.get("game_id") or "unknown").strip().lower() or "unknown"
        if target_game and gid != target_game:
            continue

        if fb is not None:
            feedback_matched_count += 1
        else:
            status_only_count += 1

        src_vid = str(rd.get("source_video") or "").strip()
        group_key = src_vid if src_vid else f"clip_{cid}"

        # Ordinal grade for NDCG@5: 0=reject, 1=approve, 2=favorite/high-rated
        rating_val = fb.get("rating") if fb else None
        if label == 0:
            rel_grade = 0
        else:
            try:
                rel_grade = 2 if (rating_val is not None and float(rating_val) >= 4.0) else 1
            except (TypeError, ValueError):
                rel_grade = 1

        rationale_dict = _safe_json_dict(rd.get("rationale"))
        mood_dict = _safe_json_dict(rd.get("mood_scores"))

        clip_obj: dict[str, Any] = {
            "id": cid,
            "game_id": gid,
            "source_video": src_vid,
            "group_key": group_key,
            "label": label,
            "rel_grade": rel_grade,
            "composite_score": float(rd.get("composite_score") if rd.get("composite_score") is not None else 50.0),
            "confidence": float(rd.get("decima_confidence") if rd.get("decima_confidence") is not None else 0.5),
            "title": rd.get("title") or "",
            "transcript": rd.get("transcript") or "",
            "rationale": rationale_dict,
            "mood_scores": mood_dict,
            "duration_ms": int(rd.get("duration_ms") or 0),
            "start_time_ms": int(rd.get("start_time_ms") or 0),
            "end_time_ms": int(rd.get("end_time_ms") or 0),
            "format_recommendation": rd.get("format_recommendation") or rationale_dict.get("format_recommendation"),
            "created_at": str(rd.get("created_at") or ""),
            "ocr_text": rationale_dict.get("ocr_text") or "",
            "ocr_flags": rationale_dict.get("ocr_flags") if isinstance(rationale_dict.get("ocr_flags"), dict) else {},
            "medal_events": rationale_dict.get("medal_events") if isinstance(rationale_dict.get("medal_events"), list) else [],
            "rubric_scores": rationale_dict.get("rubric_scores") if isinstance(rationale_dict.get("rubric_scores"), dict) else {},
            "visual_state": rationale_dict.get("visual_state") if isinstance(rationale_dict.get("visual_state"), dict) else {},
            "prosody": rationale_dict.get("prosody") if isinstance(rationale_dict.get("prosody"), dict) else {},
        }
        records.append(clip_obj)

    stats = {
        "db_path": db_path,
        "game_filter": target_game,
        "total_clips": len(records),
        "approved_count": sum(1 for r in records if r["label"] == 1),
        "rejected_count": sum(1 for r in records if r["label"] == 0),
        "unique_source_videos": len({r["group_key"] for r in records}),
        "total_feedback_rows": total_fb_rows,
        "dedup_feedback_clips": len(dedup_feedback),
        "duplicate_feedback_rows_deduped": max(0, total_fb_rows - len(dedup_feedback)),
        "feedback_matched_clips": feedback_matched_count,
        "status_only_clips": status_only_count,
    }
    return records, stats


def compute_ece_5bin(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 5) -> float:
    """5-bin Expected Calibration Error."""
    if len(y_true) == 0:
        return 0.0
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = float(len(y_true))
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        if i == n_bins - 1:
            mask = (y_prob >= lo) & (y_prob <= hi)
        else:
            mask = (y_prob >= lo) & (y_prob < hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        acc = float(np.mean(y_true[mask]))
        conf = float(np.mean(y_prob[mask]))
        ece += (cnt / n) * abs(acc - conf)
    return round(float(ece), 4)


def compute_per_video_ranking_metrics(
    y_true: np.ndarray,
    rel_grades: np.ndarray,
    scores: np.ndarray,
    groups: list[str],
    k: int = 5,
) -> tuple[float, float]:
    """Compute per-video Mean Precision@k and NDCG@k across videos with >=1 positive and >=2 clips."""
    by_group: dict[str, list[int]] = defaultdict(list)
    for idx, g in enumerate(groups):
        by_group[g].append(idx)

    p_at_k_list: list[float] = []
    ndcg_list: list[float] = []

    for g, indices in by_group.items():
        if len(indices) < 2:
            continue
        y_g = y_true[indices]
        if int(np.sum(y_g == 1)) == 0:
            continue
        r_g = rel_grades[indices]
        s_g = scores[indices]
        kk = min(k, len(indices))

        order = np.argsort(-s_g, kind="mergesort")[:kk]
        p_at_k_list.append(float(np.sum(y_g[order] == 1)) / float(kk))

        dcg = sum((2.0 ** float(r_g[idx]) - 1.0) / math.log2(rank + 2.0) for rank, idx in enumerate(order))
        ideal_order = np.argsort(-r_g, kind="mergesort")[:kk]
        idcg = sum((2.0 ** float(r_g[idx]) - 1.0) / math.log2(rank + 2.0) for rank, idx in enumerate(ideal_order))
        ndcg_list.append(dcg / idcg if idcg > 0.0 else 0.0)

    mean_p5 = round(float(np.mean(p_at_k_list)), 4) if p_at_k_list else 0.0
    mean_ndcg5 = round(float(np.mean(ndcg_list)), 4) if ndcg_list else 0.0
    return mean_p5, mean_ndcg5


def cluster_bootstrap_roc_auc_ci(
    y_true: np.ndarray,
    scores: np.ndarray,
    groups: list[str],
    n_boot: int = 1000,
    seed: int = 42,
) -> tuple[Optional[float], Optional[float]]:
    """1,000x cluster bootstrap (resampling whole source_video groups) 95% CI on ROC-AUC."""
    by_group: dict[str, list[int]] = defaultdict(list)
    for idx, g in enumerate(groups):
        by_group[g].append(idx)
    group_keys = sorted(by_group.keys())
    if len(group_keys) < 2 or len(np.unique(y_true)) < 2:
        return None, None

    rng = np.random.default_rng(seed)
    aucs: list[float] = []
    n_groups = len(group_keys)
    group_arrays = [np.asarray(by_group[gk], dtype=np.int64) for gk in group_keys]

    for _ in range(n_boot):
        chosen = rng.integers(0, n_groups, size=n_groups)
        idx = np.concatenate([group_arrays[c] for c in chosen])
        y_b = y_true[idx]
        if len(np.unique(y_b)) < 2:
            continue
        aucs.append(float(roc_auc_score(y_b, scores[idx])))

    if len(aucs) < 20:
        return None, None
    lo, hi = np.percentile(aucs, [2.5, 97.5])
    return round(float(lo), 4), round(float(hi), 4)


def evaluate_predictions(
    y_true: np.ndarray,
    rel_grades: np.ndarray,
    probs: np.ndarray,
    groups: list[str],
    n_boot: int = 1000,
) -> dict[str, Any]:
    """Compute full suite of ranking, calibration, and separation metrics."""
    probs_clip = np.clip(probs, 0.0, 1.0)
    scores_100 = probs_clip * 100.0
    has_both = len(np.unique(y_true)) >= 2

    roc_auc = round(float(roc_auc_score(y_true, probs_clip)), 4) if has_both else None
    pr_auc = round(float(average_precision_score(y_true, probs_clip)), 4) if has_both else None
    brier = round(float(brier_score_loss(y_true, probs_clip)), 4) if len(y_true) > 0 else None
    ece = compute_ece_5bin(y_true, probs_clip)
    p5, ndcg5 = compute_per_video_ranking_metrics(y_true, rel_grades, probs_clip, groups, k=5)
    ci_lo, ci_hi = cluster_bootstrap_roc_auc_ci(y_true, probs_clip, groups, n_boot=n_boot)

    pos_scores = scores_100[y_true == 1]
    neg_scores = scores_100[y_true == 0]
    app_mean = round(float(np.mean(pos_scores)), 2) if len(pos_scores) > 0 else 0.0
    rej_mean = round(float(np.mean(neg_scores)), 2) if len(neg_scores) > 0 else 0.0
    sep = round(app_mean - rej_mean, 2) if (len(pos_scores) > 0 and len(neg_scores) > 0) else 0.0
    std_100 = round(float(np.std(scores_100)), 2) if len(scores_100) > 0 else 0.0

    return {
        "oof_roc_auc": roc_auc,
        "roc_auc_ci95": [ci_lo, ci_hi] if (ci_lo is not None and ci_hi is not None) else None,
        "pr_auc": pr_auc,
        "brier_score": brier,
        "ece_5bin": ece,
        "mean_precision_at_5": p5,
        "ndcg_at_5": ndcg5,
        "approved_mean_score": app_mean,
        "rejected_mean_score": rej_mean,
        "score_separation": sep,
        "score_std": std_100,
    }


def _run_repeated_grouped_cv(
    records: list[dict[str, Any]],
    n_repeats: int = 5,
) -> tuple[np.ndarray, str]:
    """Run Repeated Stratified Group K-Fold (grouped by source_video) returning averaged OOF probs."""
    n = len(records)
    y = np.asarray([r["label"] for r in records], dtype=np.int64)
    gids = [r["game_id"] for r in records]
    groups = [r["group_key"] for r in records]
    unique_groups = sorted(set(groups))

    if n < 4 or len(np.unique(y)) < 2:
        return np.full(n, float(np.mean(y)) if n > 0 else 0.5, dtype=np.float64), "insufficient_data"

    oof_sum = np.zeros(n, dtype=np.float64)
    oof_cnt = np.zeros(n, dtype=np.float64)
    strategy = "repeated_stratified_group_kfold"

    use_grouped = len(unique_groups) >= 2
    if not use_grouped:
        strategy = "repeated_stratified_kfold_fallback"

    for rep in range(max(1, n_repeats)):
        rng = np.random.default_rng(42 + rep * 17)
        splits: list[tuple[np.ndarray, np.ndarray]] = []

        if use_grouped:
            # Permute group IDs per repeat so StratifiedGroupKFold creates distinct fold assignments
            perm = rng.permutation(len(unique_groups))
            g_remap = {unique_groups[orig]: f"g_{new_i:04d}" for new_i, orig in enumerate(perm)}
            rep_groups = [g_remap[g] for g in groups]
            n_splits = min(5, len(unique_groups))
            try:
                sgkf = StratifiedGroupKFold(n_splits=n_splits)
                for tr, va in sgkf.split(np.zeros((n, 1)), y, rep_groups):
                    if len(np.unique(y[tr])) >= 2 and len(va) > 0:
                        splits.append((tr, va))
            except Exception:
                splits = []

        if len(splits) < 2:
            strategy = "repeated_stratified_kfold_fallback"
            min_cls = int(min(np.sum(y == 0), np.sum(y == 1)))
            if min_cls >= 2:
                n_splits = min(5, min_cls)
                skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42 + rep)
                splits = list(skf.split(np.zeros((n, 1)), y))

        for tr, va in splits:
            if len(np.unique(y[tr])) < 2:
                continue
            tr_clips = [records[i] for i in tr]
            tr_y = y[tr]
            tr_gids = [gids[i] for i in tr]
            tr_groups = [groups[i] for i in tr]

            ranker = PersonalizedClipRanker()
            ranker.fit(tr_clips, tr_y, game_ids=tr_gids, groups=tr_groups)

            va_clips = [records[i] for i in va]
            va_gids = [gids[i] for i in va]
            preds = ranker.predict_proba(va_clips, game_ids=va_gids)
            oof_sum[va] += preds
            oof_cnt[va] += 1.0

    # Any sample never placed in validation (e.g. pathological single-group edge case) gets global prior
    prior = float(np.mean(y))
    oof_probs = np.where(oof_cnt > 0, oof_sum / np.maximum(oof_cnt, 1.0), prior)
    return oof_probs, strategy


def _run_temporal_holdout(
    records: list[dict[str, Any]],
    holdout_frac: float = 0.20,
) -> dict[str, Any]:
    """Chronological walk-forward holdout locking the newest 20% of source_video sessions."""
    by_group: dict[str, list[int]] = defaultdict(list)
    for idx, r in enumerate(records):
        by_group[r["group_key"]].append(idx)

    if len(by_group) < 3:
        return {"available": False, "reason": "Fewer than 3 distinct source_video sessions"}

    # Sort sessions chronologically by earliest created_at
    ordered_groups = sorted(
        by_group.keys(),
        key=lambda g: min(records[i]["created_at"] for i in by_group[g]),
    )
    n_test_groups = max(1, int(round(len(ordered_groups) * holdout_frac)))
    test_groups = set(ordered_groups[-n_test_groups:])

    tr_idx = [i for i, r in enumerate(records) if r["group_key"] not in test_groups]
    te_idx = [i for i, r in enumerate(records) if r["group_key"] in test_groups]

    y = np.asarray([r["label"] for r in records], dtype=np.int64)
    rel = np.asarray([r["rel_grade"] for r in records], dtype=np.int64)
    if len(tr_idx) < 4 or len(te_idx) < 2 or len(np.unique(y[tr_idx])) < 2:
        return {"available": False, "reason": "Insufficient class balance for temporal holdout"}

    ranker = PersonalizedClipRanker()
    ranker.fit(
        [records[i] for i in tr_idx],
        y[tr_idx],
        game_ids=[records[i]["game_id"] for i in tr_idx],
        groups=[records[i]["group_key"] for i in tr_idx],
    )
    te_ranker_probs = ranker.predict_proba(
        [records[i] for i in te_idx],
        game_ids=[records[i]["game_id"] for i in te_idx],
    )
    te_base_probs = np.clip(
        np.asarray([records[i]["composite_score"] for i in te_idx], dtype=np.float64) / 100.0,
        0.0,
        1.0,
    )
    te_groups = [records[i]["group_key"] for i in te_idx]

    return {
        "available": True,
        "train_clips": len(tr_idx),
        "test_clips": len(te_idx),
        "test_videos": len(test_groups),
        "baseline": evaluate_predictions(y[te_idx], rel[te_idx], te_base_probs, te_groups, n_boot=200),
        "ranker": evaluate_predictions(y[te_idx], rel[te_idx], te_ranker_probs, te_groups, n_boot=200),
    }


def run_backtest(
    db_path: Optional[str] = None,
    game_id: Optional[str] = None,
    n_repeats: int = 5,
    n_boot: int = 1000,
) -> dict[str, Any]:
    """Run full Grouped-CV + Temporal Holdout backtest comparing Baseline vs Calibrated Ranker."""
    resolved_db = db_path or default_db_path()
    records, dataset_stats = load_canonical_dataset(resolved_db, game_id=game_id)

    if not records:
        return {
            "dataset": dataset_stats,
            "cv_strategy": "no_data",
            "baseline": {},
            "ranker": {},
            "temporal_holdout": {"available": False, "reason": "No labeled clips"},
            "per_game": {},
            "gate_verdict": {"passed": False, "reasons": ["No labeled clips found in database"]},
        }

    y = np.asarray([r["label"] for r in records], dtype=np.int64)
    rel = np.asarray([r["rel_grade"] for r in records], dtype=np.int64)
    groups = [r["group_key"] for r in records]
    base_probs = np.clip(
        np.asarray([r["composite_score"] for r in records], dtype=np.float64) / 100.0,
        0.0,
        1.0,
    )

    oof_ranker_probs, cv_strategy = _run_repeated_grouped_cv(records, n_repeats=n_repeats)

    baseline_metrics = evaluate_predictions(y, rel, base_probs, groups, n_boot=n_boot)
    ranker_metrics = evaluate_predictions(y, rel, oof_ranker_probs, groups, n_boot=n_boot)
    temporal = _run_temporal_holdout(records, holdout_frac=0.20)

    # Per-game breakdown with sparse-game guard (>= 2 distinct videos with both classes & >= 12 clips)
    per_game: dict[str, Any] = {}
    by_game: dict[str, list[int]] = defaultdict(list)
    for idx, r in enumerate(records):
        by_game[r["game_id"]].append(idx)

    mature_regressions: list[str] = []
    for gid, idxs in sorted(by_game.items()):
        y_g = y[idxs]
        rel_g = rel[idxs]
        grp_g = [groups[i] for i in idxs]
        vids_with_both = 0
        vid_map: dict[str, set[int]] = defaultdict(set)
        for i in idxs:
            vid_map[groups[i]].add(int(y[i]))
        for cls_set in vid_map.values():
            if len(cls_set) >= 2:
                vids_with_both += 1
        is_mature = len(idxs) >= 12 and vids_with_both >= 2

        g_base = evaluate_predictions(y_g, rel_g, base_probs[idxs], grp_g, n_boot=200)
        g_rank = evaluate_predictions(y_g, rel_g, oof_ranker_probs[idxs], grp_g, n_boot=200)
        per_game[gid] = {
            "n_clips": len(idxs),
            "approved": int(np.sum(y_g == 1)),
            "rejected": int(np.sum(y_g == 0)),
            "unique_videos": len(vid_map),
            "videos_with_both_classes": vids_with_both,
            "mature_for_gate": is_mature,
            "baseline": g_base,
            "ranker": g_rank,
        }
        if (
            is_mature
            and g_base["oof_roc_auc"] is not None
            and g_rank["oof_roc_auc"] is not None
            and (g_rank["oof_roc_auc"] < g_base["oof_roc_auc"] - 0.03)
        ):
            mature_regressions.append(
                f"{gid}: ROC-AUC regressed {g_base['oof_roc_auc']:.4f} -> {g_rank['oof_roc_auc']:.4f}"
            )

    # Go/No-Go Promotion Gate (Section 2.3)
    gate_reasons: list[str] = []
    b_auc = baseline_metrics.get("oof_roc_auc")
    r_auc = ranker_metrics.get("oof_roc_auc")
    b_brier = baseline_metrics.get("brier_score")
    r_brier = ranker_metrics.get("brier_score")
    r_std = float(ranker_metrics.get("score_std") or 0.0)

    if b_auc is not None and r_auc is not None:
        if r_auc < b_auc + 0.020:
            gate_reasons.append(
                f"OOF ROC-AUC lift {r_auc - b_auc:+.4f} below +0.020 target ({b_auc:.4f} -> {r_auc:.4f})"
            )
    else:
        gate_reasons.append("Insufficient class diversity to compute OOF ROC-AUC")

    if b_brier is not None and r_brier is not None and r_brier > b_brier:
        gate_reasons.append(f"Brier score did not improve ({b_brier:.4f} -> {r_brier:.4f})")

    if r_std < 8.0:
        gate_reasons.append(f"Collapsed score distribution (std={r_std:.2f} < 8.0)")

    gate_reasons.extend(mature_regressions)

    gate_passed = len(gate_reasons) == 0
    if gate_passed:
        gate_reasons.append("All Go/No-Go promotion gates passed")

    return {
        "dataset": dataset_stats,
        "cv_strategy": cv_strategy,
        "baseline": baseline_metrics,
        "ranker": ranker_metrics,
        "deltas": {
            "oof_roc_auc": round(r_auc - b_auc, 4) if (r_auc is not None and b_auc is not None) else None,
            "pr_auc": (
                round(ranker_metrics["pr_auc"] - baseline_metrics["pr_auc"], 4)
                if (ranker_metrics.get("pr_auc") is not None and baseline_metrics.get("pr_auc") is not None)
                else None
            ),
            "brier_score": round(r_brier - b_brier, 4) if (r_brier is not None and b_brier is not None) else None,
            "ece_5bin": round(ranker_metrics["ece_5bin"] - baseline_metrics["ece_5bin"], 4),
            "score_separation": round(ranker_metrics["score_separation"] - baseline_metrics["score_separation"], 2),
        },
        "temporal_holdout": temporal,
        "per_game": per_game,
        "gate_verdict": {
            "passed": gate_passed,
            "reasons": gate_reasons,
        },
    }


def train_ranker_from_db(
    db_path: Optional[str] = None,
    game_id: Optional[str] = None,
) -> dict[str, Any]:
    """Train a PersonalizedClipRanker on canonical DB labels and return serialized model + backtest."""
    resolved_db = db_path or default_db_path()
    records, stats = load_canonical_dataset(resolved_db, game_id=game_id)
    if len(records) < 4:
        raise ValueError(f"Need at least 4 labeled clips to train ranker (found {len(records)})")

    y = np.asarray([r["label"] for r in records], dtype=np.int64)
    gids = [r["game_id"] for r in records]
    groups = [r["group_key"] for r in records]

    ranker = PersonalizedClipRanker()
    ranker.fit(records, y, game_ids=gids, groups=groups)
    backtest = run_backtest(resolved_db, game_id=game_id, n_repeats=3, n_boot=300)

    return {
        "model": ranker.to_dict(),
        "dataset": stats,
        "backtest": backtest,
    }


def _print_report(result: dict[str, Any]) -> None:
    ds = result["dataset"]
    b = result["baseline"]
    r = result["ranker"]
    d = result.get("deltas") or {}
    gate = result["gate_verdict"]

    print("=" * 72)
    print("GamePilot Grouped-CV Backtest Report")
    print("=" * 72)
    print(
        f"DB: {ds['db_path']}\n"
        f"Labeled clips: {ds['total_clips']} "
        f"(approved={ds['approved_count']}, rejected={ds['rejected_count']}, "
        f"videos={ds['unique_source_videos']})\n"
        f"Feedback dedup: {ds['total_feedback_rows']} rows -> {ds['dedup_feedback_clips']} clips "
        f"({ds['duplicate_feedback_rows_deduped']} duplicates removed; "
        f"{ds['status_only_clips']} status-only clips reconciled)\n"
        f"CV strategy: {result['cv_strategy']}"
    )
    print("-" * 72)
    print(f"{'Metric':<24} {'Baseline':>14} {'Cal. Ranker':>14} {'Delta':>14}")
    print("-" * 72)

    def _fmt(v: Any) -> str:
        return f"{v:.4f}" if isinstance(v, float) else str(v)

    rows = [
        ("OOF ROC-AUC", b.get("oof_roc_auc"), r.get("oof_roc_auc"), d.get("oof_roc_auc")),
        ("PR-AUC", b.get("pr_auc"), r.get("pr_auc"), d.get("pr_auc")),
        ("Brier Score (lower)", b.get("brier_score"), r.get("brier_score"), d.get("brier_score")),
        ("5-bin ECE (lower)", b.get("ece_5bin"), r.get("ece_5bin"), d.get("ece_5bin")),
        ("Mean Precision@5", b.get("mean_precision_at_5"), r.get("mean_precision_at_5"), None),
        ("NDCG@5", b.get("ndcg_at_5"), r.get("ndcg_at_5"), None),
        ("Separation Δμ (0-100)", b.get("score_separation"), r.get("score_separation"), d.get("score_separation")),
        ("Score Std (0-100)", b.get("score_std"), r.get("score_std"), None),
    ]
    for name, bv, rv, dv in rows:
        d_str = f"{dv:+.4f}" if isinstance(dv, float) else "-"
        print(f"{name:<24} {_fmt(bv):>14} {_fmt(rv):>14} {d_str:>14}")

    print("-" * 72)
    print(f"Baseline ROC-AUC 95% CI: {b.get('roc_auc_ci95')}")
    print(f"Ranker   ROC-AUC 95% CI: {r.get('roc_auc_ci95')}")

    th = result.get("temporal_holdout") or {}
    if th.get("available"):
        print(
            f"Temporal Holdout ({th['test_clips']} clips / {th['test_videos']} newest videos): "
            f"Baseline AUC={th['baseline'].get('oof_roc_auc')} vs Ranker AUC={th['ranker'].get('oof_roc_auc')}, "
            f"Brier {th['baseline'].get('brier_score')} -> {th['ranker'].get('brier_score')}"
        )

    print("-" * 72)
    print("Per-Game Breakdown:")
    for gid, info in sorted((result.get("per_game") or {}).items()):
        tag = "mature" if info["mature_for_gate"] else "sparse"
        print(
            f"  {gid:<14} n={info['n_clips']:>3} ({info['approved']}+/{info['rejected']}-, "
            f"{info['unique_videos']} vids, {tag}): "
            f"AUC {info['baseline'].get('oof_roc_auc')} -> {info['ranker'].get('oof_roc_auc')}, "
            f"Brier {info['baseline'].get('brier_score')} -> {info['ranker'].get('brier_score')}"
        )

    print("-" * 72)
    print(f"Go/No-Go Gate: {'PASSED' if gate['passed'] else 'BLOCKED'}")
    for reason in gate["reasons"]:
        print(f"  - {reason}")
    print("=" * 72)


def main() -> None:
    parser = argparse.ArgumentParser(description="GamePilot Grouped-CV Backtest Harness")
    parser.add_argument("--db", type=str, default=None, help="Path to gamepilot.db")
    parser.add_argument("--game", type=str, default=None, help="Optional game_id filter")
    parser.add_argument("--repeats", type=int, default=5, help="Repeated Group K-Fold repeats")
    parser.add_argument("--boot", type=int, default=1000, help="Cluster bootstrap iterations")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args()

    result = run_backtest(
        db_path=args.db,
        game_id=args.game,
        n_repeats=args.repeats,
        n_boot=args.boot,
    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        _print_report(result)


if __name__ == "__main__":
    main()
