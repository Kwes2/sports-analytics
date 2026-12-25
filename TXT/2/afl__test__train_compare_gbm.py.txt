from pathlib import Path
import time
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import log_loss, brier_score_loss
from sklearn.inspection import permutation_importance

DATA_FILE = Path("/home/kaiden/sports-analytics/afl/test/data/wp_snapshots_5s_full_pbp.parquet")

BASELINE_FEATURES = [
    "margin_scaled",
    "margin",
    "est_remaining",
    "frac_remaining",
    "pts_elo_edge_decayed",
    "spd_elo_edge_decayed",
    "ctr_elo_edge_decayed",
    "last_scorer",
    "momentum_5m",
    "momentum_10m",
    "exp_games_diff",
    "total_pts",
    "is_2020",
]

PBP_FEATURES = [
    "disp_diff_2m",
    "disp_diff_5m",
    "eff_disp_diff_3m",
    "mark_diff_3m",
    "cp_diff_3m",
    "clr_diff_3m",
    "f50_diff_3m",
    "f50_diff_5m",
    "to_diff_3m",
    "tackle_diff_3m",
    "rank_diff_2m",
    "rank_diff_5m",
    "cum_clr_diff",
    "cum_f50_diff",
    "cum_eff_disp_diff",
    "poss_streak_secs",
    "f50_freshness",
]

FULL_FEATURES = BASELINE_FEATURES + PBP_FEATURES


def report_metrics(name: str, y_true: np.ndarray, preds: np.ndarray, q4_mask: np.ndarray):
    ll_all = log_loss(y_true, preds)
    bs_all = brier_score_loss(y_true, preds)
    ll_q4 = log_loss(y_true[q4_mask], preds[q4_mask])
    bs_q4 = brier_score_loss(y_true[q4_mask], preds[q4_mask])

    print(f"\n==================== {name} ====================")
    print(f"  All 2024–2026 ({len(y_true):,} ticks):")
    print(f"    Log Loss:    {ll_all:.6f}")
    print(f"    Brier Score: {bs_all:.6f}")
    print(f"  Q4 Close Games (|margin| <= 18, {q4_mask.sum():,} ticks):")
    print(f"    Log Loss:    {ll_q4:.6f}")
    print(f"    Brier Score: {bs_q4:.6f}")
    return ll_all, ll_q4


def main() -> None:
    print(f"Loading {DATA_FILE}...")
    df = pd.read_parquet(DATA_FILE)

    train_df = df[df["season"] <= 2023].copy()
    test_df = df[df["season"] >= 2024].copy()

    y_train = train_df["home_won"].values.astype(np.int8)
    y_test = test_df["home_won"].values.astype(np.int8)
    q4_close_mask = ((test_df["quarter"] == 4) & (test_df["margin"].abs() <= 18)).values

    print(f"Train: 2017–2023 ({len(train_df):,} rows) | Test: 2024–2026 ({len(test_df):,} rows)")

    # 1. Baseline Logistic Regression
    t0 = time.time()
    scaler = StandardScaler()
    X_tr_lr = scaler.fit_transform(train_df[BASELINE_FEATURES])
    X_te_lr = scaler.transform(test_df[BASELINE_FEATURES])
    lr = LogisticRegression(max_iter=300)
    lr.fit(X_tr_lr, y_train)
    preds_lr = lr.predict_proba(X_te_lr)[:, 1]
    ll_lr_all, ll_lr_q4 = report_metrics("1. BASELINE LOGISTIC REGRESSION", y_test, preds_lr, q4_close_mask)
    print(f"  (Trained in {time.time() - t0:.1f}s)")

    # 2. Score-Only Gradient Boosted Tree
    t0 = time.time()
    gbm_base = HistGradientBoostingClassifier(
        max_iter=150,
        learning_rate=0.06,
        max_leaf_nodes=31,
        min_samples_leaf=500,
        l2_regularization=5.0,
        random_state=42
    )
    gbm_base.fit(train_df[BASELINE_FEATURES], y_train)
    preds_gbm_base = gbm_base.predict_proba(test_df[BASELINE_FEATURES])[:, 1]
    ll_gb_all, ll_gb_q4 = report_metrics("2. SCORE-ONLY BOOSTED TREE (HistGBM)", y_test, preds_gbm_base, q4_close_mask)
    print(f"  (Trained in {time.time() - t0:.1f}s)")

    # 3. Full Play-by-Play Gradient Boosted Tree
    t0 = time.time()
    gbm_full = HistGradientBoostingClassifier(
        max_iter=150,
        learning_rate=0.06,
        max_leaf_nodes=31,
        min_samples_leaf=500,
        l2_regularization=5.0,
        random_state=42
    )
    gbm_full.fit(train_df[FULL_FEATURES], y_train)
    preds_gbm_full = gbm_full.predict_proba(test_df[FULL_FEATURES])[:, 1]
    ll_gf_all, ll_gf_q4 = report_metrics("3. FULL PLAY-BY-PLAY BOOSTED TREE (HistGBM)", y_test, preds_gbm_full, q4_close_mask)
    print(f"  (Trained in {time.time() - t0:.1f}s)")

    print("\n==================== SUMMARY COMPARISON ====================")
    print(f"Architecture Gain (Score GBM vs Logistic):      All: {ll_gb_all - ll_lr_all:+.6f} | Q4 Close: {ll_gb_q4 - ll_lr_q4:+.6f}")
    print(f"Play-by-Play Gain (Full GBM vs Score GBM):      All: {ll_gf_all - ll_gb_all:+.6f} | Q4 Close: {ll_gf_q4 - ll_gb_q4:+.6f}")
    print(f"Total Combined Gain (Full GBM vs Logistic):     All: {ll_gf_all - ll_lr_all:+.6f} | Q4 Close: {ll_gf_q4 - ll_lr_q4:+.6f}")

    # Permutation importance on a 40k random subset of Q4 close games to see what actually drives predictions!
    print("\nComputing Play-by-Play Feature Importance on Q4 Close Games...")
    q4_df = test_df[q4_close_mask].sample(n=min(40000, q4_close_mask.sum()), random_state=42)
    perm = permutation_importance(
        gbm_full, q4_df[FULL_FEATURES], q4_df["home_won"].values.astype(np.int8),
        scoring="neg_log_loss", n_repeats=3, random_state=42, n_jobs=-1
    )

    imp_list = sorted(zip(FULL_FEATURES, perm.importances_mean), key=lambda x: -x[1])
    print("\n=== Top 15 Most Important Features in Q4 Close Games ===")
    for feat, imp in imp_list[:15]:
        tag = "[PBP]" if feat in PBP_FEATURES else "[BASE]"
        print(f"  {tag} {feat:<25}: {imp:+.6f}")


if __name__ == "__main__":
    main()