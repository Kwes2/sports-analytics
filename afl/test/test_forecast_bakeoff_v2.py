from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

YEARS = [2022, 2023, 2024, 2025]
WP_LOW = 0.35
WP_HIGH = 0.65


def eval_wp_formula(wp_cfg: dict, margin: float, est_rem: float, frac_rem: float, last_scorer: int, mom5: float, mom10: float, tot_pts: float, is_2020: bool) -> float:
    c = wp_cfg["coefficients"]
    intercept = wp_cfg["intercept"]
    margin_scaled = margin / math.sqrt(est_rem + 60.0)
    z = (
        intercept
        + c.get("margin_scaled", 5.738872) * margin_scaled
        + c.get("margin", -0.017096) * margin
        + c.get("frac_remaining", -0.222547) * frac_rem
        + c.get("last_scorer", 0.037947) * last_scorer
        + c.get("momentum_5m", -0.000698) * mom5
        + c.get("momentum_10m", 0.003285) * mom10
        + c.get("total_pts", -0.000423) * tot_pts
        + c.get("is_2020", 0.008227) * (1 if is_2020 else 0)
    )
    return 1.0 / (1.0 + math.exp(-z))


def get_match_state_distribution(worm: dict, wp_cfg: dict, yr: int):
    is_2020 = (yr == 2020)
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q, exp_q, exp_q, exp_q]
    evs = worm.get("ev") or []

    secs = {"win": 0.0, "close": 0.0, "lose": 0.0}
    h_sc = a_sc = last_scorer = 0
    margin_hist = [(0.0, 0)]

    for q_idx in range(len(q_secs)):
        q = q_idx + 1
        q_dur = float(q_secs[q_idx] or exp_q)
        q_evs = [e for e in evs if e[0] == q]
        q_evs.sort(key=lambda x: x[1] or 0)
        ev_ptr = 0
        goals_q = 0

        for t in range(0, int(q_dur) + 1, 5):
            while ev_ptr < len(q_evs) and (q_evs[ev_ptr][1] or 0) <= t:
                e = q_evs[ev_ptr]
                h_sc = e[5] if e[5] is not None else h_sc
                a_sc = e[6] if e[6] is not None else a_sc
                if e[3] == 1:
                    goals_q += 1
                last_scorer = 1 if e[2] == 1 else -1
                margin_hist.append((q_idx * exp_q + (e[1] or 0), h_sc - a_sc))
                ev_ptr += 1

            est_q_dur = max(t + 30.0, (1200.0 if is_2020 else 1620.0) + (40.0 if is_2020 else 50.0) * goals_q)
            est_rem = max((est_q_dur - t) + (3 - q_idx) * exp_q, 1.0)
            frac_rem = min(est_rem / exp_match, 1.0)

            curr_elap = q_idx * exp_q + t
            m5 = m10 = 0
            for ht, hm in margin_hist:
                if ht <= curr_elap - 300.0: m5 = hm
                if ht <= curr_elap - 600.0: m10 = hm

            diff = h_sc - a_sc
            tot_pts = h_sc + a_sc
            wp_h = eval_wp_formula(wp_cfg, diff, est_rem, frac_rem, last_scorer, diff - m5, diff - m10, tot_pts, is_2020)

            if t < q_dur:
                if wp_h > WP_HIGH:
                    secs["win"] += 5.0
                elif wp_h < WP_LOW:
                    secs["lose"] += 5.0
                else:
                    secs["close"] += 5.0

    return {
        "home_win_mins": secs["win"] / 60.0,
        "home_close_mins": secs["close"] / 60.0,
        "home_lose_mins": secs["lose"] / 60.0,
        "away_win_mins": secs["lose"] / 60.0,
        "away_close_mins": secs["close"] / 60.0,
        "away_lose_mins": secs["win"] / 60.0,
    }


def main() -> None:
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text())
    web_players = json.loads((WEB_DIR / "players.json").read_text())

    print("Pre-computing match state distributions & team season form...")
    match_states = {}
    match_meta = {}
    team_season_wins = defaultdict(lambda: {"p": 0, "w": 0})

    for yr in YEARS:
        matches = json.loads((WEB_DIR / f"matches_{yr}.json").read_text())
        worms = json.loads((WEB_DIR / f"worms_{yr}.json").read_text())
        meta_data = json.loads((WEB_DIR / "meta.json").read_text())

        for m_idx, (m, w) in enumerate(zip(matches, worms)):
            if not w or not w.get("ev"):
                continue
            mid = str(m[0]).replace("CD_M", "").strip()
            pbp_path = RAW_PBP_DIR / f"{mid}.json"
            if not pbp_path.exists():
                continue

            pbp = json.loads(pbp_path.read_text(encoding="utf-8"))
            mi = pbp.get("matchInfo", {})
            h_name, a_name = mi.get("homeSquadName"), mi.get("awaySquadName")
            if not h_name or not a_name:
                continue

            st = get_match_state_distribution(w, wp_cfg, yr)
            match_states[(yr, m_idx)] = st
            match_meta[(yr, m_idx)] = (h_name, a_name, m[1])

            # Track rolling season win pct proxy
            hs, as_ = m[9], m[12]
            if hs is not None and as_ is not None:
                team_season_wins[(yr, h_name)]["p"] += 1
                team_season_wins[(yr, a_name)]["p"] += 1
                if hs > as_:
                    team_season_wins[(yr, h_name)]["w"] += 1
                elif as_ > hs:
                    team_season_wins[(yr, a_name)]["w"] += 1

    def get_team_win_pct(yr: int, team: str) -> float:
        rec = team_season_wins[(yr, team)]
        if rec["p"] < 3:
            return 0.5
        return rec["w"] / rec["p"]

    print("Gathering player match logs chronologically...")
    player_history = defaultdict(list)

    for yr in YEARS:
        stats = json.loads((WEB_DIR / f"stats_{yr}.json").read_text())
        matches = json.loads((WEB_DIR / f"matches_{yr}.json").read_text())
        meta_data = json.loads((WEB_DIR / "meta.json").read_text())
        
        disp_idx = meta_data["row_fields"].index("disp")
        tog_idx = meta_data["row_fields"].index("tog")

        for r in stats:
            m_idx = r[1]
            if (yr, m_idx) not in match_states:
                continue
            p_name = web_players[r[0]][1]
            is_home = (r[6] == 1)
            disp = r[disp_idx]
            tog_frac = (r[tog_idx] or 75) / 100.0
            if disp is None:
                continue

            h_name, a_name, date_str = match_meta[(yr, m_idx)]
            t_name = h_name if is_home else a_name
            opp_name = a_name if is_home else h_name

            st = match_states[(yr, m_idx)]
            if is_home:
                w_m, c_m, l_m = st["home_win_mins"], st["home_close_mins"], st["home_lose_mins"]
            else:
                w_m, c_m, l_m = st["away_win_mins"], st["away_close_mins"], st["away_lose_mins"]

            player_history[p_name].append({
                "date": date_str, "yr": yr, "m_idx": m_idx,
                "team": t_name, "opp": opp_name,
                "disp": disp, "tog": tog_frac,
                "win_mins": w_m, "close_mins": c_m, "lose_mins": l_m,
            })

    for p_name in player_history:
        player_history[p_name].sort(key=lambda x: x["date"])

    print("Running 4-Season Bake-Off (v2: Pre-Match State Forecasting)...")
    baseline_errors = []
    v2_errors = []
    total_evals = 0

    for p_name, hist in player_history.items():
        if len(hist) < 6:
            continue

        for i in range(5, len(hist)):
            test_match = hist[i]
            train_games = hist[i-5:i]

            # Model 1: Naive Baseline
            baseline_pred = sum(g["disp"] for g in train_games) / len(train_games)

            # Model 2: State-Weighted with Pre-Match Forecast
            recent_games = hist[max(0, i-10):i]
            tot_w_m = sum(g["win_mins"] for g in recent_games)
            tot_c_m = sum(g["close_mins"] for g in recent_games)
            tot_l_m = sum(g["lose_mins"] for g in recent_games)

            tot_w_d = sum(g["disp"] * (g["win_mins"] / max(1, g["win_mins"]+g["close_mins"]+g["lose_mins"])) for g in recent_games)
            tot_c_d = sum(g["disp"] * (g["close_mins"] / max(1, g["win_mins"]+g["close_mins"]+g["lose_mins"])) for g in recent_games)
            tot_l_d = sum(g["disp"] * (g["lose_mins"] / max(1, g["win_mins"]+g["close_mins"]+g["lose_mins"])) for g in recent_games)

            total_recent_disp = sum(g["disp"] for g in recent_games)
            total_recent_mins = sum(g["win_mins"] + g["close_mins"] + g["lose_mins"] for g in recent_games)
            fallback_rate = (total_recent_disp / total_recent_mins) if total_recent_mins > 0 else (baseline_pred / 60.0)

            rate_w = (tot_w_d / tot_w_m) if tot_w_m > 20 else fallback_rate
            rate_c = (tot_c_d / tot_c_m) if tot_c_m > 20 else fallback_rate
            rate_l = (tot_l_d / tot_l_m) if tot_l_m > 20 else fallback_rate

            # Pre-match forecast based on team win pct vs opponent win pct
            yr = test_match["yr"]
            t_wp = get_team_win_pct(yr, test_match["team"])
            o_wp = get_team_win_pct(yr, test_match["opp"])
            wp_diff = t_wp - o_wp

            if wp_diff > 0.20:
                # Heavy Favorite
                pred_w, pred_c, pred_l = 55.0, 38.0, 27.0
            elif wp_diff < -0.20:
                # Heavy Underdog
                pred_w, pred_c, pred_l = 27.0, 38.0, 55.0
            else:
                # Toss-up
                pred_w, pred_c, pred_l = 40.0, 40.0, 40.0

            state_pred = (rate_w * pred_w) + (rate_c * pred_c) + (rate_l * pred_l)
            actual = test_match["disp"]

            baseline_errors.append(abs(baseline_pred - actual))
            v2_errors.append(abs(state_pred - actual))
            total_evals += 1

    print(f"\nEvaluated {total_evals:,} player-match predictions across {len(YEARS)} seasons ({YEARS[0]}–{YEARS[-1]})!")
    print(f"  Model 1 (Naive Baseline - Rolling 5-game Avg) MAE: {np.mean(baseline_errors):.3f} disposals/match")
    print(f"  Model 2 (v2 Pre-Match State-Forecast Model)   MAE: {np.mean(v2_errors):.3f} disposals/match")
    print(f"  Improvement (Lower MAE is better):           {np.mean(v2_errors) - np.mean(baseline_errors):+.3f} disposals")


if __name__ == "__main__":
    main()