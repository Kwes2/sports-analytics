from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import log_loss, brier_score_loss

DATA_FILE = Path("/home/kaiden/sports-analytics/afl/test/data/wp_snapshots_5s_full_pbp.parquet")

BASELINE_FEATURES = [
    "margin_scaled",
    "margin",
    "pts_elo_edge_decayed",
    "spd_elo_edge_decayed",
    "ctr_elo_edge_decayed",
    "frac_remaining",
    "last_scorer",
    "momentum_5m",
    "momentum_10m",
    "exp_games_diff",
    "total_pts",
    "is_2020",
]

LINEAR_PBP_FEATURES = BASELINE_FEATURES + [
    "f50_freshness",
    "f50_diff_3m",
    "f50_diff_5m",
    "poss_streak_secs",
    "clr_diff_3m",
]

LEVERAGE_PBP_FEATURES = BASELINE_FEATURES + [
    "f50_freshness",
    "f50_diff_5m",
    "poss_streak_secs",
    "lev_x_f50_freshness",
    "lev_x_f50_diff_3m",
    "lev_x_poss_streak",
    "lev_x_clr_diff_3m",
]


def compute_baseline_leverage(df: pd.DataFrame, lr_model: LogisticRegression, scaler: StandardScaler) -> np.ndarray:
    """Computes Goal Leverage = 0.5 * (P(margin+6) - P(margin-6)) using the baseline model."""
    # Find indices of margin and margin_scaled
    idx_m = BASELINE_FEATURES.index("margin")
    idx_ms = BASELINE_FEATURES.index("margin_scaled")

    X_base = df[BASELINE_FEATURES].values.astype(np.float64)
    inv_sqrt_rem = 1.0 / np.sqrt(df["est_remaining"].values.astype(np.float64) + 60.0)

    # +6 points
    X_plus = X_base.copy()
    X_plus[:, idx_m] += 6.0
    X_plus[:, idx_ms] += 6.0 * inv_sqrt_rem
    p_plus = lr_model.predict_proba(scaler.transform(X_plus))[:, 1]

    # -6 points
    X_minus = X_base.copy()
    X_minus[:, idx_m] -= 6.0
    X_minus[:, idx_ms] -= 6.0 * inv_sqrt_rem
    p_minus = lr_model.predict_proba(scaler.transform(X_minus))[:, 1]

    return (0.5 * (p_plus - p_minus)).astype(np.float32)


def eval_lr(name: str, features: list[str], train_df: pd.DataFrame, test_df: pd.DataFrame, q4_mask: np.ndarray, high_lev_mask: np.ndarray):
    y_tr = train_df["home_won"].values.astype(np.int8)
    y_te = test_df["home_won"].values.astype(np.int8)

    scaler = StandardScaler()
    X_tr = scaler.fit_transform(train_df[features])
    X_te = scaler.transform(test_df[features])

    model = LogisticRegression(max_iter=400, solver="lbfgs")
    model.fit(X_tr, y_tr)
    preds = model.predict_proba(X_te)[:, 1]

    ll_all = log_loss(y_te, preds)
    ll_q4 = log_loss(y_te[q4_mask], preds[q4_mask])
    ll_hl = log_loss(y_te[high_lev_mask], preds[high_lev_mask])

    print(f"\n==================== {name} ====================")
    print(f"  All 2024–2026 ({len(y_te):,} ticks):           Log Loss = {ll_all:.6f}")
    print(f"  Q4 Close (|margin| <= 18, {q4_mask.sum():,} ticks): Log Loss = {ll_q4:.6f}")
    print(f"  High Leverage (GoalLev >= 0.12, {high_lev_mask.sum():,} ticks): Log Loss = {ll_hl:.6f}")

    # Show weights for PBP / Leverage terms
    pbp_w = [(f, w) for f, w in zip(features, model.coef_[0]) if f not in BASELINE_FEATURES or f in ("last_scorer", "momentum_5m")]
    for f, w in sorted(pbp_w, key=lambda x: -abs(x[1])):
        print(f"    {f:<24}: {w:+.5f}")

    return model, scaler, preds, ll_all, ll_q4, ll_hl


def main() -> None:
    print(f"Loading {DATA_FILE}...")
    df = pd.read_parquet(DATA_FILE)

    train_mask = (df["season"] <= 2023).values
    test_mask = (df["season"] >= 2024).values

    # 1. Fit Baseline Model first to get clean out-of-sample Goal Leverage
    scaler_b = StandardScaler()
    X_tr_b = scaler_b.fit_transform(df.loc[train_mask, BASELINE_FEATURES])
    lr_b = LogisticRegression(max_iter=400, solver="lbfgs")
    lr_b.fit(X_tr_b, df.loc[train_mask, "home_won"].values.astype(np.int8))

    print("Computing instantaneous Goal Leverage across 3.07M ticks...")
    goal_lev = compute_baseline_leverage(df, lr_b, scaler_b)
    df["goal_lev"] = goal_lev

    # Create Leverage x Play-by-Play interaction features
    df["lev_x_f50_freshness"] = df["goal_lev"] * df["f50_freshness"]
    df["lev_x_f50_diff_3m"] = df["goal_lev"] * df["f50_diff_3m"]
    df["lev_x_poss_streak"] = df["goal_lev"] * df["poss_streak_secs"]
    df["lev_x_clr_diff_3m"] = df["goal_lev"] * df["clr_diff_3m"]

    train_df = df[train_mask].copy()
    test_df = df[test_mask].copy()

    q4_close_mask = ((test_df["quarter"] == 4) & (test_df["margin"].abs() <= 18)).values
    high_lev_mask = (test_df["goal_lev"] >= 0.12).values

    _, _, p_base, ll_b_all, ll_b_q4, ll_b_hl = eval_lr(
        "MODEL A: BASELINE (Score + Clock + Elo)", BASELINE_FEATURES, train_df, test_df, q4_close_mask, high_lev_mask
    )
    _, _, p_lin, ll_l_all, ll_l_q4, ll_l_hl = eval_lr(
        "MODEL B: LINEAR PBP (No Leverage Interaction)", LINEAR_PBP_FEATURES, train_df, test_df, q4_close_mask, high_lev_mask
    )
    _, _, p_lev, ll_v_all, ll_v_q4, ll_v_hl = eval_lr(
        "MODEL C: LEVERAGE-INTERACTED PBP", LEVERAGE_PBP_FEATURES, train_df, test_df, q4_close_mask, high_lev_mask
    )

    print("\n==================== FINAL VERDICT (vs Baseline) ====================")
    print(f"Model B (Linear PBP):     All {ll_l_all - ll_b_all:+.6f} | Q4 Close {ll_l_q4 - ll_b_q4:+.6f} | High Lev {ll_l_hl - ll_b_hl:+.6f}")
    print(f"Model C (Leverage x PBP): All {ll_v_all - ll_b_all:+.6f} | Q4 Close {ll_v_q4 - ll_b_q4:+.6f} | High Lev {ll_v_hl - ll_b_hl:+.6f}")


if __name__ == "__main__":
    main()