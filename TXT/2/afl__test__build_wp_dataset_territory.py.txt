from __future__ import annotations

from pathlib import Path
import numpy as np
import pandas as pd
from tqdm import tqdm

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
TEST_DATA_DIR = AFL_DIR / "test" / "data"
RAW_DATA_DIR = AFL_DIR / "data" / "raw"

TEAM_NORM = {
    "Adelaide Crows": "Adelaide",
    "Brisbane Lions": "Brisbane Lions",
    "Carlton": "Carlton",
    "Collingwood": "Collingwood",
    "Essendon": "Essendon",
    "Fremantle": "Fremantle",
    "Geelong Cats": "Geelong",
    "Gold Coast SUNS": "Gold Coast",
    "GWS GIANTS": "Greater Western Sydney",
    "GWS Giants": "Greater Western Sydney",
    "Hawthorn": "Hawthorn",
    "Melbourne": "Melbourne",
    "North Melbourne": "North Melbourne",
    "Port Adelaide": "Port Adelaide",
    "Richmond": "Richmond",
    "St Kilda": "St Kilda",
    "Sydney Swans": "Sydney",
    "West Coast Eagles": "West Coast",
    "Western Bulldogs": "Western Bulldogs",
    "Footscray": "Western Bulldogs",
    "Kangaroos": "North Melbourne",
}


def norm_team(name: str) -> str:
    s = str(name or "").strip()
    return TEAM_NORM.get(s, s)


def build_crosswalk() -> dict[str, str]:
    """Maps wp_snapshots match_id (e.g. '031420170323') -> territory vision_id (e.g. '20170140101')"""
    det = pd.read_parquet(TEST_DATA_DIR / "matches_detail.parquet")
    det = det[det["season"] >= 2017].copy()
    det["dt"] = pd.to_datetime(det["match_id"].astype(str).str[-8:], format="%Y%m%d", errors="coerce").dt.strftime("%Y-%m-%d")
    det["ht_norm"] = det["home_team"].map(norm_team)
    det["at_norm"] = det["away_team"].map(norm_team)

    res = pd.read_parquet(RAW_DATA_DIR / "results_all.parquet")
    res = res[res["season"] >= 2017].copy()
    dt_utc = pd.to_datetime(res["match.utcStartTime"], utc=True, errors="coerce")
    res["dt"] = dt_utc.dt.tz_convert("Australia/Melbourne").dt.strftime("%Y-%m-%d")
    res["ht_norm"] = res["match.homeTeam.name"].map(norm_team)
    res["at_norm"] = res["match.awayTeam.name"].map(norm_team)
    res["vision_id"] = res["match.matchId"].astype(str).str.replace("CD_M", "", regex=False).str.strip()

    # Create lookup map by (date, home, away)
    res_lookup = {}
    for row in res.itertuples():
        res_lookup[(row.dt, row.ht_norm, row.at_norm)] = row.vision_id

    crosswalk = {}
    for row in det.itertuples():
        vid = res_lookup.get((row.dt, row.ht_norm, row.at_norm))
        if vid:
            crosswalk[row.match_id] = vid

    print(f"Crosswalk built: matched {len(crosswalk):,} / {len(det):,} matches (2017+).")
    return crosswalk


def main() -> None:
    crosswalk = build_crosswalk()

    print("Loading 5-second WP snapshots (2017+)...")
    wp = pd.read_parquet(TEST_DATA_DIR / "wp_snapshots_5s.parquet")
    wp = wp[wp["season"] >= 2017].copy()
    wp["vision_id"] = wp["match_id"].map(crosswalk)
    wp = wp[wp["vision_id"].notna()].copy()

    print(f"Filtered to {wp['match_id'].nunique():,} matches ({len(wp):,} 5s snapshots).")

    print("Loading territory events...")
    terr = pd.read_parquet(TEST_DATA_DIR / "territory_events.parquet")

    # Group territory events by vision_id
    terr_by_vid = {}
    for vid, grp in terr.groupby("vision_id" if "vision_id" in terr.columns else "match_id"):
        # Sort by period and period_sec
        g = grp.sort_values(["period", "period_sec"])
        terr_by_vid[vid] = list(zip(g["period"].values, g["period_sec"].values, g["event_type"].values, g["side"].values))

    print("Computing rolling territory features per 5s snapshot...")
    
    # We'll process match-by-match to compute fast exact rolling features
    wp = wp.sort_values(["match_id", "quarter", "q_secs"]).reset_index(drop=True)
    
    n_rows = len(wp)
    last_f50_side = np.zeros(n_rows, dtype=np.int8)
    secs_since_f50 = np.full(n_rows, 300.0, dtype=np.float32)
    f50_diff_3m = np.zeros(n_rows, dtype=np.int16)
    f50_diff_5m = np.zeros(n_rows, dtype=np.int16)
    r50_diff_3m = np.zeros(n_rows, dtype=np.int16)

    # Pre-extract numpy arrays for speed
    vids = wp["vision_id"].values
    quarters = wp["quarter"].values
    q_secs = wp["q_secs"].values
    seasons = wp["season"].values

    # Find boundaries of each match in the sorted dataframe
    match_changes = np.flatnonzero(vids[1:] != vids[:-1]) + 1
    starts = np.concatenate(([0], match_changes))
    ends = np.concatenate((match_changes, [n_rows]))

    for s_idx, e_idx in tqdm(zip(starts, ends), total=len(starts), desc="Merging Territory"):
        vid = vids[s_idx]
        events = terr_by_vid.get(vid, [])
        if not events:
            continue

        is_2020 = (seasons[s_idx] == 2020)
        q_len = 1460.0 if is_2020 else 1830.0

        # Convert events to continuous match time: (continuous_t, event_type, side)
        # Note: An offensive F50 threat for Team A is:
        #   - f50Mark, f50Tackle, shotAtGoal by Team A (+side)
        #   - rebound50, kickIn by Team B (-side, meaning Team A was inside 50!)
        ev_stream = []
        for per, psec, etype, side in events:
            cont_t = (per - 1) * q_len + psec
            if etype in ("f50Mark", "f50Tackle", "shotAtGoal"):
                ev_stream.append((cont_t, "f50", side))
            elif etype in ("rebound50", "kickIn"):
                # Opponent forced a rebound/kickIn, so 'side' had the defensive exit; -side had the F50!
                ev_stream.append((cont_t, "r50", side))

        ev_ptr = 0
        n_ev = len(ev_stream)
        
        cur_last_f50_side = 0
        cur_last_f50_t = -300.0
        
        # Windows for rolling counts
        f50_window_5m = []  # (t, side)
        r50_window_3m = []  # (t, side)

        for i in range(s_idx, e_idx):
            curr_t = (quarters[i] - 1) * q_len + q_secs[i]

            while ev_ptr < n_ev and ev_stream[ev_ptr][0] <= curr_t:
                et, cat, side = ev_stream[ev_ptr]
                if cat == "f50":
                    cur_last_f50_side = side
                    cur_last_f50_t = et
                    f50_window_5m.append((et, side))
                elif cat == "r50":
                    # Rebound 50 by 'side' means '-side' just entered 50
                    cur_last_f50_side = -side
                    cur_last_f50_t = et
                    f50_window_5m.append((et, -side))
                    r50_window_3m.append((et, side))
                ev_ptr += 1

            # Prune expired events outside 3m (180s) / 5m (300s)
            while f50_window_5m and f50_window_5m[0][0] < curr_t - 300.0:
                f50_window_5m.pop(0)
            while r50_window_3m and r50_window_3m[0][0] < curr_t - 180.0:
                r50_window_3m.pop(0)

            last_f50_side[i] = cur_last_f50_side
            secs_since_f50[i] = min(300.0, max(0.0, curr_t - cur_last_f50_t))
            
            f50_diff_5m[i] = sum(s for _, s in f50_window_5m)
            f50_diff_3m[i] = sum(s for t, s in f50_window_5m if t >= curr_t - 180.0)
            r50_diff_3m[i] = sum(s for _, s in r50_window_3m)

    wp["last_f50_side"] = last_f50_side
    wp["secs_since_f50"] = secs_since_f50
    wp["f50_diff_3m"] = f50_diff_3m
    wp["f50_diff_5m"] = f50_diff_5m
    wp["r50_diff_3m"] = r50_diff_3m
    
    # Interaction term: Freshness-weighted last F50 (decays exponentially over 45 seconds)
    wp["f50_freshness"] = wp["last_f50_side"] * np.exp(-wp["secs_since_f50"] / 45.0)

    out_path = TEST_DATA_DIR / "wp_snapshots_5s_territory.parquet"
    wp.to_parquet(out_path, index=False)
    print(f"\n[Done] Saved {len(wp):,} enriched snapshots -> {out_path}")


if __name__ == "__main__":
    main()