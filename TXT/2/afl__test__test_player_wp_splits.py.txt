from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
import pandas as pd

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

TARGET_YEAR = 2025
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


def build_match_wp_lookup(worm: dict, wp_cfg: dict, yr: int):
    """
    Returns:
      - state_secs_home: dict {'win': s, 'close': s, 'lose': s}
      - get_home_wp(q, sec): function returning Home WP at (q, sec)
    """
    is_2020 = (yr == 2020)
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q, exp_q, exp_q, exp_q]
    evs = worm.get("ev") or []

    # Build 5-second grid per quarter so lookup is O(1)
    wp_grid = {}  # (q, step_5s) -> home_wp
    state_secs_home = {"win": 0.0, "close": 0.0, "lose": 0.0}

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

            wp_grid[(q, t // 5)] = wp_h

            # Tally time spent in each state (5s step)
            if t < q_dur:
                if wp_h > WP_HIGH:
                    state_secs_home["win"] += 5.0
                elif wp_h < WP_LOW:
                    state_secs_home["lose"] += 5.0
                else:
                    state_secs_home["close"] += 5.0

    def get_home_wp(q: int, sec: int) -> float:
        bucket = (sec // 5)
        if (q, bucket) in wp_grid:
            return wp_grid[(q, bucket)]
        # Fallback if slightly past grid end
        keys = [k[1] for k in wp_grid if k[0] == q]
        if keys:
            return wp_grid[(q, max(keys))]
        return 0.5

    return state_secs_home, get_home_wp


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text())
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text())
    matches = json.loads((WEB_DIR / f"matches_{TARGET_YEAR}.json").read_text())
    worms = json.loads((WEB_DIR / f"worms_{TARGET_YEAR}.json").read_text())
    web_stats = json.loads((WEB_DIR / f"stats_{TARGET_YEAR}.json").read_text())
    web_players = json.loads((WEB_DIR / "players.json").read_text())

    # Build quick TOG lookup: (match_idx, player_name) -> tog_fraction
    # Note: row_fields[0] = p_idx, row_fields[1] = m_idx, row_fields[6] = is_home, row_fields[13] = tog
    tog_idx = meta["row_fields"].index("tog")
    tog_map = {}
    for r in web_stats:
        p_name = web_players[r[0]][1]
        tog_pct = r[tog_idx] or 0
        tog_map[(r[1], p_name)] = tog_pct / 100.0

    # Player accumulator: player_key -> {state: {mins, disp, eff_disp, kick, eff_kick, hb, cp}}
    acc = defaultdict(lambda: {
        "name": "", "team": "", "games": 0,
        "win": {"mins": 0.0, "disp": 0, "eff": 0, "cp": 0},
        "close": {"mins": 0.0, "disp": 0, "eff": 0, "cp": 0},
        "lose": {"mins": 0.0, "disp": 0, "eff": 0, "cp": 0},
    })

    processed = 0
    for m_idx, (m, w) in enumerate(zip(matches, worms)):
        if not w or not w.get("ev"):
            continue
        mid_clean = str(m[0]).replace("CD_M", "").strip()
        pbp_path = RAW_PBP_DIR / f"{mid_clean}.json"
        if not pbp_path.exists():
            continue

        pbp = json.loads(pbp_path.read_text(encoding="utf-8"))
        mi = pbp.get("matchInfo", {})
        h_sq = mi.get("homeSquadId")
        a_sq = mi.get("awaySquadId")
        if h_sq is None or a_sq is None:
            continue

        state_secs_home, get_home_wp = build_match_wp_lookup(w, wp_cfg, TARGET_YEAR)

        # Map PBP playerId -> player metadata
        pbp_players = {}
        for pl in pbp.get("players", []):
            pname = pl.get("displayName") or f"{pl.get('firstname','')} {pl.get('surname','')}".strip()
            pid = pl["playerId"]
            sq = pl["squadId"]
            is_home = (sq == h_sq)
            tog_frac = tog_map.get((m_idx, pname), 0.75)  # fallback if slightly spelled diff
            
            # Match state minutes weighted by player's TOG%
            if is_home:
                m_win = (state_secs_home["win"] / 60.0) * tog_frac
                m_cls = (state_secs_home["close"] / 60.0) * tog_frac
                m_los = (state_secs_home["lose"] / 60.0) * tog_frac
            else:
                # For away team, home 'lose' is away 'win'!
                m_win = (state_secs_home["lose"] / 60.0) * tog_frac
                m_cls = (state_secs_home["close"] / 60.0) * tog_frac
                m_los = (state_secs_home["win"] / 60.0) * tog_frac

            key = (pname, pl.get("squadName", ""))
            acc[key]["name"] = pname
            acc[key]["team"] = pl.get("squadName", "")
            acc[key]["games"] += 1
            acc[key]["win"]["mins"] += m_win
            acc[key]["close"]["mins"] += m_cls
            acc[key]["lose"]["mins"] += m_los

            pbp_players[pid] = (key, is_home)

        # Tally every disposal / efficiency event into the exact live WP state
        for trx in pbp.get("matchTrxs", []):
            pinfo = pbp_players.get(trx.get("playerId"))
            if not pinfo:
                continue
            key, is_home = pinfo
            q = trx.get("period")
            sec = trx.get("periodSeconds")
            if q is None or sec is None:
                continue

            wp_h = get_home_wp(int(q), int(sec))
            team_wp = wp_h if is_home else (1.0 - wp_h)

            state = "win" if team_wp > WP_HIGH else ("lose" if team_wp < WP_LOW else "close")
            stats = set(trx.get("stats") or [])

            if "disposal" in stats:
                acc[key][state]["disp"] += 1
            if "effectiveDisposal" in stats:
                acc[key][state]["eff"] += 1
            if "contestedPossession" in stats:
                acc[key][state]["cp"] += 1

        processed += 1

    print(f"Processed {processed} matches from {TARGET_YEAR}!")

    # Compile results table (require min 100 mins in EACH state so splits aren't noisy)
    rows = []
    for key, d in acc.items():
        w_m, c_m, l_m = d["win"]["mins"], d["close"]["mins"], d["lose"]["mins"]
        if w_m < 100 or c_m < 100 or l_m < 100:
            continue

        w_dpm = d["win"]["disp"] / w_m
        c_dpm = d["close"]["disp"] / c_m
        l_dpm = d["lose"]["disp"] / l_m

        w_de = (d["win"]["eff"] / d["win"]["disp"] * 100) if d["win"]["disp"] > 0 else 0
        c_de = (d["close"]["eff"] / d["close"]["disp"] * 100) if d["close"]["disp"] > 0 else 0
        l_de = (d["lose"]["eff"] / d["lose"]["disp"] * 100) if d["lose"]["disp"] > 0 else 0

        rows.append({
            "Player": d["name"],
            "Team": d["team"],
            "GP": d["games"],
            "Min_Win": round(w_m, 0),
            "Min_Cls": round(c_m, 0),
            "Min_Los": round(l_m, 0),
            "Disp/m_Win": round(w_dpm, 3),
            "Disp/m_Cls": round(c_dpm, 3),
            "Disp/m_Los": round(l_dpm, 3),
            "Win_vs_Los_Diff": round(w_dpm - l_dpm, 3),
            "Close_vs_All": round(c_dpm - ((d["win"]["disp"] + d["lose"]["disp"]) / (w_m + l_m)), 3),
            "DE%_Win": round(w_de, 1),
            "DE%_Cls": round(c_de, 1),
            "DE%_Los": round(l_de, 1),
        })

    df = pd.DataFrame(rows)
    print(f"\nQualified Players (min 100 mins in Win, Close, AND Trailing states): {len(df)}")

    print("\n=== TOP 10 'FRONT-RUNNERS' (Highest Usage Spike When Winning vs Trailing) ===")
    print(df.sort_values("Win_vs_Los_Diff", ascending=False).head(10)[
        ["Player", "Team", "Disp/m_Win", "Disp/m_Cls", "Disp/m_Los", "Win_vs_Los_Diff", "DE%_Win", "DE%_Los"]
    ].to_string(index=False))

    print("\n=== TOP 10 'TRAILBLAZERS' (Highest Usage Spike When Trailing vs Winning) ===")
    print(df.sort_values("Win_vs_Los_Diff", ascending=True).head(10)[
        ["Player", "Team", "Disp/m_Win", "Disp/m_Cls", "Disp/m_Los", "Win_vs_Los_Diff", "DE%_Win", "DE%_Los"]
    ].to_string(index=False))

    print("\n=== TOP 10 'CLUTCH RISERS' (Highest Usage Spike in Close Games [35%-65% WP] vs Non-Close) ===")
    print(df.sort_values("Close_vs_All", ascending=False).head(10)[
        ["Player", "Team", "Disp/m_Win", "Disp/m_Cls", "Disp/m_Los", "Close_vs_All", "DE%_Cls"]
    ].to_string(index=False))


if __name__ == "__main__":
    main()