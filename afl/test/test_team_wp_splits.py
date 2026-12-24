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
    is_2020 = (yr == 2020)
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q, exp_q, exp_q, exp_q]
    evs = worm.get("ev") or []

    wp_grid = {}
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
        keys = [k[1] for k in wp_grid if k[0] == q]
        return wp_grid[(q, max(keys))] if keys else 0.5

    return state_secs_home, get_home_wp


def make_bucket():
    return {
        "mins": 0.0, "disp": 0, "eff_disp": 0, "kicks": 0, "hb": 0,
        "marks": 0, "marks_allowed": 0, "cp": 0, "to": 0,
        "chains": 0, "chain_disp": 0
    }


def main() -> None:
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text())
    matches = json.loads((WEB_DIR / f"matches_{TARGET_YEAR}.json").read_text())
    worms = json.loads((WEB_DIR / f"worms_{TARGET_YEAR}.json").read_text())

    team_acc = defaultdict(lambda: {
        "games": 0,
        "win": make_bucket(),
        "close": make_bucket(),
        "lose": make_bucket(),
    })

    processed = 0
    for m, w in zip(matches, worms):
        if not w or not w.get("ev"):
            continue
        mid_clean = str(m[0]).replace("CD_M", "").strip()
        pbp_path = RAW_PBP_DIR / f"{mid_clean}.json"
        if not pbp_path.exists():
            continue

        pbp = json.loads(pbp_path.read_text(encoding="utf-8"))
        mi = pbp.get("matchInfo", {})
        h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
        h_name, a_name = mi.get("homeSquadName"), mi.get("awaySquadName")
        if not h_sq or not a_sq:
            continue

        state_secs_home, get_home_wp = build_match_wp_lookup(w, wp_cfg, TARGET_YEAR)

        # Accumulate exact state minutes for each club
        team_acc[h_name]["games"] += 1
        team_acc[h_name]["win"]["mins"] += state_secs_home["win"] / 60.0
        team_acc[h_name]["close"]["mins"] += state_secs_home["close"] / 60.0
        team_acc[h_name]["lose"]["mins"] += state_secs_home["lose"] / 60.0

        team_acc[a_name]["games"] += 1
        team_acc[a_name]["win"]["mins"] += state_secs_home["lose"] / 60.0
        team_acc[a_name]["close"]["mins"] += state_secs_home["close"] / 60.0
        team_acc[a_name]["lose"]["mins"] += state_secs_home["win"] / 60.0

        # Chain tracking state
        curr_chain_sq = None
        curr_chain_state = None
        curr_chain_disps = 0

        def close_chain():
            nonlocal curr_chain_sq, curr_chain_state, curr_chain_disps
            if curr_chain_sq is not None and curr_chain_disps > 0:
                tname = h_name if curr_chain_sq == h_sq else a_name
                team_acc[tname][curr_chain_state]["chains"] += 1
                team_acc[tname][curr_chain_state]["chain_disp"] += curr_chain_disps
            curr_chain_sq = None
            curr_chain_disps = 0

        trxs = sorted(pbp.get("matchTrxs", []), key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))
        prev_q = None

        for trx in trxs:
            sq = trx.get("squadId")
            if sq not in (h_sq, a_sq):
                continue
            q, sec = trx.get("period"), trx.get("periodSeconds")
            if q is None or sec is None:
                continue

            if prev_q is not None and q != prev_q:
                close_chain()
            prev_q = q

            wp_h = get_home_wp(int(q), int(sec))
            is_home = (sq == h_sq)
            
            t_name = h_name if is_home else a_name
            opp_name = a_name if is_home else h_name

            t_wp = wp_h if is_home else (1.0 - wp_h)
            opp_wp = 1.0 - t_wp

            t_state = "win" if t_wp > WP_HIGH else ("lose" if t_wp < WP_LOW else "close")
            opp_state = "win" if opp_wp > WP_HIGH else ("lose" if opp_wp < WP_LOW else "close")

            stats = set(trx.get("stats") or [])

            # Chain detection (possession changes or scoring stops chain)
            if stats & {"disposal", "possGain", "mark", "contestedPossession"}:
                if curr_chain_sq != sq:
                    close_chain()
                    curr_chain_sq = sq
                    curr_chain_state = t_state

            if "disposal" in stats:
                team_acc[t_name][t_state]["disp"] += 1
                curr_chain_disps += 1
            if "effectiveDisposal" in stats:
                team_acc[t_name][t_state]["eff_disp"] += 1
            if "kick" in stats:
                team_acc[t_name][t_state]["kicks"] += 1
            if "handball" in stats:
                team_acc[t_name][t_state]["hb"] += 1
            if "mark" in stats:
                team_acc[t_name][t_state]["marks"] += 1
                team_acc[opp_name][opp_state]["marks_allowed"] += 1
            if "contestedPossession" in stats:
                team_acc[t_name][t_state]["cp"] += 1
            if "turnover" in stats:
                team_acc[t_name][t_state]["to"] += 1
                close_chain()
            if stats & {"goal", "behind"}:
                close_chain()

        close_chain()
        processed += 1

    print(f"Processed {processed} matches from {TARGET_YEAR}!\n")

    # Build comparison dataframe
    rows = []
    for team, d in sorted(team_acc.items()):
        w, c, l = d["win"], d["close"], d["lose"]
        
        def calc_rates(b):
            m = b["mins"]
            if m <= 0:
                return (0, 0, 0, 0, 0, 0)
            dpm = b["disp"] / m
            mpm = b["marks"] / m
            mapm = b["marks_allowed"] / m
            kh = (b["kicks"] / b["hb"]) if b["hb"] > 0 else 0
            de = (b["eff_disp"] / b["disp"] * 100) if b["disp"] > 0 else 0
            ch_len = (b["chain_disp"] / b["chains"]) if b["chains"] > 0 else 0
            return dpm, mpm, mapm, kh, de, ch_len

        w_dpm, w_mk, w_mka, w_kh, w_de, w_ch = calc_rates(w)
        c_dpm, c_mk, c_mka, c_kh, c_de, c_ch = calc_rates(c)
        l_dpm, l_mk, l_mka, l_kh, l_de, l_ch = calc_rates(l)

        rows.append({
            "Team": team,
            "Min_W": int(w["mins"]),
            "Min_C": int(c["mins"]),
            "Min_L": int(l["mins"]),
            "Disp/m_W": round(w_dpm, 2),
            "Disp/m_C": round(c_dpm, 2),
            "Disp/m_L": round(l_dpm, 2),
            "Marks/m_W": round(w_mk, 2),
            "Marks/m_L": round(l_mk, 2),
            "MksAlw/m_W": round(w_mka, 2),
            "MksAlw/m_L": round(l_mka, 2),
            "K:HB_W": round(w_kh, 2),
            "K:HB_L": round(l_kh, 2),
            "ChLen_W": round(w_ch, 2),
            "ChLen_L": round(l_ch, 2),
            "DE%_W": round(w_de, 1),
            "DE%_L": round(l_de, 1),
        })

    df = pd.DataFrame(rows)
    
    print("=== LEAGUE AVERAGES BY GAME STATE (2025) ===")
    print(f"Disposals/min : Winning = {df['Disp/m_W'].mean():.2f} | Close = {df['Disp/m_C'].mean():.2f} | Trailing = {df['Disp/m_L'].mean():.2f}")
    print(f"Marks/min     : Winning = {df['Marks/m_W'].mean():.2f} | Trailing = {df['Marks/m_L'].mean():.2f}")
    print(f"Marks Alwd/min: Winning = {df['MksAlw/m_W'].mean():.2f} | Trailing = {df['MksAlw/m_L'].mean():.2f}")
    print(f"Kick:HB Ratio : Winning = {df['K:HB_W'].mean():.2f} | Trailing = {df['K:HB_L'].mean():.2f}")
    print(f"Chain Length  : Winning = {df['ChLen_W'].mean():.2f} | Trailing = {df['ChLen_L'].mean():.2f}")
    print(f"Disposal Eff% : Winning = {df['DE%_W'].mean():.1f}% | Trailing = {df['DE%_L'].mean():.1f}%")

    print("\n=== ALL 18 CLUBS: TEMPO, MARKS & CHAIN LENGTH (Winning vs Trailing) ===")
    print(df.sort_values("MksAlw/m_W", ascending=False).to_string(index=False))


if __name__ == "__main__":
    main()