from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import pandas as pd
from tqdm import tqdm
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import log_loss, brier_score_loss

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"
TEST_DATA_DIR = AFL_DIR / "test" / "data"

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

POSSESSION_FEATURES = BASELINE_FEATURES + [
    "current_possession",
    "possession_streak_secs",
    "poss_diff_5m",
    "poss_diff_10m",
]


def extract_possession_stream(vid: str, q_len: float) -> list[tuple[float, int]]:
    """Returns sorted list of (continuous_second, side) for possession actions."""
    fpath = RAW_PBP_DIR / f"{vid}.json"
    if not fpath.exists():
        return []
    try:
        data = json.loads(fpath.read_text(encoding="utf-8"))
    except Exception:
        return []

    mi = data.get("matchInfo", {})
    h_id, a_id = mi.get("homeSquadId"), mi.get("awaySquadId")
    if h_id is None or a_id is None:
        return []

    POSS_STATS = {"disposal", "kick", "handball", "mark", "contestedPossession", "uncontestedPossession", "groundBallGet", "possGain", "kickIn"}

    stream = []
    for trx in data.get("matchTrxs", []):
        sq = trx.get("squadId")
        side = 1 if sq == h_id else (-1 if sq == a_id else 0)
        if side == 0:
            continue

        per = trx.get("period")
        psec = trx.get("periodSeconds")
        if per is None or psec is None:
            continue

        stats = set(trx.get("stats") or [])
        if stats & POSS_STATS:
            cont_t = (int(per) - 1) * q_len + float(psec)
            stream.append((cont_t, side))

    stream.sort(key=lambda x: x[0])
    return stream


def main() -> None:
    print("Loading existing 5s snapshots (2017+)...")
    wp = pd.read_parquet(TEST_DATA_DIR / "wp_snapshots_5s_territory.parquet")
    wp = wp.sort_values(["match_id", "quarter", "q_secs"]).reset_index(drop=True)

    n = len(wp)
    print(f"Adding possession features across {wp['match_id'].nunique():,} matches ({n:,} ticks)...")

    curr_poss = np.zeros(n, dtype=np.int8)
    streak_secs = np.zeros(n, dtype=np.float32)
    p_diff_5m = np.zeros(n, dtype=np.int16)
    p_diff_10m = np.zeros(n, dtype=np.int16)

    vids = wp["vision_id"].values
    quarters = wp["quarter"].values
    q_secs = wp["q_secs"].values
    seasons = wp["season"].values

    changes = np.flatnonzero(vids[1:] != vids[:-1]) + 1
    starts = np.concatenate(([0], changes))
    ends = np.concatenate((changes, [n]))

    for s_idx, e_idx in tqdm(zip(starts, ends), total=len(starts), desc="Computing Possession"):
        vid = vids[s_idx]
        q_len = 1460.0 if seasons[s_idx] == 2020 else 1830.0
        stream = extract_possession_stream(vid, q_len)
        if not stream:
            continue

        ev_ptr = 0
        n_ev = len(stream)

        # Sliding window for 10-minute possessions: list of (t, side)
        win_10m = []

        active_side = 0
        active_start_t = 0.0
        last_action_t = -999.0

        for i in range(s_idx, e_idx):
            curr_t = (quarters[i] - 1) * q_len + q_secs[i]

            while ev_ptr < n_ev and stream[ev_ptr][0] <= curr_t:
                et, side = stream[ev_ptr]
                win_10m.append((et, side))

                if side != active_side:
                    active_side = side
                    active_start_t = et
                last_action_t = et
                ev_ptr += 1

            # Prune 10m window
            while win_10m and win_10m[0][0] < curr_t - 600.0:
                win_10m.pop(0)

            # Dead ball detection: If > 7 seconds since last action, state is neutral (stoppage)
            if curr_t - last_action_t > 7.0:
                cur_state = 0
                cur_streak = 0.0
            else:
                cur_state = active_side
                cur_streak = min(120.0, max(0.0, curr_t - active_start_t))

            curr_poss[i] = cur_state
            streak_secs[i] = cur_state * cur_streak

            # Rolling possession diffs
            p_diff_10m[i] = sum(s for _, s in win_10m)
            p_diff_5m[i] = sum(s for t, s in win_10m if t >= curr_t - 300.0)

    wp["current_possession"] = curr_poss
    wp["possession_streak_secs"] = streak_secs
    wp["poss_diff_5m"] = p_diff_5m
    wp["poss_diff_10m"] = p_diff_10m

    # =============================================================
    # EVALUATE BASELINE VS POSSESSION MODEL
    # =============================================================
    train_mask = (wp["season"] <= 2023).values
    test_mask = (wp["season"] >= 2024).values

    y_train = wp.loc[train_mask, "home_won"].values.astype(np.int8)
    y_test = wp.loc[test_mask, "home_won"].values.astype(np.int8)

    q4_close_mask = ((wp.loc[test_mask, "quarter"] == 4) & (wp.loc[test_mask, "margin"].abs() <= 18)).values
    q4_clutch_mask = ((wp.loc[test_mask, "quarter"] == 4) & (wp.loc[test_mask, "est_remaining"] <= 300) & (wp.loc[test_mask, "margin"].abs() <= 12)).values

    print("\nTraining Model 1 (Baseline: Score + Clock + Elo)...")
    sc1 = StandardScaler()
    X_tr1 = sc1.fit_transform(wp.loc[train_mask, BASELINE_FEATURES])
    X_te1 = sc1.transform(wp.loc[test_mask, BASELINE_FEATURES])
    m1 = LogisticRegression(max_iter=400, solver="lbfgs")
    m1.fit(X_tr1, y_train)
    p1 = m1.predict_proba(X_te1)[:, 1]

    ll1_all = log_loss(y_test, p1)
    ll1_q4 = log_loss(y_test[q4_close_mask], p1[q4_close_mask])
    ll1_clutch = log_loss(y_test[q4_clutch_mask], p1[q4_clutch_mask])

    print("\nTraining Model 2 (Possession-Aware: Baseline + Current Ball Control + 5m/10m Diff)...")
    sc2 = StandardScaler()
    X_tr2 = sc2.fit_transform(wp.loc[train_mask, POSSESSION_FEATURES])
    X_te2 = sc2.transform(wp.loc[test_mask, POSSESSION_FEATURES])
    m2 = LogisticRegression(max_iter=400, solver="lbfgs")
    m2.fit(X_tr2, y_train)
    p2 = m2.predict_proba(X_te2)[:, 1]

    ll2_all = log_loss(y_test, p2)
    ll2_q4 = log_loss(y_test[q4_close_mask], p2[q4_close_mask])
    ll2_clutch = log_loss(y_test[q4_clutch_mask], p2[q4_clutch_mask])

    print("\n==================== TEST RESULTS (Out-of-Sample 2024–2026) ====================")
    print(f"Overall Log Loss ({len(y_test):,} ticks):")
    print(f"  Baseline:            {ll1_all:.6f}")
    print(f"  Possession-Aware:    {ll2_all:.6f} ({ll2_all - ll1_all:+.6f})")

    print(f"\nQ4 Close Games (|margin| <= 18, {q4_close_mask.sum():,} ticks):")
    print(f"  Baseline:            {ll1_q4:.6f}")
    print(f"  Possession-Aware:    {ll2_q4:.6f} ({ll2_q4 - ll1_q4:+.6f})")

    print(f"\nQ4 High Clutch (Last 5 mins & |margin| <= 12 pts, {q4_clutch_mask.sum():,} ticks):")
    print(f"  Baseline:            {ll1_clutch:.6f}")
    print(f"  Possession-Aware:    {ll2_clutch:.6f} ({ll2_clutch - ll1_clutch:+.6f})")

    print("\nFeature Weights (Model 2 Standardized):")
    for feat, w in sorted(zip(POSSESSION_FEATURES, m2.coef_[0]), key=lambda x: -abs(x[1])):
        print(f"  {feat:<25}: {w:+.5f}")


if __name__ == "__main__":
    main()