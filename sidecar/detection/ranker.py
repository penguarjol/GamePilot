"""Personalized small-data clip ranker: Hierarchical L2 Logistic + Pairwise Bradley-Terry
with Platt Sigmoid calibration, Laplace uncertainty, and per-clip feature attributions.

Uses only already-bundled numpy, scipy, and scikit-learn (0 MB extra dependencies).
"""
from __future__ import annotations

import json
import math
from typing import Any, Optional

import numpy as np
from scipy.optimize import minimize

FEATURE_NAMES: list[str] = [
    "audio_score",
    "motion_score",
    "scene_score",
    "reaction_score",
    "prosody_excitement",
    "gray_death_ratio",
    "static_lobby_ratio",
    "center_motion_score",
    "ocr_is_highlight_banner",
    "ocr_is_death_screen",
    "ocr_is_non_gameplay",
    "medal_count",
    "telemetry_count",
    "transcript_word_count",
    "duration_s",
    "mood_skill",
    "mood_funny",
    "mood_montage",
    "mood_viral",
    "llm_raw_score",
    "rubric_action_tier",
    "rubric_humor_tier",
    "rubric_clutch_tier",
    "rubric_narrative_completeness",
    "rubric_is_player_dead_or_spectating",
    "rubric_player_is_actor",
]

FEATURE_LABELS: dict[str, str] = {
    "audio_score": "Audio Peak Energy",
    "motion_score": "Gameplay Motion",
    "scene_score": "Scene Cut Activity",
    "reaction_score": "Voice Reaction Signal",
    "prosody_excitement": "Vocal Excitement / Prosody",
    "gray_death_ratio": "Gray Death-Screen Ratio",
    "static_lobby_ratio": "Static Lobby / Menu Ratio",
    "center_motion_score": "Center Gameplay Motion",
    "ocr_is_highlight_banner": "HUD Kill / Highlight Banner",
    "ocr_is_death_screen": "HUD Death / Respawn Screen",
    "ocr_is_non_gameplay": "HUD Lobby / Loading Screen",
    "medal_count": "Medal.tv Bookmarks",
    "telemetry_count": "Game Telemetry Events",
    "transcript_word_count": "Spoken Word Density",
    "duration_s": "Clip Duration",
    "mood_skill": "Skill Mood Score",
    "mood_funny": "Funny Mood Score",
    "mood_montage": "Montage Mood Score",
    "mood_viral": "Viral Mood Score",
    "llm_raw_score": "LLM Raw Composite Score",
    "rubric_action_tier": "Rubric Action Tier",
    "rubric_humor_tier": "Rubric Humor Tier",
    "rubric_clutch_tier": "Rubric Clutch Tier",
    "rubric_narrative_completeness": "Rubric Narrative Completeness",
    "rubric_is_player_dead_or_spectating": "Player Dead / Spectating",
    "rubric_player_is_actor": "Player Is Active Actor",
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return float(val) if isinstance(val, bool) else default
    try:
        f = float(val)
        return f if (f == f and abs(f) != float("inf")) else default
    except (TypeError, ValueError):
        return default


def _unit_score(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(val)
        if f != f or abs(f) == float("inf"):
            return default
        if f > 1.0 and f <= 100.0:
            f /= 100.0
        return max(0.0, min(1.0, f))
    except (TypeError, ValueError):
        return default


def _parse_json_field(val: Any) -> dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            loaded = json.loads(val)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _sigmoid(z: np.ndarray) -> np.ndarray:
    z_clip = np.clip(z, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-z_clip))


def extract_feature_vector(clip: dict[str, Any]) -> tuple[np.ndarray, list[str]]:
    """Extract a deterministic 26-feature vector and feature names from a clip dict or DB row."""
    rationale = _parse_json_field(clip.get("rationale"))
    mood_scores = _parse_json_field(clip.get("mood_scores"))
    visual_state = clip.get("visual_state")
    if not isinstance(visual_state, dict):
        visual_state = rationale.get("visual_state") if isinstance(rationale.get("visual_state"), dict) else {}
    prosody = clip.get("prosody")
    if not isinstance(prosody, dict):
        prosody = rationale.get("prosody") if isinstance(rationale.get("prosody"), dict) else {}
    ocr_flags = clip.get("ocr_flags")
    if not isinstance(ocr_flags, dict):
        ocr_flags = rationale.get("ocr_flags") if isinstance(rationale.get("ocr_flags"), dict) else {}
    rubric = clip.get("rubric_scores")
    if not isinstance(rubric, dict):
        rubric = rationale.get("rubric_scores") if isinstance(rationale.get("rubric_scores"), dict) else {}

    # Signal scores (audio, motion, scene, reaction)
    sig_prof = clip.get("signal_scores") if isinstance(clip.get("signal_scores"), dict) else {}
    raw_signals = clip.get("signals")
    sig_set = (
        {str(s).strip().lower() for s in raw_signals if str(s).strip()}
        if isinstance(raw_signals, (list, tuple))
        else set()
    )
    sig_summary = str(clip.get("signal_summary") or "").lower()

    def _sig_val(name: str, hints: tuple[str, ...], fallback: float = 0.25) -> float:
        for src in (sig_prof.get(name), clip.get(f"{name}_score"), clip.get(f"{name}_strength")):
            u = _unit_score(src)
            if u is not None:
                return u
        if name in sig_set or any(h in sig_summary for h in hints):
            return 0.80
        return fallback

    audio_score = _sig_val("audio", ("audio", "loud", "db"))
    motion_score = _sig_val("motion", ("motion", "action"))
    scene_score = _sig_val("scene", ("scene", "cut"))
    transcript = str(clip.get("transcript") or "").strip()
    words = transcript.split() if transcript else []
    word_count = len(words)
    reaction_fallback = 0.60 if word_count >= 4 else 0.15
    reaction_score = _sig_val("reaction", ("reaction", "whisper"), fallback=reaction_fallback)

    # Prosody
    prosody_excitement = _unit_score(
        prosody.get("excitement_score")
        if "excitement_score" in prosody
        else prosody.get("laughter_prob"),
        default=0.0,
    )
    if prosody_excitement == 0.0 and prosody.get("pitch_iqr_hz"):
        prosody_excitement = min(1.0, _safe_float(prosody.get("pitch_iqr_hz"), 0.0) / 120.0)

    # Visual state
    gray_death_ratio = _safe_float(visual_state.get("gray_death_ratio"), 0.0)
    if visual_state.get("is_death_screen") and gray_death_ratio < 0.5:
        gray_death_ratio = 0.75
    gray_death_ratio = max(0.0, min(1.0, gray_death_ratio))

    static_lobby_ratio = _safe_float(visual_state.get("static_lobby_ratio"), 0.0)
    if visual_state.get("is_static_lobby") and static_lobby_ratio < 0.5:
        static_lobby_ratio = 0.85
    static_lobby_ratio = max(0.0, min(1.0, static_lobby_ratio))

    center_motion_score = max(0.0, min(1.0, _safe_float(visual_state.get("center_motion_score"), motion_score)))

    # OCR flags
    ocr_highlight = 1.0 if bool(ocr_flags.get("is_highlight_banner")) else 0.0
    ocr_death = 1.0 if bool(ocr_flags.get("is_death_screen")) else 0.0
    ocr_non_game = 1.0 if bool(ocr_flags.get("is_non_gameplay")) else 0.0

    # Telemetry & Medal counts
    raw_tel = clip.get("telemetry_events")
    tel_list = raw_tel if isinstance(raw_tel, list) else []
    raw_medal = clip.get("medal_events")
    if not isinstance(raw_medal, list):
        raw_medal = rationale.get("medal_events") if isinstance(rationale.get("medal_events"), list) else []
    medal_from_tel = sum(
        1 for ev in tel_list
        if isinstance(ev, dict) and (
            str(ev.get("source") or "").lower() == "medal"
            or str(ev.get("event_type") or "").lower() == "medal_bookmark"
        )
    )
    medal_count = min(5.0, float(max(len(raw_medal), medal_from_tel)))
    telemetry_count = min(10.0, float(len(tel_list)))

    # Transcript & Duration
    transcript_word_count = math.log1p(float(word_count))
    dur_ms = _safe_float(clip.get("duration_ms"), 0.0)
    if dur_ms <= 0.0:
        s_ms = _safe_float(clip.get("start_time_ms"), 0.0)
        e_ms = _safe_float(clip.get("end_time_ms"), 0.0)
        dur_ms = max(0.0, e_ms - s_ms)
    duration_s = max(1.0, min(120.0, dur_ms / 1000.0 if dur_ms > 0 else 15.0)) / 30.0

    # Mood & LLM raw scores
    m_skill = _unit_score(mood_scores.get("skill"), default=0.5) or 0.5
    m_funny = _unit_score(mood_scores.get("funny"), default=0.5) or 0.5
    m_montage = _unit_score(mood_scores.get("montage"), default=0.5) or 0.5
    m_viral = _unit_score(mood_scores.get("viral"), default=0.5) or 0.5
    llm_raw = _unit_score(clip.get("composite_score"), default=max(m_skill, m_funny, m_montage, m_viral))
    if llm_raw is None:
        llm_raw = 0.5

    # Structured LLM rubric sub-scores (normalized to [0, 1])
    def _tier(key: str, default_tier: float = 1.5) -> float:
        raw = rubric.get(key)
        if raw is None:
            raw = clip.get(key)
        val = _safe_float(raw, default_tier)
        return max(0.0, min(1.0, val / 3.0))

    rubric_action = _tier("action_tier", default_tier=m_skill * 3.0)
    rubric_humor = _tier("humor_tier", default_tier=m_funny * 3.0)
    rubric_clutch = _tier("clutch_tier", default_tier=m_montage * 3.0)
    rubric_narrative = _tier("narrative_completeness", default_tier=1.5)

    raw_dead = rubric.get("is_player_dead_or_spectating")
    if raw_dead is None:
        raw_dead = clip.get("is_player_dead_or_spectating")
    rubric_dead = 1.0 if bool(raw_dead) else (1.0 if (ocr_death > 0.5 or gray_death_ratio >= 0.55) else 0.0)

    raw_actor = rubric.get("player_is_actor")
    if raw_actor is None:
        raw_actor = clip.get("player_is_actor")
    rubric_actor = 1.0 if (True if raw_actor is None else bool(raw_actor)) else 0.0

    vec = np.array([
        audio_score,
        motion_score,
        scene_score,
        reaction_score,
        float(prosody_excitement or 0.0),
        gray_death_ratio,
        static_lobby_ratio,
        center_motion_score,
        ocr_highlight,
        ocr_death,
        ocr_non_game,
        medal_count,
        telemetry_count,
        transcript_word_count,
        duration_s,
        m_skill,
        m_funny,
        m_montage,
        m_viral,
        float(llm_raw),
        rubric_action,
        rubric_humor,
        rubric_clutch,
        rubric_narrative,
        rubric_dead,
        rubric_actor,
    ], dtype=np.float64)

    return vec, list(FEATURE_NAMES)


def _normalize_game_id(game_id: Optional[str]) -> str:
    s = str(game_id or "generic").strip().lower()
    return s if s else "generic"


class PersonalizedClipRanker:
    """Hierarchical L2 Logistic + Pairwise Bradley-Terry Ranker with Platt Calibration.

    Model:
        z(x, g) = (w_global + delta_w[g] / sqrt(N_g))^T x_std + b_global
        P(approve | x, g) = sigmoid(platt_a * z + platt_b)

    Uncertainty:
        Laplace diagonal posterior variance: var(z) = x_std^T diag(sigma_diag) x_std
    """

    def __init__(
        self,
        l2_reg: float = 2.0,
        pairwise_weight: float = 0.65,
        game_l2_reg: float = 4.0,
        max_pairs: int = 2500,
    ) -> None:
        self.l2_reg = float(l2_reg)
        self.pairwise_weight = float(pairwise_weight)
        self.game_l2_reg = float(game_l2_reg)
        self.max_pairs = int(max_pairs)

        self.feature_names: list[str] = list(FEATURE_NAMES)
        self.median_: np.ndarray = np.zeros(len(FEATURE_NAMES), dtype=np.float64)
        self.scale_: np.ndarray = np.ones(len(FEATURE_NAMES), dtype=np.float64)
        self.w_global_: np.ndarray = np.zeros(len(FEATURE_NAMES), dtype=np.float64)
        self.b_global_: float = 0.0
        self.game_deltas_: dict[str, np.ndarray] = {}
        self.game_counts_: dict[str, int] = {}
        self.sigma_diag_: np.ndarray = np.ones(len(FEATURE_NAMES), dtype=np.float64)
        self.platt_a_: float = 1.0
        self.platt_b_: float = 0.0
        self.is_fitted_: bool = False
        self.n_samples_: int = 0

    def _fit_scaler(self, X: np.ndarray) -> np.ndarray:
        med = np.median(X, axis=0)
        q75 = np.percentile(X, 75, axis=0)
        q25 = np.percentile(X, 25, axis=0)
        iqr = q75 - q25
        std = np.std(X, axis=0)
        scale = np.where(iqr > 1e-6, iqr / 1.349, np.where(std > 1e-6, std, 1.0))
        self.median_ = med.astype(np.float64)
        self.scale_ = scale.astype(np.float64)
        return self._transform(X)

    def _transform(self, X: np.ndarray) -> np.ndarray:
        Z = (X - self.median_) / self.scale_
        return np.clip(Z, -5.0, 5.0)

    def _build_pairs(
        self,
        X_std: np.ndarray,
        y: np.ndarray,
        seed: int = 42,
    ) -> np.ndarray:
        pos_idx = np.where(y == 1)[0]
        neg_idx = np.where(y == 0)[0]
        if len(pos_idx) == 0 or len(neg_idx) == 0:
            return np.empty((0, X_std.shape[1]), dtype=np.float64)

        total_pairs = len(pos_idx) * len(neg_idx)
        if total_pairs <= self.max_pairs:
            p_grid, n_grid = np.meshgrid(pos_idx, neg_idx, indexing="ij")
            diffs = X_std[p_grid.ravel()] - X_std[n_grid.ravel()]
            return diffs

        rng = np.random.default_rng(seed)
        p_sel = rng.choice(pos_idx, size=self.max_pairs, replace=True)
        n_sel = rng.choice(neg_idx, size=self.max_pairs, replace=True)
        return X_std[p_sel] - X_std[n_sel]

    def _fit_hybrid_weights(
        self,
        X_std: np.ndarray,
        y: np.ndarray,
        l2_reg: float,
        base_w: Optional[np.ndarray] = None,
        base_b: float = 0.0,
        fit_intercept: bool = True,
    ) -> tuple[np.ndarray, float]:
        """Fit L2-regularized pointwise logistic + pairwise Bradley-Terry objective via L-BFGS-B."""
        n, d = X_std.shape
        diffs = self._build_pairs(X_std, y)
        pw = self.pairwise_weight if len(diffs) > 0 else 0.0
        pt_w = 1.0 - 0.5 * pw

        # Class-balanced pointwise weights so imbalanced approval rates don't collapse
        n_pos = max(1, int(np.sum(y == 1)))
        n_neg = max(1, int(np.sum(y == 0)))
        sample_w = np.where(y == 1, n / (2.0 * n_pos), n / (2.0 * n_neg))

        fixed_logits = (X_std @ base_w + base_b) if base_w is not None else np.zeros(n, dtype=np.float64)
        fixed_diffs = (diffs @ base_w) if (base_w is not None and len(diffs) > 0) else np.zeros(len(diffs), dtype=np.float64)

        def _loss_and_grad(params: np.ndarray) -> tuple[float, np.ndarray]:
            if fit_intercept:
                w = params[:-1]
                b = params[-1]
            else:
                w = params
                b = 0.0

            logits = fixed_logits + X_std @ w + b
            # Numerically stable binary cross-entropy
            pt_loss_vec = np.logaddexp(0.0, logits) - y * logits
            pt_loss = pt_w * float(np.mean(sample_w * pt_loss_vec))
            probs = _sigmoid(logits)
            err = sample_w * (probs - y) / float(n)
            grad_w = pt_w * (X_std.T @ err)
            grad_b = pt_w * float(np.sum(err)) if fit_intercept else 0.0

            bt_loss = 0.0
            if pw > 0.0 and len(diffs) > 0:
                margin = fixed_diffs + diffs @ w
                bt_loss = pw * float(np.mean(np.logaddexp(0.0, -margin)))
                bt_coeff = -pw * _sigmoid(-margin) / float(len(diffs))
                grad_w = grad_w + diffs.T @ bt_coeff

            reg_loss = 0.5 * l2_reg * float(np.dot(w, w)) / max(1.0, float(n))
            grad_w = grad_w + (l2_reg / max(1.0, float(n))) * w

            total_loss = pt_loss + bt_loss + reg_loss
            if fit_intercept:
                return total_loss, np.append(grad_w, grad_b)
            return total_loss, grad_w

        init_dim = d + 1 if fit_intercept else d
        x0 = np.zeros(init_dim, dtype=np.float64)
        res = minimize(_loss_and_grad, x0, jac=True, method="L-BFGS-B", options={"maxiter": 250})
        if fit_intercept:
            return res.x[:-1].astype(np.float64), float(res.x[-1])
        return res.x.astype(np.float64), 0.0

    def _fit_platt_calibration(self, raw_logits: np.ndarray, y: np.ndarray) -> tuple[float, float]:
        """Fit 2-parameter monotonic Platt Sigmoid calibration (a >= 0.05)."""
        if len(raw_logits) < 4 or len(np.unique(y)) < 2:
            return 1.0, 0.0

        # Platt target smoothing to prevent infinite logits on separable small datasets
        n_pos = float(np.sum(y == 1))
        n_neg = float(np.sum(y == 0))
        y_smooth = np.where(y == 1, (n_pos + 1.0) / (n_pos + 2.0), 1.0 / (n_neg + 2.0))

        def _platt_loss(ab: np.ndarray) -> tuple[float, np.ndarray]:
            a, b = ab[0], ab[1]
            z = a * raw_logits + b
            loss = float(np.mean(np.logaddexp(0.0, z) - y_smooth * z))
            # Mild regularization toward (a=1, b=0) for small-N stability
            loss += 0.01 * ((a - 1.0) ** 2 + b ** 2)
            p = _sigmoid(z)
            diff = (p - y_smooth) / float(len(raw_logits))
            ga = float(np.dot(diff, raw_logits)) + 0.02 * (a - 1.0)
            gb = float(np.sum(diff)) + 0.02 * b
            return loss, np.array([ga, gb], dtype=np.float64)

        res = minimize(
            _platt_loss,
            np.array([1.0, 0.0], dtype=np.float64),
            jac=True,
            method="L-BFGS-B",
            bounds=[(0.05, 10.0), (-5.0, 5.0)],
        )
        return float(res.x[0]), float(res.x[1])

    def _effective_weights(self, game_id: Optional[str]) -> np.ndarray:
        gid = _normalize_game_id(game_id)
        if gid in self.game_deltas_ and self.game_counts_.get(gid, 0) > 0:
            n_g = float(self.game_counts_[gid])
            return self.w_global_ + self.game_deltas_[gid] / math.sqrt(n_g)
        return self.w_global_

    def fit(
        self,
        clips: list[dict[str, Any]],
        labels: list[int] | np.ndarray,
        game_ids: Optional[list[str]] = None,
        groups: Optional[list[str]] = None,
    ) -> "PersonalizedClipRanker":
        """Fit global + per-game hierarchical Bradley-Terry ranker and Platt calibration."""
        if not clips:
            raise ValueError("Cannot fit PersonalizedClipRanker on empty clips list")

        X = np.vstack([extract_feature_vector(c)[0] for c in clips])
        y = np.asarray(labels, dtype=np.float64).ravel()
        if len(X) != len(y):
            raise ValueError("clips and labels length mismatch")

        gids = [
            _normalize_game_id(game_ids[i] if game_ids is not None else clips[i].get("game_id"))
            for i in range(len(clips))
        ]
        self.n_samples_ = len(clips)

        if len(np.unique(y)) < 2:
            self._fit_scaler(X)
            self.w_global_ = np.zeros(X.shape[1], dtype=np.float64)
            self.b_global_ = 1.0 if float(np.mean(y)) >= 0.5 else -1.0
            self.game_deltas_ = {}
            self.game_counts_ = {}
            self.sigma_diag_ = np.ones(X.shape[1], dtype=np.float64)
            self.platt_a_, self.platt_b_ = 1.0, 0.0
            self.is_fitted_ = True
            return self

        X_std = self._fit_scaler(X)

        # 1. Fit global hierarchical base weights
        w_global, b_global = self._fit_hybrid_weights(X_std, y, l2_reg=self.l2_reg, fit_intercept=True)
        self.w_global_ = w_global
        self.b_global_ = b_global

        # 2. Fit per-game residuals Δw_game (applied as w_global + Δw_game / sqrt(N_game))
        self.game_deltas_ = {}
        self.game_counts_ = {}
        unique_games = sorted(set(gids))
        for gid in unique_games:
            idx = [i for i, g in enumerate(gids) if g == gid]
            n_g = len(idx)
            if n_g < 4:
                continue
            y_g = y[idx]
            if len(np.unique(y_g)) < 2:
                continue
            X_g = X_std[idx]
            # Fit raw residual r_g so that w_eff = w_global + r_g, then store delta = r_g * sqrt(n_g)
            # so effective_weights computes w_global + delta / sqrt(n_g)
            r_g, _ = self._fit_hybrid_weights(
                X_g,
                y_g,
                l2_reg=self.game_l2_reg * math.sqrt(float(n_g)),
                base_w=w_global,
                base_b=b_global,
                fit_intercept=False,
            )
            self.game_deltas_[gid] = r_g * math.sqrt(float(n_g))
            self.game_counts_[gid] = n_g

        # 3. Compute Laplace diagonal posterior variance Sigma_diag = 1 / (sum p(1-p) x^2 + l2_reg)
        logits_all = np.array([
            float(np.dot(self._effective_weights(gids[i]), X_std[i]) + self.b_global_)
            for i in range(len(clips))
        ], dtype=np.float64)
        probs_all = _sigmoid(logits_all)
        hess_diag = np.sum((probs_all * (1.0 - probs_all))[:, None] * (X_std ** 2), axis=0) + self.l2_reg
        self.sigma_diag_ = 1.0 / np.maximum(hess_diag, 1e-4)

        # 4. Out-of-fold logits for Platt Sigmoid Calibration (prevents calibration overfitting)
        oof_logits = self._compute_oof_logits_for_platt(X_std, y, groups=groups)
        self.platt_a_, self.platt_b_ = self._fit_platt_calibration(oof_logits, y)
        self.is_fitted_ = True
        return self

    def _compute_oof_logits_for_platt(
        self,
        X_std: np.ndarray,
        y: np.ndarray,
        groups: Optional[list[str]] = None,
    ) -> np.ndarray:
        n = len(y)
        if n < 8:
            return X_std @ self.w_global_ + self.b_global_

        from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold

        splits: list[tuple[np.ndarray, np.ndarray]] = []
        if groups is not None and len(set(groups)) >= 3:
            n_splits = min(5, len(set(groups)))
            try:
                sgkf = StratifiedGroupKFold(n_splits=n_splits)
                for tr, va in sgkf.split(X_std, y.astype(int), groups):
                    if len(np.unique(y[tr])) >= 2 and len(va) > 0:
                        splits.append((tr, va))
            except Exception:
                splits = []

        if len(splits) < 2:
            min_class = int(min(np.sum(y == 0), np.sum(y == 1)))
            if min_class >= 2:
                n_splits = min(5, min_class)
                skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
                splits = list(skf.split(X_std, y.astype(int)))

        if len(splits) < 2:
            return X_std @ self.w_global_ + self.b_global_

        oof = np.zeros(n, dtype=np.float64)
        filled = np.zeros(n, dtype=bool)
        for tr, va in splits:
            if len(np.unique(y[tr])) < 2:
                continue
            w_f, b_f = self._fit_hybrid_weights(X_std[tr], y[tr], l2_reg=self.l2_reg, fit_intercept=True)
            oof[va] = X_std[va] @ w_f + b_f
            filled[va] = True

        if not np.all(filled):
            fallback = X_std @ self.w_global_ + self.b_global_
            oof[~filled] = fallback[~filled]
        return oof

    def predict_clip(self, clip: dict[str, Any], game_id: Optional[str] = None) -> dict[str, Any]:
        """Predict calibrated approval probability, uncertainty, and top feature attributions."""
        x_raw, names = extract_feature_vector(clip)
        gid = _normalize_game_id(game_id or clip.get("game_id"))

        if not self.is_fitted_:
            fallback_prob = float(max(0.0, min(1.0, _unit_score(clip.get("composite_score"), 0.5) or 0.5)))
            return {
                "calibrated_score": round(fallback_prob * 100.0, 1),
                "approve_prob": round(fallback_prob, 4),
                "raw_logit": 0.0,
                "uncertainty_score": 1.0,
                "is_borderline": 0.38 <= fallback_prob <= 0.62,
                "feature_attributions": {"positive": [], "negative": []},
                "game_id": gid,
            }

        x_std = self._transform(x_raw[None, :])[0]
        w_eff = self._effective_weights(gid)
        raw_logit = float(np.dot(w_eff, x_std) + self.b_global_)
        cal_logit = self.platt_a_ * raw_logit + self.platt_b_
        approve_prob = float(_sigmoid(np.array([cal_logit]))[0])
        uncertainty = float(np.dot(x_std ** 2, self.sigma_diag_))

        # Per-feature contributions w_k * x_k
        contribs = w_eff * x_std
        pos_items: list[dict[str, Any]] = []
        neg_items: list[dict[str, Any]] = []
        for idx, (fname, c_val, r_val) in enumerate(zip(names, contribs, x_raw)):
            entry = {
                "feature": fname,
                "label": FEATURE_LABELS.get(fname, fname),
                "contribution": round(float(c_val), 4),
                "raw_value": round(float(r_val), 4),
            }
            if c_val > 1e-4:
                pos_items.append(entry)
            elif c_val < -1e-4:
                neg_items.append(entry)

        pos_items.sort(key=lambda d: d["contribution"], reverse=True)
        neg_items.sort(key=lambda d: d["contribution"])

        return {
            "calibrated_score": round(approve_prob * 100.0, 1),
            "approve_prob": round(approve_prob, 4),
            "raw_logit": round(raw_logit, 4),
            "uncertainty_score": round(uncertainty, 4),
            "is_borderline": 0.38 <= approve_prob <= 0.62,
            "feature_attributions": {
                "positive": pos_items[:4],
                "negative": neg_items[:4],
            },
            "game_id": gid,
        }

    def predict_proba(self, clips: list[dict[str, Any]], game_ids: Optional[list[str]] = None) -> np.ndarray:
        probs = [
            self.predict_clip(c, game_id=(game_ids[i] if game_ids is not None else None))["approve_prob"]
            for i, c in enumerate(clips)
        ]
        return np.asarray(probs, dtype=np.float64)

    def to_dict(self) -> dict[str, Any]:
        """Serialize ranker state to JSON-compatible dict for SQLite persistence."""
        return {
            "version": 1,
            "l2_reg": self.l2_reg,
            "pairwise_weight": self.pairwise_weight,
            "game_l2_reg": self.game_l2_reg,
            "max_pairs": self.max_pairs,
            "feature_names": list(self.feature_names),
            "median": [round(float(v), 6) for v in self.median_],
            "scale": [round(float(v), 6) for v in self.scale_],
            "w_global": [round(float(v), 6) for v in self.w_global_],
            "b_global": round(float(self.b_global_), 6),
            "game_deltas": {
                gid: [round(float(v), 6) for v in vec]
                for gid, vec in self.game_deltas_.items()
            },
            "game_counts": {gid: int(cnt) for gid, cnt in self.game_counts_.items()},
            "sigma_diag": [round(float(v), 6) for v in self.sigma_diag_],
            "platt_a": round(float(self.platt_a_), 6),
            "platt_b": round(float(self.platt_b_), 6),
            "is_fitted": bool(self.is_fitted_),
            "n_samples": int(self.n_samples_),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PersonalizedClipRanker":
        """Restore ranker state from serialized dict."""
        obj = cls(
            l2_reg=float(data.get("l2_reg", 2.0)),
            pairwise_weight=float(data.get("pairwise_weight", 0.65)),
            game_l2_reg=float(data.get("game_l2_reg", 4.0)),
            max_pairs=int(data.get("max_pairs", 2500)),
        )
        obj.feature_names = list(data.get("feature_names") or FEATURE_NAMES)
        d = len(obj.feature_names)
        obj.median_ = np.asarray(data.get("median") or np.zeros(d), dtype=np.float64)
        obj.scale_ = np.asarray(data.get("scale") or np.ones(d), dtype=np.float64)
        obj.w_global_ = np.asarray(data.get("w_global") or np.zeros(d), dtype=np.float64)
        obj.b_global_ = float(data.get("b_global", 0.0))
        raw_deltas = data.get("game_deltas") or {}
        obj.game_deltas_ = {
            str(gid): np.asarray(vec, dtype=np.float64)
            for gid, vec in raw_deltas.items()
        }
        raw_counts = data.get("game_counts") or {}
        obj.game_counts_ = {str(gid): int(cnt) for gid, cnt in raw_counts.items()}
        obj.sigma_diag_ = np.asarray(data.get("sigma_diag") or np.ones(d), dtype=np.float64)
        obj.platt_a_ = float(data.get("platt_a", 1.0))
        obj.platt_b_ = float(data.get("platt_b", 0.0))
        obj.is_fitted_ = bool(data.get("is_fitted", False))
        obj.n_samples_ = int(data.get("n_samples", 0))
        return obj
