from __future__ import annotations

import re
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent / "data"

TEAM_ALIASES = {
    "Footscray": "Western Bulldogs",
    "Kangaroos": "North Melbourne",
    "South Melbourne": "Sydney",
    "Brisbane Bears": "Brisbane Lions",
}

ROLLING_LEAGUE_WINDOW = 420
BURN_IN_MIN_MATCHES = 25

START_ELO = 1000.0
SEASON_REVERT = 0.20
HGA_PTS = 28.0
HGA_SPD = 0.0
HGA_CTR = 0.0
K_PTS = 32.0
K_SPD = 24.0
K_CTR = 24.0


def norm_team(name: str) -> str:
    s = str(name or "").strip()
    return TEAM_ALIASES.get(s, s)


def parse_match_dt(text: str) -> pd.Timestamp:
    if not text or pd.isna(text):
        return pd.NaT
    clean = re.sub(r"\(.*?\)", "", str(text)).strip()
    return pd.to_datetime(clean, errors="coerce")


def expected_elo_prob(elo_a: float, elo_b: float, hga_offset: float = 0.0) -> float:
    return 1.0 / (1.0 + 10.0 ** ((elo_b - (elo_a + hga_offset)) / 400.0))


def empirical_pct(val: float, hist: deque[float], higher_is_better: bool) -> float:
    arr = np.fromiter(hist, dtype=float)
    if higher_is_better:
        rank = (np.sum(arr < val) + 0.5 * np.sum(arr == val)) / len(arr)
    else:
        rank = (np.sum(arr > val) + 0.5 * np.sum(arr == val)) / len(arr)
    return float(np.clip(rank, 0.02, 0.98))


def compute_match_speed_metrics(events_df: pd.DataFrame) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for mid, grp in events_df.groupby("match_id"):
        g = grp.sort_values(["quarter", "q_secs"])
        h_consec, a_consec, h_counter, a_counter = [], [], [], []
        prev_q = prev_t = prev_home = None

        for row in g.itertuples():
            q, t, is_h = row.quarter, row.q_secs, row.is_home
            if pd.isna(q) or pd.isna(t):
                prev_q = None
                continue
            if prev_q == q and prev_t is not None:
                dt = max(float(t) - float(prev_t), 1.0)
                if prev_home == 1 and is_h == 1:
                    h_consec.append(dt)
                elif prev_home == 0 and is_h == 0:
                    a_consec.append(dt)
                elif prev_home == 0 and is_h == 1:
                    h_counter.append(dt)
                elif prev_home == 1 and is_h == 0:
                    a_counter.append(dt)
            prev_q, prev_t, prev_home = q, t, is_h

        out[mid] = {
            "h_consec_dt": float(np.mean(h_consec)) if h_consec else None,
            "a_consec_dt": float(np.mean(a_consec)) if a_consec else None,
            "h_counter_dt": float(np.mean(h_counter)) if h_counter else None,
            "a_counter_dt": float(np.mean(a_counter)) if a_counter else None,
        }
    return out


def main() -> None:
    details_df = pd.read_parquet(DATA_DIR / "matches_detail.parquet")
    events_df = pd.read_parquet(DATA_DIR / "scoring_events.parquet")

    df = details_df[details_df["home_score"].notna() & details_df["away_score"].notna()].copy()
    df["home_std"] = df["home_team"].map(norm_team)
    df["away_std"] = df["away_team"].map(norm_team)
    df["match_dt"] = df["date_text"].map(parse_match_dt)

    missing_dt = df["match_dt"].isna()
    if missing_dt.any():
        df.loc[missing_dt, "match_dt"] = pd.to_datetime(
            df.loc[missing_dt, "match_id"].astype(str).str[-8:], format="%Y%m%d", errors="coerce"
        )
    df = df.sort_values(["season", "match_dt", "match_id"]).reset_index(drop=True)

    spd_map = compute_match_speed_metrics(events_df)

    atk_pts = defaultdict(lambda: START_ELO)
    def_pts = defaultdict(lambda: START_ELO)
    atk_spd = defaultdict(lambda: START_ELO)
    def_spd = defaultdict(lambda: START_ELO)
    atk_ctr = defaultdict(lambda: START_ELO)
    def_ctr = defaultdict(lambda: START_ELO)

    lg_pts = deque(maxlen=ROLLING_LEAGUE_WINDOW * 2)
    lg_consec_dt = deque(maxlen=ROLLING_LEAGUE_WINDOW * 2)
    lg_counter_dt = deque(maxlen=ROLLING_LEAGUE_WINDOW * 2)

    prev_season = None
    latest_teams: set[str] = set()
    match_records = []

    for row in df.itertuples():
        yr = int(row.season)
        if prev_season is not None and yr != prev_season:
            for ed in (atk_pts, def_pts, atk_spd, def_spd, atk_ctr, def_ctr):
                for t in list(ed.keys()):
                    ed[t] = (1.0 - SEASON_REVERT) * ed[t] + SEASON_REVERT * START_ELO
        prev_season = yr

        ht, at = row.home_std, row.away_std
        if yr >= 2025:
            latest_teams.update([ht, at])

        exp_h_pts = expected_elo_prob(atk_pts[ht], def_pts[at], +HGA_PTS)
        exp_a_pts = expected_elo_prob(atk_pts[at], def_pts[ht], -HGA_PTS)
        exp_h_spd = expected_elo_prob(atk_spd[ht], def_spd[at], +HGA_SPD)
        exp_a_spd = expected_elo_prob(atk_spd[at], def_spd[ht], -HGA_SPD)
        exp_h_ctr = expected_elo_prob(atk_ctr[ht], def_ctr[at], +HGA_CTR)
        exp_a_ctr = expected_elo_prob(atk_ctr[at], def_ctr[ht], -HGA_CTR)

        hs, aws = float(row.home_score), float(row.away_score)
        sm = spd_map.get(row.match_id, {})
        h_cd, a_cd = sm.get("h_consec_dt"), sm.get("a_consec_dt")
        h_ct, a_ct = sm.get("h_counter_dt"), sm.get("a_counter_dt")

        rec = {
            "match_id": row.match_id, "season": yr, "match_dt": row.match_dt,
            "home_team": ht, "away_team": at, "home_score": hs, "away_score": aws,
            "home_won": 1.0 if hs > aws else (0.0 if hs < aws else 0.5),
            "h_atk_pts": round(atk_pts[ht], 1), "h_def_pts": round(def_pts[ht], 1),
            "h_atk_spd": round(atk_spd[ht], 1), "h_def_spd": round(def_spd[ht], 1),
            "h_atk_ctr": round(atk_ctr[ht], 1), "h_def_ctr": round(def_ctr[ht], 1),
            "a_atk_pts": round(atk_pts[at], 1), "a_def_pts": round(def_pts[at], 1),
            "a_atk_spd": round(atk_spd[at], 1), "a_def_spd": round(def_spd[at], 1),
            "a_atk_ctr": round(atk_ctr[at], 1), "a_def_ctr": round(def_ctr[at], 1),
            "exp_h_pts": round(exp_h_pts, 4), "exp_a_pts": round(exp_a_pts, 4),
            "exp_h_spd": round(exp_h_spd, 4), "exp_a_spd": round(exp_a_spd, 4),
            "exp_h_ctr": round(exp_h_ctr, 4), "exp_a_ctr": round(exp_a_ctr, 4),
        }

        if len(lg_pts) >= BURN_IN_MIN_MATCHES * 2:
            act_h_pts = empirical_pct(hs, lg_pts, higher_is_better=True)
            act_a_pts = empirical_pct(aws, lg_pts, higher_is_better=True)
            d_hp = K_PTS * (act_h_pts - exp_h_pts)
            d_ap = K_PTS * (act_a_pts - exp_a_pts)
            atk_pts[ht] += d_hp; def_pts[at] -= d_hp
            atk_pts[at] += d_ap; def_pts[ht] -= d_ap
        lg_pts.extend([hs, aws])

        if len(lg_consec_dt) >= BURN_IN_MIN_MATCHES:
            if h_cd is not None:
                d_hs = K_SPD * (empirical_pct(h_cd, lg_consec_dt, False) - exp_h_spd)
                atk_spd[ht] += d_hs; def_spd[at] -= d_hs
            if a_cd is not None:
                d_as = K_SPD * (empirical_pct(a_cd, lg_consec_dt, False) - exp_a_spd)
                atk_spd[at] += d_as; def_spd[ht] -= d_as
        if h_cd is not None: lg_consec_dt.append(h_cd)
        if a_cd is not None: lg_consec_dt.append(a_cd)

        if len(lg_counter_dt) >= BURN_IN_MIN_MATCHES:
            if h_ct is not None:
                d_hc = K_CTR * (empirical_pct(h_ct, lg_counter_dt, False) - exp_h_ctr)
                atk_ctr[ht] += d_hc; def_ctr[at] -= d_hc
            if a_ct is not None:
                d_ac = K_CTR * (empirical_pct(a_ct, lg_counter_dt, False) - exp_a_ctr)
                atk_ctr[at] += d_ac; def_ctr[ht] -= d_ac
        if h_ct is not None: lg_counter_dt.append(h_ct)
        if a_ct is not None: lg_counter_dt.append(a_ct)

        match_records.append(rec)

    out_df = pd.DataFrame(match_records)
    out_df.to_parquet(DATA_DIR / "six_elos_matches.parquet", index=False)
    out_df.to_csv(DATA_DIR / "six_elos_matches.csv", index=False)

    board = [{
        "Team": t,
        "Composite_Pts": round((atk_pts[t] + def_pts[t]) / 2.0, 1),
        "Scoring_Elo": round(atk_pts[t], 1), "Defending_Elo": round(def_pts[t], 1),
        "ScoreSpeed_Elo": round(atk_spd[t], 1), "DefSpeed_Elo": round(def_spd[t], 1),
        "CounterAtk_Elo": round(atk_ctr[t], 1), "CounterDef_Elo": round(def_ctr[t], 1),
    } for t in sorted(latest_teams)]
    board_df = pd.DataFrame(board).sort_values("Composite_Pts", ascending=False).reset_index(drop=True)
    board_df.to_csv(DATA_DIR / "six_elos_latest.csv", index=False)
    print(board_df.to_string(index=False))


if __name__ == "__main__":
    main()