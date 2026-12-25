from __future__ import annotations

import json
from collections import deque
from pathlib import Path
import numpy as np
import pandas as pd
from tqdm import tqdm

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"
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

    res_lookup = {(r.dt, r.ht_norm, r.at_norm): r.vision_id for r in res.itertuples()}
    crosswalk = {}
    for r in det.itertuples():
        vid = res_lookup.get((r.dt, r.ht_norm, r.at_norm))
        if vid:
            crosswalk[r.match_id] = vid
    return crosswalk


def parse_match_events(vid: str, q_len: float) -> list[tuple]:
    """
    Returns sorted list of tuples:
    (cont_t, side, mask_flags, ranking)
    Bitmask flags for blazing speed:
      1: disposal
      2: effectiveDisposal
      4: mark (mark, contestedMark, interceptMark, markOnLead)
      8: contestedPossession
     16: clearance (centreClearance, stoppageClearance)
     32: f50_threat (f50Mark, f50Tackle, shotAtGoal)
     64: r50_exit (rebound50, kickIn -> implies opponent F50!)
    128: turnover / clanger
    256: tackle (tackle, f50Tackle)
    512: possGain
    """
    fpath = RAW_PBP_DIR / f"{vid}.json"
    if not fpath.exists():
        return []
    try:
        data = json.loads(fpath.read_text(encoding="utf-8"))
    except Exception:
        return []

    mi = data.get("matchInfo", {})
    h_id = mi.get("homeSquadId")
    a_id = mi.get("awaySquadId")
    if h_id is None or a_id is None:
        return []

    events = []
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
        flags = 0
        if "disposal" in stats: flags |= 1
        if "effectiveDisposal" in stats: flags |= 2
        if stats & {"mark", "contestedMark", "interceptMark", "markOnLead"}: flags |= 4
        if "contestedPossession" in stats: flags |= 8
        if stats & {"centreClearance", "stoppageClearance"}: flags |= 16
        if stats & {"f50Mark", "f50Tackle", "shotAtGoal"}: flags |= 32
        if stats & {"rebound50", "kickIn"}: flags |= 64
        if stats & {"turnover", "clanger"}: flags |= 128
        if stats & {"tackle", "f50Tackle"}: flags |= 256
        if "possGain" in stats: flags |= 512

        if flags == 0 and not trx.get("ranking"):
            continue

        cont_t = (int(per) - 1) * q_len + float(psec)
        rank_val = float(trx.get("ranking") or 0.0)
        events.append((cont_t, side, flags, rank_val))

    events.sort(key=lambda x: x[0])
    return events


def main() -> None:
    crosswalk = build_crosswalk()

    print("Loading 5-second WP snapshots (2017+)...")
    wp = pd.read_parquet(TEST_DATA_DIR / "wp_snapshots_5s.parquet")
    wp = wp[wp["season"] >= 2017].copy()
    wp["vision_id"] = wp["match_id"].map(crosswalk)
    wp = wp[wp["vision_id"].notna()].copy()
    wp = wp.sort_values(["match_id", "quarter", "q_secs"]).reset_index(drop=True)

    # Downcast existing float64 columns to float32 to keep RAM very low
    for col in wp.select_dtypes(include=["float64"]).columns:
        wp[col] = wp[col].astype(np.float32)

    n = len(wp)
    print(f"Processing {wp['match_id'].nunique():,} matches ({n:,} 5s ticks)...")

    # Allocate compact output arrays
    feats = {
        "disp_diff_2m": np.zeros(n, dtype=np.int16),
        "disp_diff_5m": np.zeros(n, dtype=np.int16),
        "eff_disp_diff_3m": np.zeros(n, dtype=np.int16),
        "mark_diff_3m": np.zeros(n, dtype=np.int16),
        "cp_diff_3m": np.zeros(n, dtype=np.int16),
        "clr_diff_3m": np.zeros(n, dtype=np.int16),
        "f50_diff_3m": np.zeros(n, dtype=np.int16),
        "f50_diff_5m": np.zeros(n, dtype=np.int16),
        "to_diff_3m": np.zeros(n, dtype=np.int16),
        "tackle_diff_3m": np.zeros(n, dtype=np.int16),
        "rank_diff_2m": np.zeros(n, dtype=np.float32),
        "rank_diff_5m": np.zeros(n, dtype=np.float32),
        "cum_clr_diff": np.zeros(n, dtype=np.int16),
        "cum_f50_diff": np.zeros(n, dtype=np.int16),
        "cum_eff_disp_diff": np.zeros(n, dtype=np.int16),
        "poss_streak_secs": np.zeros(n, dtype=np.float32),
        "f50_freshness": np.zeros(n, dtype=np.float32),
    }

    vids = wp["vision_id"].values
    quarters = wp["quarter"].values
    q_secs = wp["q_secs"].values
    seasons = wp["season"].values

    changes = np.flatnonzero(vids[1:] != vids[:-1]) + 1
    starts = np.concatenate(([0], changes))
    ends = np.concatenate((changes, [n]))

    for s_idx, e_idx in tqdm(zip(starts, ends), total=len(starts), desc="Extracting All PBP Features"):
        vid = vids[s_idx]
        q_len = 1460.0 if seasons[s_idx] == 2020 else 1830.0
        events = parse_match_events(vid, q_len)
        if not events:
            continue

        ev_ptr = 0
        n_ev = len(events)

        # Sliding 5-minute deque stores: (t, side, flags, rank_val)
        win_5m = deque()

        cum_clr = 0
        cum_f50 = 0
        cum_eff = 0

        curr_poss_side = 0
        curr_poss_start = 0.0
        last_f50_side = 0
        last_f50_t = -300.0

        for i in range(s_idx, e_idx):
            curr_t = (quarters[i] - 1) * q_len + q_secs[i]

            while ev_ptr < n_ev and events[ev_ptr][0] <= curr_t:
                et, side, flags, rank_val = events[ev_ptr]
                win_5m.append((et, side, flags, rank_val))

                if flags & 16: cum_clr += side
                if flags & 32:
                    cum_f50 += side
                    last_f50_side = side
                    last_f50_t = et
                if flags & 64:
                    cum_f50 -= side
                    last_f50_side = -side
                    last_f50_t = et
                if flags & 2: cum_eff += side

                # Track continuous possession streak
                if flags & (1 | 4 | 8 | 512):
                    if side != curr_poss_side:
                        curr_poss_side = side
                        curr_poss_start = et
                ev_ptr += 1

            # Drop events older than 5 mins (300s)
            while win_5m and win_5m[0][0] < curr_t - 300.0:
                win_5m.popleft()

            # Aggregate 2m, 3m, 5m from win_5m
            d2 = d5 = eff3 = mk3 = cp3 = clr3 = f3 = f5 = to3 = tk3 = 0
            r2 = r5 = 0.0
            t_2m = curr_t - 120.0
            t_3m = curr_t - 180.0

            for et, side, flags, rank_val in win_5m:
                # 5m aggregates
                if flags & 1: d5 += side
                if flags & 32: f5 += side
                if flags & 64: f5 -= side
                r5 += side * rank_val

                # 3m aggregates
                if et >= t_3m:
                    if flags & 2: eff3 += side
                    if flags & 4: mk3 += side
                    if flags & 8: cp3 += side
                    if flags & 16: clr3 += side
                    if flags & 32: f3 += side
                    if flags & 64: f3 -= side
                    if flags & 128: to3 += side
                    if flags & 256: tk3 += side

                # 2m aggregates
                if et >= t_2m:
                    if flags & 1: d2 += side
                    r2 += side * rank_val

            feats["disp_diff_2m"][i] = d2
            feats["disp_diff_5m"][i] = d5
            feats["eff_disp_diff_3m"][i] = eff3
            feats["mark_diff_3m"][i] = mk3
            feats["cp_diff_3m"][i] = cp3
            feats["clr_diff_3m"][i] = clr3
            feats["f50_diff_3m"][i] = f3
            feats["f50_diff_5m"][i] = f5
            feats["to_diff_3m"][i] = to3
            feats["tackle_diff_3m"][i] = tk3
            feats["rank_diff_2m"][i] = r2
            feats["rank_diff_5m"][i] = r5
            feats["cum_clr_diff"][i] = cum_clr
            feats["cum_f50_diff"][i] = cum_f50
            feats["cum_eff_disp_diff"][i] = cum_eff
            feats["poss_streak_secs"][i] = curr_poss_side * min(120.0, max(0.0, curr_t - curr_poss_start))
            feats["f50_freshness"][i] = last_f50_side * np.exp(-min(300.0, max(0.0, curr_t - last_f50_t)) / 45.0)

    for k, arr in feats.items():
        wp[k] = arr

    out_path = TEST_DATA_DIR / "wp_snapshots_5s_full_pbp.parquet"
    wp.to_parquet(out_path, index=False)
    print(f"\n[Done] Saved {len(wp):,} full-PBP enriched snapshots -> {out_path}")


if __name__ == "__main__":
    main()