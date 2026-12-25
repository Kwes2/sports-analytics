from __future__ import annotations

import json
import math
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"

START_YEAR = 2012
TRAIN_END_YEAR = 2023  # Train: 2013–2023 | Test OOS: 2024–2026

TEAM_STATE = {
    "Adelaide Crows": "SA", "Port Adelaide": "SA",
    "Brisbane Lions": "QLD", "Gold Coast SUNS": "QLD",
    "Fremantle": "WA", "West Coast Eagles": "WA",
    "GWS GIANTS": "NSW", "Sydney Swans": "NSW",
    "Carlton": "VIC", "Collingwood": "VIC", "Essendon": "VIC",
    "Geelong Cats": "VIC", "Hawthorn": "VIC", "Melbourne": "VIC",
    "North Melbourne": "VIC", "Richmond": "VIC", "St Kilda": "VIC",
    "Western Bulldogs": "VIC",
}

VENUE_RULES = [
    ("m.c.g", "VIC"), ("mcg", "VIC"), ("melbourne cricket", "VIC"),
    ("marvel", "VIC"), ("etihad", "VIC"), ("docklands", "VIC"),
    ("gmhba", "VIC"), ("simonds", "VIC"), ("kardinia", "VIC"), ("skilled", "VIC"),
    ("mars stadium", "VIC"), ("eureka", "VIC"), ("ikon", "VIC"), ("princes park", "VIC"),
    ("whitten", "VIC"), ("punt road", "VIC"), ("victoria park", "VIC"),
    ("optus", "WA"), ("perth stadium", "WA"), ("domain", "WA"),
    ("patersons", "WA"), ("subiaco", "WA"), ("hands oval", "WA"),
    ("adelaide oval", "SA"), ("aami", "SA"), ("football park", "SA"),
    ("norwood", "SA"), ("mount barker", "SA"), ("summit sport", "SA"),
    ("adelaide hills", "SA"), ("barossa", "SA"),
    ("s.c.g", "NSW"), ("scg", "NSW"), ("sydney cricket", "NSW"),
    ("engie", "NSW"), ("giants", "NSW"), ("spotless", "NSW"), ("showground", "NSW"),
    ("anz stadium", "NSW"), ("accor", "NSW"), ("stadium australia", "NSW"),
    ("blacktown", "NSW"), ("coffs harbour", "NSW"), ("north sydney", "NSW"), ("henson", "NSW"),
    ("gabba", "QLD"), ("brisbane cricket", "QLD"),
    ("people first", "QLD"), ("heritage bank", "QLD"), ("metricon", "QLD"), ("carrara", "QLD"),
    ("cazaly", "QLD"), ("riverway", "QLD"), ("brighton homes", "QLD"), ("springfield", "QLD"),
    ("blundstone", "TAS"), ("bellerive", "TAS"), ("ninja", "TAS"),
    ("utas", "TAS"), ("university of tasmania", "TAS"), ("aurora", "TAS"), ("york park", "TAS"),
    ("manuka", "ACT"), ("unsw canberra", "ACT"), ("startrack", "ACT"),
    ("tio stadium", "NT"), ("marrara", "NT"), ("traeger", "NT"),
    ("jiangwan", "INTL"), ("shanghai", "INTL"), ("westpac", "INTL"), ("sky stadium", "INTL"), ("wellington", "INTL"),
]


def get_venue_state(venue_name: str) -> str:
    v = str(venue_name or "").strip().lower()
    for substr, st in VENUE_RULES:
        if substr in v:
            return st
    return "UNKNOWN"


def pos_group(pos: str) -> str:
    p = str(pos or "").upper()
    if "RUCK" in p:
        return "RUCK"
    if "DEFENDER" in p:
        return "DEFENDER"
    if "FORWARD" in p and "MIDFIELDER" not in p:
        return "FORWARD"
    if "MIDFIELDER" in p:
        return "MIDFIELDER"
    return "OTHER"


def eval_metrics(name: str, y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    mae = float(mean_absolute_error(y_true, y_pred))
    rmse = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    r2 = float(r2_score(y_true, y_pred))
    bias = float(np.mean(y_pred - y_true))
    corr = float(np.corrcoef(y_true, y_pred)[0, 1])
    return {
        "Model": name,
        "MAE": round(mae, 4),
        "RMSE": round(rmse, 4),
        "R2": round(r2, 4),
        "Corr_r": round(corr, 4),
        "Bias": round(bias, 4),
    }


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text(encoding="utf-8"))
    players = json.loads((WEB_DIR / "players.json").read_text(encoding="utf-8"))
    fields = meta["row_fields"]
    tog_i = fields.index("tog")
    disp_i = fields.index("disp")

    seasons = [y for y in meta["seasons"] if y >= START_YEAR]

    # =========================================================================
    # PASS 1: Chronological Pre-Game Elo + Team Rest Days
    # =========================================================================
    elo = defaultdict(lambda: 1500.0)
    match_ctx: dict[tuple[int, int], dict] = {}

    for yr in seasons:
        matches_path = WEB_DIR / f"matches_{yr}.json"
        if not matches_path.exists():
            continue
        matches = json.loads(matches_path.read_text(encoding="utf-8"))

        if yr > seasons[0]:
            for t in list(elo.keys()):
                elo[t] = 0.80 * elo[t] + 0.20 * 1500.0

        last_team_date: dict[int, date] = {}
        indexed = sorted(enumerate(matches), key=lambda x: (x[1][1], x[0]))

        for m_idx, m in indexed:
            dt = date.fromisoformat(m[1])
            v_idx, ht, at = m[4], m[5], m[6]
            hs, aws = m[9], m[12]

            h_rest = (dt - last_team_date[ht]).days if ht in last_team_date else None
            a_rest = (dt - last_team_date[at]).days if at in last_team_date else None
            last_team_date[ht] = dt
            last_team_date[at] = dt

            ht_name = meta["teams"][ht] if ht >= 0 else ""
            at_name = meta["teams"][at] if at >= 0 else ""
            v_name = meta["venues"][v_idx] if v_idx >= 0 else ""
            v_st = get_venue_state(v_name)
            h_in = (TEAM_STATE.get(ht_name) == v_st) and (v_st != "UNKNOWN")
            a_in = (TEAM_STATE.get(at_name) == v_st) and (v_st != "UNKNOWN")

            hga = 35.0 if (h_in and not a_in) else (0.0 if (not h_in and a_in) else 15.0)
            h_elo, a_elo = elo[ht], elo[at]
            exp_h = 1.0 / (1.0 + 10.0 ** ((a_elo - (h_elo + hga)) / 400.0))

            match_ctx[(yr, m_idx)] = {
                "exp_home_wp": exp_h,
                "h_rest": h_rest,
                "a_rest": a_rest,
            }

            if hs is not None and aws is not None:
                margin = float(hs - aws)
                act_h = 1.0 if margin > 0 else (0.0 if margin < 0 else 0.5)
                mov = math.log(abs(margin) + 1.0) * (2.2 / ((abs(h_elo - a_elo) * 0.002) + 2.2))
                k = 24.0 * max(0.6, min(2.5, mov))
                delta = k * (act_h - exp_h)
                elo[ht] += delta
                elo[at] -= delta

    # =========================================================================
    # PASS 2: Chronological Player Rolling Averages (Carry Across Seasons)
    # =========================================================================
    all_raw_rows = []
    for yr in seasons:
        stats_path = WEB_DIR / f"stats_{yr}.json"
        if not stats_path.exists():
            continue
        stats = json.loads(stats_path.read_text(encoding="utf-8"))
        for r in stats:
            tog = r[tog_i]
            disp = r[disp_i]
            if tog is None or tog <= 0 or disp is None:
                continue
            all_raw_rows.append((yr, r[2], r[1], r[0], int(r[6]), float(disp), float(tog)))

    # Sort strictly chronologically across all years
    all_raw_rows.sort(key=lambda x: (x[1], x[2], x[3]))

    p_hist: dict[int, deque[float]] = defaultdict(lambda: deque(maxlen=15))
    dataset = []

    for yr, d_str, m_idx, p_idx, is_home, disp, tog in all_raw_rows:
        hist = p_hist[p_idx]
        if len(hist) >= 5:
            ctx = match_ctx.get((yr, m_idx))
            if ctx:
                h_list = list(hist)
                roll5 = float(np.mean(h_list[-5:]))
                roll15 = float(np.mean(h_list))

                t_rest = ctx["h_rest"] if is_home == 1 else ctx["a_rest"]
                # Clean rest encoding: normal turnaround (5..10d centered at 7), plus Post-Bye flag (11..17d)
                if t_rest is None or t_rest > 17:
                    rest_days = 7.0
                    is_bye = 0
                elif 11 <= t_rest <= 17:
                    rest_days = 7.0
                    is_bye = 1
                else:
                    rest_days = float(max(5, min(10, t_rest)))
                    is_bye = 0

                exp_wp = ctx["exp_home_wp"] if is_home == 1 else (1.0 - ctx["exp_home_wp"])

                dataset.append({
                    "season": yr,
                    "p_idx": p_idx,
                    "pos_grp": pos_group(players[p_idx][2]),
                    "n_prior": len(h_list),
                    "roll15": roll15,
                    "roll5": roll5,
                    "is_home": is_home,
                    "rest_centered": rest_days - 7.0,
                    "is_bye": is_bye,
                    "exp_wp_centered": exp_wp - 0.50,
                    "disp": disp,
                    "tog": tog,
                })

        # Update rolling history AFTER recording pre-game features
        hist.append(disp)

    df = pd.DataFrame(dataset)
    train_df = df[(df["season"] > START_YEAR) & (df["season"] <= TRAIN_END_YEAR)].copy()
    test_df = df[df["season"] > TRAIN_END_YEAR].copy()

    y_tr = train_df["disp"].to_numpy()
    y_te = test_df["disp"].to_numpy()

    print(f"Dataset (min 5 prior games, TOG > 0):")
    print(f"  Train ({START_YEAR+1}–{TRAIN_END_YEAR}): {len(train_df):,} player-games")
    print(f"  Test  ({TRAIN_END_YEAR+1}–{seasons[-1]}): {len(test_df):,} player-games (mean = {y_te.mean():.2f}, SD = {y_te.std():.2f})\n")

    # 1 & 2. Naive Rolling Baselines
    results = [
        eval_metrics("1. Naive Roll 15", y_te, test_df["roll15"].to_numpy()),
        eval_metrics("2. Naive Roll 5", y_te, test_df["roll5"].to_numpy()),
    ]

    # 3. Rolling Blend Only (Roll 15 + Roll 5)
    blend_cols = ["roll15", "roll5"]
    m_blend = LinearRegression().fit(train_df[blend_cols], y_tr)
    p_blend = m_blend.predict(test_df[blend_cols])
    results.append(eval_metrics("3. Linear Blend (Roll15 + Roll5)", y_te, p_blend))

    # 4. Full 5-Feature Primitive Linear Model
    feat_cols = ["roll15", "roll5", "is_home", "rest_centered", "is_bye", "exp_wp_centered"]
    m_lin = LinearRegression().fit(train_df[feat_cols], y_tr)
    p_lin = m_lin.predict(test_df[feat_cols])
    results.append(eval_metrics("4. Primitive Linear (5 Features)", y_te, p_lin))

    # 5. Non-Linear Check (HistGBM on exact same 5 features)
    m_gbm = HistGradientBoostingRegressor(
        max_iter=150, learning_rate=0.05, max_leaf_nodes=31,
        min_samples_leaf=200, l2_regularization=5.0, random_state=42
    ).fit(train_df[feat_cols], y_tr)
    p_gbm = m_gbm.predict(test_df[feat_cols])
    results.append(eval_metrics("5. HistGBM (Same 5 Features)", y_te, p_gbm))

    print("=== OUT-OF-SAMPLE MODEL COMPARISON (2024–2026) ===")
    print(pd.DataFrame(results).to_string(index=False))

    # Show exact learned coefficients for Blend & Linear Model
    print("\n=== LEARNED LINEAR FORMULAS ===")
    print(f"Blend Only:  pred = {m_blend.intercept_:+.3f} + {m_blend.coef_[0]:.4f}*roll15 + {m_blend.coef_[1]:.4f}*roll5")
    print(f"5-Feat Lin:  pred = {m_lin.intercept_:+.3f}")
    for c, w in zip(feat_cols, m_lin.coef_):
        print(f"                    {w:+.4f} * {c}")

    # Subset check where full 15 prior games exist
    full15_mask = (test_df["n_prior"] == 15).to_numpy()
    print(f"\n=== SUBSET CHECK: ESTABLISHED PLAYERS (Exact 15 Prior Games, n={full15_mask.sum():,}) ===")
    sub_res = [
        eval_metrics("Naive Roll 15", y_te[full15_mask], test_df.loc[full15_mask, "roll15"].to_numpy()),
        eval_metrics("Blend (R15+R5)", y_te[full15_mask], p_blend[full15_mask]),
        eval_metrics("5-Feat Linear", y_te[full15_mask], p_lin[full15_mask]),
    ]
    print(pd.DataFrame(sub_res).to_string(index=False))

    # Calibration check by predicted bucket
    test_df["pred_lin"] = p_lin
    test_df["pred_bucket"] = pd.cut(
        test_df["pred_lin"],
        bins=[-99, 10, 15, 20, 25, 30, 999],
        labels=["<=10", "10-15", "15-20", "20-25", "25-30", "30+"],
    )
    cal = (
        test_df.groupby("pred_bucket", observed=True)
        .agg(
            N=("disp", "count"),
            Avg_Pred=("pred_lin", "mean"),
            Avg_Actual=("disp", "mean"),
            MAE=("disp", lambda s: np.mean(np.abs(s - test_df.loc[s.index, "pred_lin"]))),
        )
        .reset_index()
    )
    cal["Bias(P-A)"] = cal["Avg_Pred"] - cal["Avg_Actual"]
    print("\n=== CALIBRATION BY PREDICTED BUCKET (5-Feat Linear, 2024–2026) ===")
    print(cal.round(2).to_string(index=False))

    # Error breakdown by Position Group
    pos_eval = (
        test_df.groupby("pos_grp")
        .agg(
            N=("disp", "count"),
            Avg_Pred=("pred_lin", "mean"),
            Avg_Actual=("disp", "mean"),
            MAE_R15=("disp", lambda s: np.mean(np.abs(s - test_df.loc[s.index, "roll15"]))),
            MAE_Lin=("disp", lambda s: np.mean(np.abs(s - test_df.loc[s.index, "pred_lin"]))),
        )
        .reset_index()
    )
    pos_eval["Delta_MAE"] = pos_eval["MAE_Lin"] - pos_eval["MAE_R15"]
    print("\n=== PERFORMANCE BY POSITION GROUP (5-Feat Linear vs Naive Roll 15) ===")
    print(pos_eval.round(3).to_string(index=False))


if __name__ == "__main__":
    main()