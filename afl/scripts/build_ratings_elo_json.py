from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd

AFL_DIR = Path(__file__).resolve().parent.parent
TEST_DATA_DIR = AFL_DIR / "test" / "data"
WEB_DIR = AFL_DIR / "data" / "web"

TEAM_ALIASES = {
    "GWS Giants": "GWS GIANTS",
    "Greater Western Sydney": "GWS GIANTS",
    "Gold Coast Suns": "Gold Coast SUNS",
    "Gold Coast": "Gold Coast SUNS",
    "Adelaide": "Adelaide Crows",
    "Geelong": "Geelong Cats",
    "Sydney": "Sydney Swans",
    "West Coast": "West Coast Eagles",
    "Footscray": "Western Bulldogs",
    "Kangaroos": "North Melbourne",
    "South Melbourne": "Sydney Swans",
    "Brisbane Bears": "Brisbane Lions",
}


def norm_team(name: str) -> str:
    s = str(name or "").strip()
    return TEAM_ALIASES.get(s, s)


def main() -> None:
    WEB_DIR.mkdir(parents=True, exist_ok=True)

    cen_df = pd.read_parquet(TEST_DATA_DIR / "century_elo_matches.parquet")
    six_df = pd.read_parquet(TEST_DATA_DIR / "six_elos_matches.parquet")
    det_df = pd.read_parquet(TEST_DATA_DIR / "matches_detail.parquet")

    # Normalize team names
    for df in (cen_df, six_df):
        df["h_norm"] = df["home_team"].map(norm_team)
        df["a_norm"] = df["away_team"].map(norm_team)

    # 1. Six Elos end-of-season snapshots (2000-2026)
    six_df = six_df.sort_values(["season", "match_dt", "match_id"]).reset_index(drop=True)
    six_by_season: dict[str, list[dict]] = {}

    for yr, grp in six_df.groupby("season"):
        team_last: dict[str, dict] = {}
        gp_counts: dict[str, int] = {}

        for row in grp.itertuples():
            ht, at = row.h_norm, row.a_norm
            gp_counts[ht] = gp_counts.get(ht, 0) + 1
            gp_counts[at] = gp_counts.get(at, 0) + 1

            team_last[ht] = {
                "team": ht,
                "atk_pts": float(row.h_atk_pts),
                "def_pts": float(row.h_def_pts),
                "atk_spd": float(row.h_atk_spd),
                "def_spd": float(row.h_def_spd),
                "atk_ctr": float(row.h_atk_ctr),
                "def_ctr": float(row.h_def_ctr),
            }
            team_last[at] = {
                "team": at,
                "atk_pts": float(row.a_atk_pts),
                "def_pts": float(row.a_def_pts),
                "atk_spd": float(row.a_atk_spd),
                "def_spd": float(row.a_def_spd),
                "atk_ctr": float(row.a_atk_ctr),
                "def_ctr": float(row.a_def_ctr),
            }

        rows = []
        for t, d in team_last.items():
            d["comp_pts"] = round((d["atk_pts"] + d["def_pts"]) / 2.0, 1)
            d["comp_spd"] = round((d["atk_spd"] + d["def_spd"]) / 2.0, 1)
            d["comp_ctr"] = round((d["atk_ctr"] + d["def_ctr"]) / 2.0, 1)
            d["gp"] = gp_counts[t]
            rows.append(d)

        rows.sort(key=lambda x: -x["comp_pts"])
        six_by_season[str(int(yr))] = rows

    # 2. Century Elo end-of-season snapshots (1897-2026) + all-time peaks/lows
    cen_df = cen_df.sort_values(["season", "match_id"]).reset_index(drop=True)
    cen_by_season: dict[str, list[dict]] = {}
    all_time_high: dict[str, dict] = {}
    all_time_low: dict[str, dict] = {}

    for yr, grp in cen_df.groupby("season"):
        team_last: dict[str, float] = {}
        gp_counts: dict[str, int] = {}

        for row in grp.itertuples():
            for t, elo in ((row.h_norm, float(row.home_elo_century)), (row.a_norm, float(row.away_elo_century))):
                team_last[t] = elo
                gp_counts[t] = gp_counts.get(t, 0) + 1

                hi = all_time_high.get(t)
                if hi is None or elo > hi["elo"]:
                    all_time_high[t] = {"elo": round(elo, 1), "season": int(yr)}
                lo = all_time_low.get(t)
                if lo is None or elo < lo["elo"]:
                    all_time_low[t] = {"elo": round(elo, 1), "season": int(yr)}

        rows = [
            {
                "team": t,
                "elo": round(elo, 1),
                "gp": gp_counts[t],
                "peak_elo": all_time_high[t]["elo"],
                "peak_yr": all_time_high[t]["season"],
            }
            for t, elo in team_last.items()
        ]
        rows.sort(key=lambda x: -x["elo"])
        cen_by_season[str(int(yr))] = rows

    # 3. Empirical Venue Home Ground Advantage table
    det_valid = det_df[det_df["home_score"].notna() & det_df["away_score"].notna() & det_df["venue"].notna()].copy()
    det_valid["margin"] = det_valid["home_score"] - det_valid["away_score"]
    det_valid["home_win"] = (det_valid["margin"] > 0).astype(float)

    venue_rows = []
    for venue, vgrp in det_valid.groupby("venue"):
        n = len(vgrp)
        if n < 20:
            continue
        avg_mar = float(vgrp["margin"].mean())
        win_pct = float(vgrp["home_win"].mean() * 100.0)
        hga_elo = float(np.clip(avg_mar * 2.5, 5.0, 50.0)) if n >= 30 else 22.0
        venue_rows.append({
            "venue": str(venue),
            "matches": int(n),
            "first_yr": int(vgrp["season"].min()),
            "last_yr": int(vgrp["season"].max()),
            "home_win_pct": round(win_pct, 1),
            "avg_margin": round(avg_mar, 2),
            "hga_elo": round(hga_elo, 1),
        })
    venue_rows.sort(key=lambda x: -x["matches"])

    # Peak/low leaderboard across all teams ever
    peaks_list = [
        {
            "team": t,
            "peak_elo": all_time_high[t]["elo"],
            "peak_yr": all_time_high[t]["season"],
            "low_elo": all_time_low[t]["elo"],
            "low_yr": all_time_low[t]["season"],
        }
        for t in sorted(all_time_high.keys())
    ]
    peaks_list.sort(key=lambda x: -x["peak_elo"])

    payload = {
        "built_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        "six_seasons": sorted([int(y) for y in six_by_season.keys()]),
        "century_seasons": sorted([int(y) for y in cen_by_season.keys()]),
        "six_by_season": six_by_season,
        "century_by_season": cen_by_season,
        "century_peaks": peaks_list,
        "venue_hga": venue_rows,
    }

    out_path = WEB_DIR / "elo_ratings.json"
    tmp_path = out_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp_path, out_path)

    print(f"[Done] Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    print(f"  Six Elos:     {len(six_by_season)} seasons ({min(payload['six_seasons'])}–{max(payload['six_seasons'])})")
    print(f"  Century Elo:  {len(cen_by_season)} seasons ({min(payload['century_seasons'])}–{max(payload['century_seasons'])})")
    print(f"  Venue HGA:    {len(venue_rows)} venues (min 20 matches)")


if __name__ == "__main__":
    main()