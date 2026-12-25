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

TRAIN_YEARS = list(range(2017, 2025))
HORIZON_SECS = 45

# Exclude outcome-retrospective tags that are only awarded AFTER a score occurs
EXCLUDED_OUTCOME_TAGS = {"goal", "behind", "goalAssist", "scoreLaunch"}

POSS_OWN_TAGS = {
    "disposal", "kick", "handball", "mark",
    "contestedPossession", "uncontestedPossession",
    "groundBallGet", "possGain", "kickIn",
}
FWD50_TAGS = {"f50Mark", "f50Tackle", "shotAtGoal"}
DEF50_TAGS = {"rebound50", "kickIn"}
STOPPAGE_TAGS = {"hitout", "hitoutToAdvantage", "centreClearance", "stoppageClearance"}


def build_net_score_lookup(worm: dict, q_len_default: int = 1830):
    evs = sorted(worm.get("ev") or [], key=lambda x: (x[0] or 0, x[1] or 0))
    q_secs = worm.get("q_secs") or [q_len_default] * 4
    by_q = defaultdict(list)
    for e in evs:
        if e[0] is not None and e[1] is not None and e[5] is not None and e[6] is not None:
            by_q[int(e[0])].append((int(e[1]), int(e[5]), int(e[6])))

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
    print(f"Pass 1: Learning 9-State Context Baseline (Possession x Zone) from {TRAIN_YEARS[0]}–{TRAIN_YEARS[-1]}...")

    # First pass: accumulate (state -> [sum, count]) AND (event, state -> [sum, count])
    state_sum = defaultdict(float)
    state_cnt = defaultdict(int)
    event_obs = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))  # event -> state -> [sum, cnt]
    event_raw = defaultdict(lambda: [0.0, 0])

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
            trxs = sorted(pbp.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))

            # Track ball context right BEFORE each event
            prev_q = None
            prev_t = -999
            last_poss_sq = None     # Who last controlled the ball
            last_zone_sq = None     # Which team's F50 the ball was last in (+sq = in sq's F50)
            last_zone_t = -999

            for trx in trxs:
                sq = trx.get("squadId")
                if sq not in (h_sq, a_sq):
                    continue
                q, sec = trx.get("period"), trx.get("periodSeconds")
                if q is None or sec is None:
                    continue
                q, sec = int(q), int(sec)

                if prev_q != q:
                    last_poss_sq = None
                    last_zone_sq = None
                    last_zone_t = -999
                    prev_t = -999
                prev_q = q

                stats = set(trx.get("stats") or [])
                if not stats:
                    continue

                # Determine PRIOR state right BEFORE this action occurred
                if last_poss_sq is None or (sec - prev_t > 8):
                    poss_ctx = "NEUTRAL"
                elif last_poss_sq == sq:
                    poss_ctx = "OWN"
                else:
                    poss_ctx = "OPP"

                if last_zone_sq is None or (sec - last_zone_t > 18):
                    zone_ctx = "MID"
                elif last_zone_sq == sq:
                    zone_ctx = "F50"   # Ball was just in our attacking 50
                else:
                    zone_ctx = "D50"   # Ball was just in opponent's attacking 50 (our D50!)

                state = (poss_ctx, zone_ctx)

                # Look ahead HORIZON_SECS for Net Points from sq's perspective
                s_now = score_at(q, max(0, sec - 1))
                if s_now:
                    h0, a0, q_dur = s_now
                    s_fut = score_at(q, min(q_dur + 1, sec + HORIZON_SECS))
                    if s_fut:
                        h1, a1, _ = s_fut
                        is_home = (sq == h_sq)
                        net_pts = ((h1 - h0) - (a1 - a0)) if is_home else ((a1 - a0) - (h1 - h0))

                        state_sum[state] += net_pts
                        state_cnt[state] += 1

                        for s in stats:
                            if s in EXCLUDED_OUTCOME_TAGS:
                                continue
                            event_obs[s][state][0] += net_pts
                            event_obs[s][state][1] += 1
                            event_raw[s][0] += net_pts
                            event_raw[s][1] += 1

                # NOW update context AFTER observing this action
                if stats & POSS_OWN_TAGS:
                    last_poss_sq = sq
                    prev_t = sec
                if stats & STOPPAGE_TAGS:
                    if not (stats & {"centreClearance", "stoppageClearance"}):
                        last_poss_sq = None
                if stats & FWD50_TAGS:
                    last_zone_sq = sq
                    last_zone_t = sec
                elif stats & DEF50_TAGS:
                    # Rebound50/kickIn by sq means ball was just in opp's F50 (sq's D50)
                    last_zone_sq = (a_sq if sq == h_sq else h_sq)
                    last_zone_t = sec
                elif stats & {"goal", "behind"}:
                    last_poss_sq = None
                    last_zone_sq = None

    # Compute state baseline means
    state_baseline = {st: state_sum[st] / state_cnt[st] for st in state_cnt}

    print("\n=== 9-STATE CONTEXT BASELINES (Expected Next 45s Net Pts BEFORE Action) ===")
    for st in sorted(state_baseline.keys()):
        print(f"  {st[0]:<8} | {st[1]:<4} : {state_baseline[st]:+.4f} pts  (n={state_cnt[st]:,})")

    # For each event, compute its exact CONTEXT-ADJUSTED ADDED VALUE (weighted avg of: actual - state_baseline)
    rows = []
    for ev, st_dict in event_obs.items():
        tot_n = 0
        added_sum = 0.0
        for st, (s_val, s_n) in st_dict.items():
            base = state_baseline[st]
            added_sum += (s_val - base * s_n)
            tot_n += s_n
        raw_avg = event_raw[ev][0] / event_raw[ev][1]
        vaep_val = added_sum / tot_n if tot_n else 0.0
        rows.append({
            "Event": ev,
            "Count": tot_n,
            "Raw_45s": round(raw_avg, 4),
            "Prior_Avg": round(raw_avg - vaep_val, 4),
            "Added_EPV": round(vaep_val, 4),
        })

    df = pd.DataFrame(rows).sort_values("Added_EPV", ascending=False)
    print("\n=== CONTEXT-ADJUSTED ACTION VALUES (Zero Hardcoded Weights — Action Minus Prior State!) ===")
    print(df.to_string(index=False))

    out_file = AFL_DIR / "test" / "data" / "context_epv_values.json"
    out_file.write_text(json.dumps({
        "horizon_secs": HORIZON_SECS,
        "train_years": TRAIN_YEARS,
        "state_baselines": {f"{k[0]}_{k[1]}": round(v, 5) for k, v in state_baseline.items()},
        "values": {r["Event"]: r["Added_EPV"] for r in rows},
    }, indent=2))
    print(f"\nSaved -> {out_file}")


if __name__ == "__main__":
    main()