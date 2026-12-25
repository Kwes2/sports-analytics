from __future__ import annotations

import re
from collections import defaultdict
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

START_ELO = 1000.0
SEASON_REVERT = 0.20
K_BASE = 24.0


def norm_team(name: str) -> str:
    s = str(name or "").strip()
    return TEAM_ALIASES.get(s, s)


def parse_match_date(text: str) -> pd.Timestamp:
    if not text or pd.isna(text):
        return pd.NaT
    clean = re.sub(r"\(.*?\)", "", str(text)).strip()
    return pd.to_datetime(clean, errors="coerce")


def expected_prob(elo_a: float, elo_b: float, hga: float) -> float:
    return 1.0 / (1.0 + 10.0 ** ((elo_b - (elo_a + hga)) / 400.0))


def main() -> None:
    # Use matches_detail.parquet which has complete scores, venues, dates, and attendances
    df = pd.read_parquet(DATA_DIR / "matches_detail.parquet")
    df = df[df["home_score"].notna() & df["away_score"].notna()].copy()

    df["home_std"] = df["home_team"].map(norm_team)
    df["away_std"] = df["away_team"].map(norm_team)
    df["match_dt"] = df["date_text"].map(parse_match_date)

    missing = df["match_dt"].isna()
    if missing.any():
        df.loc[missing, "match_dt"] = pd.to_datetime(
            df.loc[missing, "match_id"].astype(str).str[-8:], format="%Y%m%d", errors="coerce"
        )

    df = df.sort_values(["season", "match_dt", "match_id"]).reset_index(drop=True)
    print(f"Loaded {len(df):,} completed matches across {df['season'].min()}–{df['season'].max()}.")

    # 1. Compute empirical venue Home Ground Advantage
    venue_stats = df.groupby("venue").agg(
        matches=("home_score", "count"),
        home_win_pct=("home_score", lambda s: float(np.mean(s.values > df.loc[s.index, "away_score"].values))),
        avg_home_margin=("home_score", lambda s: float(np.mean(s.values - df.loc[s.index, "away_score"].values))),
    )

    venue_hga_map = {}
    for v, row in venue_stats.iterrows():
        if row["matches"] >= 30:
            hga_elo = float(np.clip(row["avg_home_margin"] * 2.5, 5.0, 50.0))
        else:
            hga_elo = 22.0
        venue_hga_map[v] = hga_elo

    print("\n=== Top Modern Venues by Empirical Home Ground Advantage ===")
    v_preview = venue_stats[venue_stats["matches"] >= 80].sort_values("matches", ascending=False).copy()
    v_preview["hga_elo"] = [round(venue_hga_map.get(v, 22.0), 1) for v in v_preview.index]
    print(v_preview.round(2).to_string())

    # 2. Run continuous Elo across the 2000-2026 matches
    elo = defaultdict(lambda: START_ELO)
    prev_season = None
    records = []

    for row in df.itertuples():
        yr = int(row.season)
        if prev_season is not None and yr != prev_season:
            for t in list(elo.keys()):
                elo[t] = (1.0 - SEASON_REVERT) * elo[t] + SEASON_REVERT * START_ELO
        prev_season = yr

        ht, at = row.home_std, row.away_std
        h_elo, a_elo = elo[ht], elo[at]

        hga = venue_hga_map.get(row.venue, 22.0)
        exp_h = expected_prob(h_elo, a_elo, hga)

        records.append({
            "match_id": row.match_id,
            "season": yr,
            "home_team": ht,
            "away_team": at,
            "home_elo_century": round(h_elo, 1),
            "away_elo_century": round(a_elo, 1),
            "elo_diff_century": round(h_elo - a_elo, 1),
            "venue_hga_elo": round(hga, 1),
            "pre_game_wp_century": round(exp_h, 4),
        })

        margin = float(row.home_score - row.away_score)
        actual_h = 1.0 if margin > 0 else (0.0 if margin < 0 else 0.5)
        mov = np.log(abs(margin) + 1.0) * (2.2 / ((abs(h_elo - a_elo) * 0.002) + 2.2))
        k = K_BASE * float(np.clip(mov, 0.6, 2.5))

        delta = k * (actual_h - exp_h)
        elo[ht] += delta
        elo[at] -= delta

    century_df = pd.DataFrame(records)
    out_file = DATA_DIR / "century_elo_matches.parquet"
    century_df.to_parquet(out_file, index=False)
    print(f"\n[Done] Saved Elo across all {len(century_df):,} matches -> {out_file}")

    # Out-of-sample accuracy check (2025-2026)
    test_eval = century_df[century_df["season"] >= 2025].merge(
        df[["match_id", "home_score", "away_score"]], on="match_id", how="inner"
    )
    test_eval = test_eval[test_eval["home_score"] != test_eval["away_score"]]
    actual_won = (test_eval["home_score"] > test_eval["away_score"]).astype(float)
    acc = np.mean((test_eval["pre_game_wp_century"] > 0.5) == (actual_won == 1.0)) * 100.0
    print(f"[Out-of-Sample Accuracy (2025–2026)]: {acc:.2f}% across {len(test_eval):,} matches")


if __name__ == "__main__":
    main()