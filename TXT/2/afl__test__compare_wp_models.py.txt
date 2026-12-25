from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import log_loss, brier_score_loss

DATA_FILE = Path("/home/kaiden/sports-analytics/afl/test/data/wp_snapshots_5s_territory.parquet")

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

TERRITORY_FEATURES = BASELINE_FEATURES + [
    "f50_freshness",
    "f50_diff_3m",
    "f50_diff_5m",
    "r50_diff_3m",
]


def evaluate_model(name: str, features: list[str], train_df: pd.DataFrame, test_df: pd.DataFrame):
    y_train = train_df["home_won"].values.astype(float)
    y_test = test_df["home_won"].values.astype(float)

    scaler = StandardScaler()
    X_tr = scaler.fit_transform(train_df[features])
    X_te = scaler.transform(test_df[features])

    model = LogisticRegression(C=1.0, max_iter=400, solver="lbfgs")
    model.fit(X_tr, y_train)

    preds_te = model.predict_proba(X_te)[:, 1]
    ll_all = log_loss(y_test, preds_te)
    bs_all = brier_score_loss(y_test, preds_te)

    # Filter specifically for Close Games in Q4 (where territory should shine most!)
    q4_close = (test_df["quarter"] == 4) & (test_df["margin"].abs() <= 18)
    ll_q4_close = log_loss(y_test[q4_close], preds_te[q4_close])
    bs_q4_close = brier_score_loss(y_test[q4_close], preds_te[q4_close])

    # Also evaluate Q2-Q4 overall (excluding minute 0 pre-game ties)
    live_mask = test_df["est_remaining"] < 6900
    ll_live = log_loss(y_test[live_mask], preds_te[live_mask])

    print(f"\n==================== {name} ====================")
    print(f"All Out-of-Sample (2024-2026, {len(y_test):,} ticks):")
    print(f"  Log Loss:    {ll_all:.6f}")
    print(f"  Brier Score: {bs_all:.6f}")
    print(f"Q4 Close Games (|margin| <= 18, {q4_close.sum():,} ticks):")
    print(f"  Log Loss:    {ll_q4_close:.6f}")
    print(f"  Brier Score: {bs_q4_close:.6f}")

    # Show feature weights
    print("\nFeature Weights (Standardized):")
    weights = sorted(zip(features, model.coef_[0]), key=lambda x: -abs(x[1]))
    for feat, w in weights:
        if feat in ("f50_freshness", "f50_diff_3m", "f50_diff_5m", "r50_diff_3m", "margin_scaled", "last_scorer", "momentum_5m"):
            print(f"  {feat:<24}: {w:+.5f}")

    return preds_te, model, scaler


def main() -> None:
    print(f"Loading {DATA_FILE}...")
    df = pd.read_parquet(DATA_FILE)

    train_df = df[df["season"] <= 2023].copy()
    test_df = df[df["season"] >= 2024].copy()

    print(f"Train Set: 2017–2023 ({train_df['match_id'].nunique():,} matches, {len(train_df):,} ticks)")
    print(f"Test Set:  2024–2026 ({test_df['match_id'].nunique():,} matches, {len(test_df):,} ticks)")

    preds_base, m_base, sc_base = evaluate_model("MODEL A: BASELINE (Score + Clock + Elo)", BASELINE_FEATURES, train_df, test_df)
    preds_terr, m_terr, sc_terr = evaluate_model("MODEL B: TERRITORY (+ I50 / R50 Signals)", TERRITORY_FEATURES, train_df, test_df)

    # Check delta
    y_test = test_df["home_won"].values.astype(float)
    q4_close = (test_df["quarter"] == 4) & (test_df["margin"].abs() <= 18)

    delta_ll_all = log_loss(y_test, preds_terr) - log_loss(y_test, preds_base)
    delta_ll_q4 = log_loss(y_test[q4_close], preds_terr[q4_close]) - log_loss(y_test[q4_close], preds_base[q4_close])

    print("\n==================== HEAD-TO-HEAD VERDICT ====================")
    print(f"Overall Log Loss Change:  {delta_ll_all:+.6f} ({'BETTER' if delta_ll_all < 0 else 'WORSE'})")
    print(f"Q4 Close Log Loss Change: {delta_ll_q4:+.6f} ({'BETTER' if delta_ll_q4 < 0 else 'WORSE'})")

    # Find the single snapshot where Territory disagreed most with Baseline in Q4
    test_df["p_base"] = preds_base
    test_df["p_terr"] = preds_terr
    test_df["p_diff"] = (test_df["p_terr"] - test_df["p_base"]).abs()
    
    top_disagreement = test_df[q4_close].sort_values("p_diff", ascending=False).head(3)
    print("\n=== Top 3 Biggest Q4 Close-Game Disagreements ===")
    for row in top_disagreement.itertuples():
        print(f"  Match {row.match_id} ({row.season}) Q4 {row.q_secs:.0f}s | Margin: {row.margin:+d} | "
              f"F50_3m: {row.f50_diff_3m:+d} | Fresh: {row.f50_freshness:+.2f} | "
              f"Base: {row.p_base*100:.1f}% -> Terr: {row.p_terr*100:.1f}% | Winner: {'Home' if row.home_won==1 else 'Away'}")


if __name__ == "__main__":
    main()