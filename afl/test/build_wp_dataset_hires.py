from __future__ import annotations

from pathlib import Path
import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent / "data"

STD_EXP_Q_SECS = 1830.0
COVID_EXP_Q_SECS = 1460.0
STEP_SECS = 5


def main() -> None:
    details_df = pd.read_parquet(DATA_DIR / "matches_detail.parquet")
    events_df = pd.read_parquet(DATA_DIR / "scoring_events.parquet")
    six_elos_df = pd.read_parquet(DATA_DIR / "six_elos_matches.parquet")
    century_df = pd.read_parquet(DATA_DIR / "century_elo_matches.parquet")

    details_df = details_df[details_df["home_score"] != details_df["away_score"]].copy()

    # Join 6 Elos
    six_cols = [c for c in six_elos_df.columns if c not in ("season", "home_team", "away_team", "home_score", "away_score", "home_won")]
    meta_df = details_df.merge(six_elos_df[six_cols], on="match_id", how="inner")

    # Join 130-Year Century Elo + Empirical Venue HGA
    cen_cols = ["match_id", "home_elo_century", "away_elo_century", "elo_diff_century", "venue_hga_elo", "pre_game_wp_century"]
    meta_df = meta_df.merge(century_df[cen_cols], on="match_id", how="inner")
    meta_df = meta_df[meta_df["num_scoring_events"].fillna(0) > 0].copy()

    # Pre-game matchup edges
    meta_df["pts_elo_edge"] = meta_df["exp_h_pts"] - meta_df["exp_a_pts"]
    meta_df["spd_elo_edge"] = meta_df["exp_h_spd"] - meta_df["exp_a_spd"]
    meta_df["ctr_elo_edge"] = meta_df["exp_h_ctr"] - meta_df["exp_a_ctr"]
    meta_df["century_elo_edge"] = meta_df["pre_game_wp_century"] - 0.50

    meta_df["age_diff"] = (meta_df["home_avg_age"] - meta_df["away_avg_age"]).fillna(0.0)
    meta_df["exp_games_diff"] = (meta_df["home_avg_career_games"] - meta_df["away_avg_career_games"]).fillna(0.0)
    meta_df["career_win_pct_diff"] = (meta_df["home_avg_career_win_pct"] - meta_df["away_avg_career_win_pct"]).fillna(0.0)
    meta_df["is_final"] = meta_df["round"].astype(str).str.lower().str.contains("final").astype(int)

    meta_by_id = meta_df.set_index("match_id").to_dict(orient="index")
    events_by_id = {mid: grp.sort_values(["quarter", "q_secs"]) for mid, grp in events_df.groupby("match_id")}

    print(f"Building 5-second snapshot grid across {len(meta_by_id):,} modern matches with century priors...")
    rows = []

    for mid, m in meta_by_id.items():
        evs = events_by_id.get(mid)
        if evs is None or evs.empty:
            continue

        yr = int(m["season"])
        is_2020 = 1 if yr == 2020 else 0
        base_exp_q = COVID_EXP_Q_SECS if is_2020 else STD_EXP_Q_SECS
        base_exp_match = 4.0 * base_exp_q
        h_won = 1.0 if m["home_score"] > m["away_score"] else 0.0

        q_durs = [
            float(m.get("q1_secs") or base_exp_q),
            float(m.get("q2_secs") or base_exp_q),
            float(m.get("q3_secs") or base_exp_q),
            float(m.get("q4_secs") or base_exp_q),
        ]

        ev_list = evs.to_dict(orient="records")
        h_sc = a_sc = 0
        last_scorer = 0
        margin_history = [(0.0, 0)]

        for q in range(1, 5):
            q_dur = q_durs[q - 1]
            q_evs = [e for e in ev_list if e["quarter"] == q]

            event_secs = [float(e["q_secs"]) for e in q_evs if pd.notna(e["q_secs"])]
            grid_secs = np.arange(0.0, q_dur + STEP_SECS, STEP_SECS, dtype=float)
            sample_times = np.unique(np.concatenate([grid_secs, event_secs]))
            sample_times = sample_times[sample_times <= q_dur]

            q_ev_ptr = 0
            goals_this_q = 0

            for t in sample_times:
                while q_ev_ptr < len(q_evs):
                    e = q_evs[q_ev_ptr]
                    et = float(e["q_secs"]) if pd.notna(e["q_secs"]) else 0.0
                    if et <= t:
                        h_sc = int(e["home_score"])
                        a_sc = int(e["away_score"])
                        if e["score_type"] == "GOAL":
                            goals_this_q += 1
                        last_scorer = 1 if e["is_home"] == 1 else -1
                        margin_history.append(((q - 1) * base_exp_q + et, h_sc - a_sc))
                        q_ev_ptr += 1
                    else:
                        break

                est_q_dur = max(t + 30.0, (1200.0 if is_2020 else 1620.0) + (40.0 if is_2020 else 50.0) * goals_this_q)
                est_rem_in_q = max(est_q_dur - t, 0.0)
                est_remaining = est_rem_in_q + (4 - q) * base_exp_q
                est_remaining = max(est_remaining, 1.0)
                frac_remaining = min(est_remaining / base_exp_match, 1.0)

                margin = h_sc - a_sc
                total_pts = h_sc + a_sc
                margin_scaled = margin / np.sqrt(est_remaining + 60.0)

                curr_match_time = (q - 1) * base_exp_q + t
                m_5m = 0
                m_10m = 0
                for ht, hm in margin_history:
                    if ht <= curr_match_time - 300.0: m_5m = hm
                    if ht <= curr_match_time - 600.0: m_10m = hm

                rows.append((
                    mid, yr, h_won, q, round(t, 1), round(est_remaining, 1), round(frac_remaining, 4),
                    margin, round(margin_scaled, 5), total_pts, last_scorer,
                    margin - m_5m, margin - m_10m,
                    round(m["pts_elo_edge"] * frac_remaining, 4),
                    round(m["spd_elo_edge"] * frac_remaining, 4),
                    round(m["ctr_elo_edge"] * frac_remaining, 4),
                    round(m["century_elo_edge"] * frac_remaining, 4),
                    round(m["age_diff"], 2),
                    round(m["exp_games_diff"], 1),
                    round(m["career_win_pct_diff"], 2),
                    is_2020,
                ))

    col_names = [
        "match_id", "season", "home_won", "quarter", "q_secs", "est_remaining", "frac_remaining",
        "margin", "margin_scaled", "total_pts", "last_scorer", "momentum_5m", "momentum_10m",
        "pts_elo_edge_decayed", "spd_elo_edge_decayed", "ctr_elo_edge_decayed",
        "century_elo_edge_decayed", "age_diff", "exp_games_diff", "career_win_pct_diff", "is_2020",
    ]

    snap_df = pd.DataFrame(rows, columns=col_names)
    out_file = DATA_DIR / "wp_snapshots_5s.parquet"
    snap_df.to_parquet(out_file, index=False)
    print(f"[Done] Generated {len(snap_df):,} snapshots with 130-year priors -> {out_file}")


if __name__ == "__main__":
    main()