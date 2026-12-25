from __future__ import annotations

from pathlib import Path
import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent / "data"

STD_Q_SECS = 1830.0
COVID_Q_SECS = 1460.0


def main() -> None:
    details_df = pd.read_parquet(DATA_DIR / "matches_detail.parquet")
    events_df = pd.read_parquet(DATA_DIR / "scoring_events.parquet")
    elos_df = pd.read_parquet(DATA_DIR / "six_elos_matches.parquet")

    # Join match details + 6 Elos cleanly on match_id
    elo_cols = [c for c in elos_df.columns if c not in ("season", "home_team", "away_team", "home_score", "away_score", "home_won")]
    meta_df = details_df.merge(elos_df[elo_cols], on="match_id", how="inner")
    meta_df = meta_df[meta_df["num_scoring_events"].fillna(0) > 0].copy()

    # Composite matchup edges from the 6 Elos
    meta_df["pts_elo_edge"] = (meta_df["exp_h_pts"] - meta_df["exp_a_pts"])
    meta_df["spd_elo_edge"] = (meta_df["exp_h_spd"] - meta_df["exp_a_spd"])
    meta_df["ctr_elo_edge"] = (meta_df["exp_h_ctr"] - meta_df["exp_a_ctr"])
    meta_df["net_pts_elo_diff"] = (meta_df["h_atk_pts"] + meta_df["h_def_pts"]) - (meta_df["a_atk_pts"] + meta_df["a_def_pts"])
    meta_df["net_spd_elo_diff"] = (meta_df["h_atk_spd"] + meta_df["h_def_spd"]) - (meta_df["a_atk_spd"] + meta_df["a_def_spd"])
    meta_df["net_ctr_elo_diff"] = (meta_df["h_atk_ctr"] + meta_df["h_def_ctr"]) - (meta_df["a_atk_ctr"] + meta_df["a_def_ctr"])

    meta_df["age_diff"] = meta_df["home_avg_age"] - meta_df["away_avg_age"]
    meta_df["exp_games_diff"] = meta_df["home_avg_career_games"] - meta_df["away_avg_career_games"]
    meta_df["career_win_pct_diff"] = meta_df["home_avg_career_win_pct"] - meta_df["away_avg_career_win_pct"]
    meta_df["is_final"] = meta_df["round"].astype(str).str.lower().str.contains("final").astype(int)
    meta_df["log_att"] = np.log1p(meta_df["attendance"].fillna(25000).clip(lower=0))

    meta_by_id = meta_df.set_index("match_id").to_dict(orient="index")
    events_by_id = {mid: grp.sort_values(["quarter", "q_secs"]) for mid, grp in events_df.groupby("match_id")}

    snapshot_rows = []
    for mid, m in meta_by_id.items():
        evs = events_by_id.get(mid)
        if evs is None or evs.empty:
            continue

        yr = int(m["season"])
        exp_q_len = COVID_Q_SECS if yr == 2020 else STD_Q_SECS
        exp_total_len = 4.0 * exp_q_len
        q_durs = [m.get("q1_secs") or exp_q_len, m.get("q2_secs") or exp_q_len, m.get("q3_secs") or exp_q_len, m.get("q4_secs") or exp_q_len]
        h_won = 1.0 if m["home_score"] > m["away_score"] else (0.0 if m["home_score"] < m["away_score"] else 0.5)
        ev_list = evs.to_dict(orient="records")

        h_sc = a_sc = last_scorer_side = 0
        margin_history = [(0.0, 0)]

        for q in range(1, 5):
            q_dur = float(q_durs[q - 1])
            q_evs = [e for e in ev_list if e["quarter"] == q]
            sample_times = sorted(
                set([float(t) for t in range(0, int(q_dur) + 1, 60)] + [float(e["q_secs"]) for e in q_evs if pd.notna(e["q_secs"])])
            )

            q_ev_ptr = 0
            for q_t in sample_times:
                while q_ev_ptr < len(q_evs):
                    e = q_evs[q_ev_ptr]
                    et = float(e["q_secs"]) if pd.notna(e["q_secs"]) else 0.0
                    if et <= q_t:
                        h_sc = int(e["home_score"])
                        a_sc = int(e["away_score"])
                        last_scorer_side = 1 if e["is_home"] == 1 else -1
                        live_e_t = (q - 1) * exp_q_len + min(et, exp_q_len)
                        margin_history.append((live_e_t, h_sc - a_sc))
                        q_ev_ptr += 1
                    else:
                        break

                live_q_progress = min(q_t / max(q_dur, 1.0), 1.0)
                est_elapsed = ((q - 1) + live_q_progress) * exp_q_len
                est_remaining = max(exp_total_len - est_elapsed, 1.0)
                frac_remaining = est_remaining / exp_total_len

                margin = h_sc - a_sc
                total_pts = h_sc + a_sc

                m_5m_ago = m_10m_ago = 0
                for ht, hm in margin_history:
                    if ht <= est_elapsed - 300.0: m_5m_ago = hm
                    if ht <= est_elapsed - 600.0: m_10m_ago = hm

                snapshot_rows.append({
                    "match_id": mid,
                    "season": yr,
                    "home_won": h_won,
                    "quarter": q,
                    "q_progress": round(live_q_progress, 4),
                    "est_elapsed": round(est_elapsed, 1),
                    "est_remaining": round(est_remaining, 1),
                    "frac_remaining": round(frac_remaining, 4),
                    "margin": margin,
                    "margin_scaled": round(margin / np.sqrt(est_remaining + 60.0), 5),
                    "total_pts": total_pts,
                    "last_scorer_side": last_scorer_side,
                    "momentum_5m": margin - m_5m_ago,
                    "momentum_10m": margin - m_10m_ago,
                    "pts_elo_edge_decayed": round(m["pts_elo_edge"] * frac_remaining, 5),
                    "spd_elo_edge_decayed": round(m["spd_elo_edge"] * frac_remaining, 5),
                    "ctr_elo_edge_decayed": round(m["ctr_elo_edge"] * frac_remaining, 5),
                    "net_pts_elo_diff": m["net_pts_elo_diff"],
                    "net_spd_elo_diff": m["net_spd_elo_diff"],
                    "net_ctr_elo_diff": m["net_ctr_elo_diff"],
                    "age_diff": m["age_diff"] if pd.notna(m["age_diff"]) else 0.0,
                    "exp_games_diff": m["exp_games_diff"] if pd.notna(m["exp_games_diff"]) else 0.0,
                    "career_win_pct_diff": m["career_win_pct_diff"] if pd.notna(m["career_win_pct_diff"]) else 0.0,
                    "is_final": m["is_final"],
                    "is_2020": 1 if yr == 2020 else 0,
                })

    snap_df = pd.DataFrame(snapshot_rows)
    out_path = DATA_DIR / "wp_snapshots.parquet"
    snap_df.to_parquet(out_path, index=False)
    print(f"Built {len(snap_df):,} snapshots across {snap_df['match_id'].nunique():,} matches -> {out_path}")


if __name__ == "__main__":
    main()