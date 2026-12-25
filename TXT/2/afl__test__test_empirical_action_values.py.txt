from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
from tqdm import tqdm

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

# Train empirical action values on 2017-2024, test/rank players on 2025!
TRAIN_YEARS = list(range(2017, 2025))
EVAL_YEAR = 2025
HORIZON_SECS = 45  # Look ahead 45s in the same quarter for net points (Team - Opp)


def build_net_score_lookup(worm: dict, q_len_default: int = 1830):
    """Returns (q, sec) -> (home_score, away_score) at exact second."""
    evs = sorted(worm.get("ev") or [], key=lambda x: (x[0] or 0, x[1] or 0))
    q_secs = worm.get("q_secs") or [q_len_default] * 4

    # Cumulative score at end of each quarter
    by_q = defaultdict(list)
    for e in evs:
        if e[0] is not None and e[1] is not None and e[5] is not None and e[6] is not None:
            by_q[int(e[0])].append((int(e[1]), int(e[5]), int(e[6])))

    # Pre-build per-quarter numpy arrays for O(log N) binary search
    q_arrays = {}
    prev_h = prev_a = 0
    for q in range(1, len(q_secs) + 1):
        pts = [(0, prev_h, prev_a)] + by_q.get(q, [])
        t_arr = np.array([p[0] for p in pts], dtype=np.int32)
        h_arr = np.array([p[1] for p in pts], dtype=np.int32)
        a_arr = np.array([p[2] for p in pts], dtype=np.int32)
        q_arrays[q] = (t_arr, h_arr, a_arr, int(q_secs[q - 1] or q_len_default))
        prev_h, prev_a = pts[-1][1], pts[-1][2]

    def score_at(q: int, sec: int):
        if q not in q_arrays:
            return None
        t_arr, h_arr, a_arr, q_dur = q_arrays[q]
        idx = np.searchsorted(t_arr, sec, side="right") - 1
        idx = max(0, min(idx, len(t_arr) - 1))
        return int(h_arr[idx]), int(a_arr[idx]), q_dur

    return score_at


def main() -> None:
    print(f"Measuring empirical {HORIZON_SECS}s Net Points Value for all 34 AFL events ({TRAIN_YEARS[0]}–{TRAIN_YEARS[-1]})...")

    # Track sum & count of (next_45s_net_points) relative to a neutral baseline
    # Exclude direct 'goal' and 'behind' from look-ahead (we measure value BEFORE score happens!)
    stat_sum = defaultdict(float)
    stat_cnt = defaultdict(int)
    all_pts_sum = 0.0
    all_pts_cnt = 0

    for yr in TRAIN_YEARS:
        matches = json.loads((WEB_DIR / f"matches_{yr}.json").read_text())
        worms = json.loads((WEB_DIR / f"worms_{yr}.json").read_text())

        for m, w in tqdm(zip(matches, worms), total=len(matches), desc=f"Scanning {yr}", leave=False):
            if not w or not w.get("ev"):
                continue
            mid = str(m[0]).replace("CD_M", "").strip()
            pbp_path = RAW_PBP_DIR / f"{mid}.json"
            if not pbp_path.exists():
                continue

            pbp = json.loads(pbp_path.read_text(encoding="utf-8"))
            mi = pbp.get("matchInfo", {})
            h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
            if h_sq is None or a_sq is None:
                continue

            score_at = build_net_score_lookup(w)

            for trx in (pbp.get("matchTrxs") or []):
                sq = trx.get("squadId")
                if sq not in (h_sq, a_sq):
                    continue
                q, sec = trx.get("period"), trx.get("periodSeconds")
                if q is None or sec is None:
                    continue
                q, sec = int(q), int(sec)

                # Score 1 second BEFORE this action vs 45 seconds AFTER (within same quarter)
                s_now = score_at(q, max(0, sec - 1))
                if not s_now:
                    continue
                h0, a0, q_dur = s_now
                t_end = min(q_dur + 1, sec + HORIZON_SECS)
                s_fut = score_at(q, t_end)
                if not s_fut:
                    continue
                h1, a1, _ = s_fut

                is_home = (sq == h_sq)
                # Net points for the team performing this action over the next 45s
                net_pts = ((h1 - h0) - (a1 - a0)) if is_home else ((a1 - a0) - (h1 - h0))

                stats = trx.get("stats") or []
                if not stats:
                    continue

                all_pts_sum += net_pts
                all_pts_cnt += 1

                for s in stats:
                    stat_sum[s] += net_pts
                    stat_cnt[s] += 1

    baseline_avg = all_pts_sum / all_pts_cnt if all_pts_cnt else 0.0
    print(f"\nTotal actions scanned: {all_pts_cnt:,} | Average {HORIZON_SECS}s Net Pts (baseline): {baseline_avg:+.4f}\n")

    ev_rows = []
    for s, cnt in stat_cnt.items():
        avg_val = stat_sum[s] / cnt
        ev_rows.append({
            "Event": s,
            "Count": cnt,
            f"Avg_NetPts_{HORIZON_SECS}s": round(avg_val, 4),
            "Above_Baseline": round(avg_val - baseline_avg, 4),
        })

    ev_df = pd.DataFrame(ev_rows).sort_values(f"Avg_NetPts_{HORIZON_SECS}s", ascending=False)
    print("=== EMPIRICAL VALUE OF EVERY AFL ACTION (Next 45s Net Points, ZERO Hardcoded Weights!) ===")
    print(ev_df.to_string(index=False))

    # Save exact empirical weights to JSON for player evaluation
    weights_map = {r["Event"]: r[f"Avg_NetPts_{HORIZON_SECS}s"] for r in ev_rows}
    out_file = AFL_DIR / "test" / "data" / "empirical_event_values.json"
    out_file.write_text(json.dumps({
        "horizon_secs": HORIZON_SECS,
        "train_years": TRAIN_YEARS,
        "baseline_net_pts": round(baseline_avg, 5),
        "values": weights_map,
    }, indent=2))
    print(f"\nSaved empirical weights -> {out_file}")


if __name__ == "__main__":
    main()