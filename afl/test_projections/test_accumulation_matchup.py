
from __future__ import annotations

import json
import math
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error

# ============================================================
# CONFIG
# ============================================================

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"

TRAIN_END_YEAR = 2023
PLAYER_WINDOW = 10
OPP_WINDOW = 10
LEAGUE_WINDOW = 100
OPP_PRIOR_MATCHES = 5.0

ODDS = 1.86
BREAK_EVEN = 1.0 / ODDS

TARGET = "disp"

# Fundamental accumulation categories.
# Only fields actually present in meta.json are used.
ACCUMULATION_STATS = [
    "disp",
    "kick",
    "hb",
    "mark",
    "tkl",
    "cp",
    "up",
    "clearance",
    "cm",
    "um",
]

RIDGE_ALPHA = 10.0


# ============================================================
# HELPERS
# ============================================================

def safe_float(value):
    try:
        if value is None:
            return np.nan
        return float(value)
    except (TypeError, ValueError):
        return np.nan


def normal_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def probability_over(prediction, line, sigma):
    sigma = max(float(sigma), 0.01)
    return 1.0 - normal_cdf((line - prediction) / sigma)


def get_position(players, p_idx):
    try:
        return str(players[p_idx][2] or "UNKNOWN").upper()
    except (IndexError, TypeError):
        return "UNKNOWN"


def metric_summary(actual, predicted):
    return {
        "MAE": mean_absolute_error(actual, predicted),
        "RMSE": np.sqrt(mean_squared_error(actual, predicted)),
    }


# ============================================================
# LOAD DATA
# ============================================================

def load_data():
    meta = json.loads(
        (WEB_DIR / "meta.json").read_text(encoding="utf-8")
    )
    players = json.loads(
        (WEB_DIR / "players.json").read_text(encoding="utf-8")
    )

    fields = meta["row_fields"]
    field_idx = {name: i for i, name in enumerate(fields)}

    if TARGET not in field_idx:
        raise ValueError(f"Target stat '{TARGET}' not found in row_fields")

    available_stats = [
        s for s in ACCUMULATION_STATS if s in field_idx
    ]

    print(f"Available accumulation statistics: {available_stats}")

    raw = []

    for year in meta["seasons"]:
        path = WEB_DIR / f"stats_{year}.json"

        if not path.exists():
            continue

        stats = json.loads(path.read_text(encoding="utf-8"))

        for r in stats:
            tog = safe_float(r[field_idx["tog"]])

            if not np.isfinite(tog) or tog <= 0:
                continue

            values = {
                stat: safe_float(r[field_idx[stat]])
                for stat in available_stats
            }

            target_value = values[TARGET]

            if not np.isfinite(target_value):
                continue

            p_idx = int(r[0])

            raw.append({
                "season": int(year),
                "date": str(r[2]),
                "m_idx": int(r[1]),
                "p_idx": p_idx,
                "team": int(r[3]),
                "opp": int(r[4]),
                "is_home": int(r[6]),
                "position": get_position(players, p_idx),
                "name": players[p_idx][1],
                "tog": tog,
                "stats": values,
            })

    raw.sort(key=lambda x: (x["date"], x["season"], x["m_idx"]))

    return meta, players, available_stats, raw


# ============================================================
# BUILD CHRONOLOGICAL FEATURES
# ============================================================

def build_dataset(meta, available_stats, raw):

    player_history = defaultdict(
        lambda: deque(maxlen=PLAYER_WINDOW)
    )

    # Opponent's historical concessions by player position.
    # Each item represents one completed match.
    opponent_history = defaultdict(
        lambda: deque(maxlen=OPP_WINDOW)
    )

    league_history = defaultdict(
        lambda: deque(maxlen=LEAGUE_WINDOW)
    )

    records = []

    grouped = defaultdict(list)

    for row in raw:
        grouped[(row["season"], row["m_idx"])].append(row)

    match_keys = sorted(
        grouped.keys(),
        key=lambda k: (
            grouped[k][0]["date"],
            k[0],
            k[1],
        )
    )

    for match_key in match_keys:
        match_rows = grouped[match_key]

        # ----------------------------------------------------
        # FIRST: Generate predictions using prior matches only
        # ----------------------------------------------------

        for row in match_rows:
            history = list(player_history[row["p_idx"]])

            if len(history) < PLAYER_WINDOW:
                continue

            target_history = [
                x["stats"][TARGET] for x in history
            ]

            if not all(np.isfinite(x) for x in target_history):
                continue

            line = float(np.mean(target_history))
            roll5 = float(np.mean(target_history[-5:]))
            roll_std = float(np.std(target_history, ddof=1))

            features = {
                "roll10": line,
                "roll5": roll5,
                "roll10_std": roll_std,
                "tog10": float(np.mean([x["tog"] for x in history])),
                "is_home": float(row["is_home"]),
            }

            pos = row["position"]
            opp = row["opp"]

            opp_hist = list(opponent_history[(opp, pos)])
            lg_hist = list(league_history[pos])

            # Matchup features are relative to the league average.
            # Five-match prior shrinks small opponent samples.
            for stat in available_stats:
                player_values = [
                    x["stats"][stat] for x in history
                    if np.isfinite(x["stats"][stat])
                ]

                if not player_values:
                    continue

                player_avg = float(np.mean(player_values))

                # Player's own accumulation share relative to
                # their total disposals.
                if stat == TARGET:
                    player_share = 1.0
                else:
                    player_share = (
                        player_avg / max(line, 1.0)
                    )

                if lg_hist:
                    league_avg = float(np.mean([
                        x[stat] for x in lg_hist
                        if np.isfinite(x[stat])
                    ]))
                else:
                    league_avg = np.nan

                if not np.isfinite(league_avg) or league_avg <= 0:
                    continue

                opp_values = [
                    x[stat] for x in opp_hist
                    if np.isfinite(x[stat])
                ]

                opp_avg = (
                    float(np.mean(opp_values))
                    if opp_values else league_avg
                )

                # Shrink opponent estimate toward league average.
                n = len(opp_values)
                shrunk_opp = (
                    opp_avg * n
                    + league_avg * OPP_PRIOR_MATCHES
                ) / (n + OPP_PRIOR_MATCHES)

                ratio = shrunk_opp / league_avg

                features[f"match_{stat}"] = (
                    player_share * (ratio - 1.0)
                )

            records.append({
                "season": row["season"],
                "date": row["date"],
                "player": row["name"],
                "position": pos,
                "opponent": meta["teams"][opp],
                "line": line,
                "actual": row["stats"][TARGET],
                "features": features,
            })

        # ----------------------------------------------------
        # SECOND: Update histories after all match predictions
        # ----------------------------------------------------

        # Group player statistics by the defending team and
        # position of the opposition player.
        opponent_updates = defaultdict(list)
        league_updates = defaultdict(list)

        for row in match_rows:
            pos = row["position"]

            opponent_updates[(row["opp"], pos)].append(row["stats"])
            league_updates[pos].append(row["stats"])

        for (defending_team, pos), player_stats in opponent_updates.items():
            match_average = {}

            for stat in available_stats:
                vals = [
                    x[stat] for x in player_stats
                    if np.isfinite(x[stat])
                ]

                match_average[stat] = (
                    float(np.mean(vals)) if vals else np.nan
                )

            opponent_history[(defending_team, pos)].append(
                match_average
            )

        for pos, player_stats in league_updates.items():
            match_average = {}

            for stat in available_stats:
                vals = [
                    x[stat] for x in player_stats
                    if np.isfinite(x[stat])
                ]

                match_average[stat] = (
                    float(np.mean(vals)) if vals else np.nan
                )

            league_history[pos].append(match_average)

        # Update individual player histories last.
        for row in match_rows:
            player_history[row["p_idx"]].append({
                "tog": row["tog"],
                "stats": row["stats"],
            })

    return records


# ============================================================
# MODEL TEST
# ============================================================

def run_test(records):

    df = pd.DataFrame(records)

    feature_names = sorted({
        key
        for record in records
        for key in record["features"]
    })

    X = pd.DataFrame([
        record["features"] for record in records
    ]).reindex(columns=feature_names)

    X = X.replace([np.inf, -np.inf], np.nan).fillna(0.0)

    df = df.reset_index(drop=True)

    train_mask = df["season"] <= TRAIN_END_YEAR
    test_mask = df["season"] > TRAIN_END_YEAR

    X_train = X.loc[train_mask]
    X_test = X.loc[test_mask]

    y_train = (
        df.loc[train_mask, "actual"]
        - df.loc[train_mask, "line"]
    )

    test = df.loc[test_mask].copy()

    if len(X_train) == 0 or len(X_test) == 0:
        raise ValueError("Insufficient training or test observations")

    model = Ridge(alpha=RIDGE_ALPHA)
    model.fit(X_train, y_train)

    # Model predicts adjustment to the last-10 baseline.
    residual_prediction = model.predict(X_test)

    test["baseline_prediction"] = test["line"]
    test["model_prediction"] = (
        test["line"].to_numpy() + residual_prediction
    )

    sigma = float(np.std(
        y_train.to_numpy() - model.predict(X_train),
        ddof=1
    ))

    test["p_over"] = [
        probability_over(pred, line, sigma)
        for pred, line in zip(
            test["model_prediction"], test["line"]
        )
    ]

    test["p_under"] = 1.0 - test["p_over"]

    test["actual_over"] = (
        test["actual"] > test["line"]
    ).astype(int)

    # Baseline and model prediction accuracy.
    baseline_metrics = metric_summary(
        test["actual"],
        test["baseline_prediction"]
    )

    model_metrics = metric_summary(
        test["actual"],
        test["model_prediction"]
    )

    # Select the side with the higher probability.
    test["side"] = np.where(
        test["p_over"] >= test["p_under"],
        "OVER",
        "UNDER"
    )

    test["probability"] = np.maximum(
        test["p_over"], test["p_under"]
    )

    test["bet"] = test["probability"] > BREAK_EVEN

    test["won"] = np.where(
        test["side"] == "OVER",
        test["actual"] > test["line"],
        test["actual"] < test["line"],
    )

    bets = test[test["bet"]].copy()

    if len(bets):
        bets["profit"] = np.where(
            bets["won"], ODDS - 1.0, -1.0
        )

        roi = bets["profit"].sum() / len(bets)
        strike_rate = bets["won"].mean()
    else:
        roi = 0.0
        strike_rate = 0.0

    # Baseline probability: historical frequency of beating
    # the last-10 average.
    baseline_hit_rate = test["actual_over"].mean()

    print("\n" + "=" * 75)
    print("ACCUMULATION / MATCHUP MODEL")
    print("=" * 75)

    print(f"Target:                 {TARGET}")
    print(f"Odds:                   {ODDS:.2f}")
    print(f"Break-even probability: {BREAK_EVEN:.2%}")
    print(f"Training observations:  {len(X_train):,}")
    print(f"Test observations:      {len(X_test):,}")
    print(f"Test seasons:           {sorted(test['season'].unique())}")

    print("\n--- PROJECTION ACCURACY ---")
    print(pd.DataFrame([
        {"Model": "Last-10 baseline", **baseline_metrics},
        {"Model": "Matchup adjusted", **model_metrics},
    ]).round(3).to_string(index=False))

    print("\n--- LAST-10 BASELINE OVER RATE ---")
    print(f"Actual over frequency: {baseline_hit_rate:.2%}")

    print("\n--- BETTING SIMULATION ---")
    print(f"Qualifying bets:        {len(bets):,}")
    print(f"Strike rate:            {strike_rate:.2%}")
    print(f"ROI per unit staked:    {roi:.2%}")
    print(f"Total profit:           {bets['profit'].sum():.2f}" if len(bets) else "Total profit: 0.00")

    print("\n--- PROBABILITY BANDS ---")

    test["probability_band"] = pd.cut(
        test["probability"],
        bins=[0.50, 0.55, 0.60, 0.65, 0.70, 1.01],
        include_lowest=True
    )

    calibration = test.groupby(
        "probability_band",
        observed=False
    ).agg(
        N=("actual", "count"),
        Mean_Probability=("probability", "mean"),
        Actual_Win_Rate=("won", "mean"),
    )

    print(calibration.round(3).to_string())

    print("\n--- MODEL COEFFICIENTS ---")

    coefficients = pd.DataFrame({
        "Feature": feature_names,
        "Coefficient": model.coef_,
    })

    coefficients["Abs"] = coefficients["Coefficient"].abs()

    print(
        coefficients.sort_values("Abs", ascending=False)
        .drop(columns="Abs")
        .head(20)
        .round(4)
        .to_string(index=False)
    )

    print("\n--- BEST TEST EXAMPLES ---")

    print(
        test.sort_values("probability", ascending=False)[
            [
                "player", "opponent", "season",
                "line", "actual", "model_prediction",
                "side", "probability",
            ]
        ].head(20).round(2).to_string(index=False)
    )

    output_path = Path(__file__).resolve().parent / (
        "accumulation_matchup_test.csv"
    )

    test.to_csv(output_path, index=False)
    print(f"\nSaved detailed test data: {output_path}")


# ============================================================
# MAIN
# ============================================================

def main():
    meta, players, available_stats, raw = load_data()

    print(f"Loaded {len(raw):,} player-match records")

    records = build_dataset(
        meta,
        available_stats,
        raw
    )

    print(f"Built {len(records):,} pre-match observations")

    run_test(records)


if __name__ == "__main__":
    main()
