from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

DATA_DIR = Path(__file__).resolve().parent / "data"

# Clean feature set: Margin/Time physics + Pre-game Elo + Team Exp + Momentum
FINAL_FEATURES = [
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


def main() -> None:
    df = pd.read_parquet(DATA_DIR / "wp_snapshots_5s.parquet")
    train = df[df["season"] <= 2022]
    y_train = train["home_won"].values.astype(float)

    scaler = StandardScaler()
    X_tr = scaler.fit_transform(train[FINAL_FEATURES])

    model = LogisticRegression(C=1.0, max_iter=400, solver="lbfgs")
    model.fit(X_tr, y_train)

    std_weights = dict(zip(FINAL_FEATURES, model.coef_[0]))
    sorted_weights = sorted(std_weights.items(), key=lambda x: -abs(x[1]))

    print("=== Feature Importance (Standardized Weight per 1 SD) ===")
    for feat, w in sorted_weights:
        print(f"  {feat:<28} {w:+.4f}")

    raw_coefs = model.coef_[0] / scaler.scale_
    raw_intercept = float(model.intercept_[0] - np.sum(raw_coefs * scaler.mean_))

    formula_export = {
        "formula_type": "logistic_sigmoid",
        "intercept": round(raw_intercept, 5),
        "coefficients": {f: round(float(c), 6) for f, c in zip(FINAL_FEATURES, raw_coefs)},
        "feature_means": {f: round(float(m), 4) for f, m in zip(FINAL_FEATURES, scaler.mean_)},
        "feature_stds": {f: round(float(s), 4) for f, s in zip(FINAL_FEATURES, scaler.scale_)},
    }

    print("\n=== Unscaled Raw Formula (Direct Evaluation) ===")
    print(f"z = {raw_intercept:+.5f}")
    for f, c in formula_export["coefficients"].items():
        print(f"    {c:+.6f} * {f}")
    print("\nP(Home Win) = 1.0 / (1.0 + exp(-z))")

    out_file = DATA_DIR / "wp_formula.json"
    out_file.write_text(json.dumps(formula_export, indent=2), encoding="utf-8")
    print(f"\nSaved formula to {out_file}")

    # Test on a real 2026 thriller / comeback: Opening Round (Sydney vs Carlton)
    # Match ID: 101620260305 (or CD_M20260140001)
    syd_carl = df[df["match_id"].astype(str).str.contains("20260305") | (df["match_id"] == "CD_M20260140001")].copy()
    if not syd_carl.empty:
        syd_carl = syd_carl.sort_values(["quarter", "q_secs"])
        X_sc = scaler.transform(syd_carl[FINAL_FEATURES])
        syd_carl["wp_home"] = model.predict_proba(X_sc)[:, 1]

        print("\n=== Real Test: Sydney vs Carlton (2026 Opening Round, Sydney won 132-69) ===")
        milestones = [
            ("Kickoff (0-0)", syd_carl.iloc[0]),
            ("Q1 Carlton leading by 12", syd_carl[(syd_carl["quarter"] == 1) & (syd_carl["margin"] == -12)].iloc[0] if len(syd_carl[(syd_carl["quarter"] == 1) & (syd_carl["margin"] == -12)]) else syd_carl[syd_carl["quarter"] == 1].iloc[-1]),
            ("Halftime (Carlton led by 10)", syd_carl[syd_carl["quarter"] == 2].iloc[-1]),
            ("Mid Q3 (Sydney takes lead +1)", syd_carl[(syd_carl["quarter"] == 3) & (syd_carl["margin"] == 1)].iloc[0] if len(syd_carl[(syd_carl["quarter"] == 3) & (syd_carl["margin"] == 1)]) else syd_carl[syd_carl["quarter"] == 3].iloc[0]),
            ("3/4 Time (Sydney up by 39)", syd_carl[syd_carl["quarter"] == 3].iloc[-1]),
            ("Final Siren (Sydney won by 63)", syd_carl.iloc[-1]),
        ]
        for name, r in milestones:
            print(f"  {name:<34} | Margin: {r.margin:+3d} | WP Sydney: {r.wp_home*100:5.1f}%")


if __name__ == "__main__":
    main()