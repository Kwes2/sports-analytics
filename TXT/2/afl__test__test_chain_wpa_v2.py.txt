from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
import pandas as pd
from tqdm import tqdm

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

TARGET_YEAR = 2025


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


def build_score_wp_timeline(worm: dict, wp_cfg: dict, yr: int):
    """Builds exact 1-second Home WP lookup so goals never fall into a pre-score 5s bucket."""
    is_2020 = (yr == 2020)
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q, exp_q, exp_q, exp_q]
    evs = sorted(worm.get("ev") or [], key=lambda x: (x[0] or 0, x[1] or 0))

    grid = {}  # (q, sec) -> (wp_h, margin, est_rem)
    q_max = {}
    h_sc = a_sc = last_scorer = 0
    margin_hist = [(0.0, 0)]

    for q_idx in range(len(q_secs)):
        q = q_idx + 1
        q_dur = int(q_secs[q_idx] or exp_q)
        q_evs = [e for e in evs if e[0] == q]
        ev_ptr = 0
        goals_q = 0

        for t in range(0, q_dur + 2):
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
            grid[(q, t)] = (wp_h, diff, est_rem)
        q_max[q] = q_dur + 1

    # Also compute exact pre-score WP right before a scoring event (t - 1) and post-score (t + 1)
    def get_state(q: int, sec: int):
        s = max(0, int(sec))
        if (q, s) in grid:
            return grid[(q, s)]
        mx = q_max.get(q)
        if mx is not None:
            return grid[(q, mx)]
        return (0.5, 0, 3600.0)

    return get_state


def main() -> None:
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text())
    matches = json.loads((WEB_DIR / f"matches_{TARGET_YEAR}.json").read_text())
    worms = json.loads((WEB_DIR / f"worms_{TARGET_YEAR}.json").read_text())

    player_wpa = defaultdict(lambda: {
        "name": "", "team": "", "gp": set(),
        "wpa_pos": 0.0, "wpa_to": 0.0, "wpa_clutch": 0.0,
        "scoring_chains": 0, "turnovers_cost": 0,
    })

    # Real possession actions (excludes routine non-advantage hitouts)
    POSS_START = {
        "disposal", "kick", "handball", "mark",
        "contestedPossession", "uncontestedPossession",
        "groundBallGet", "possGain", "hitoutToAdvantage"
    }
    # Actions eligible to receive credit for launching a scoring chain
    TRUE_CREDIT_TOUCH = {
        "disposal", "kick", "handball", "mark",
        "contestedPossession", "uncontestedPossession",
        "groundBallGet", "possGain", "centreClearance",
        "stoppageClearance", "interceptMark", "hitoutToAdvantage",
        "goal", "behind", "goalAssist", "f50Mark", "f50Tackle"
    }

    for m_idx, (m, w) in tqdm(enumerate(zip(matches, worms)), total=len(matches), desc="Chain WPA v2"):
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

        get_state = build_score_wp_timeline(w, wp_cfg, TARGET_YEAR)

        players_map = {}
        for p in pbp.get("players", []):
            pname = p.get("displayName") or f"{p.get('firstname','')} {p.get('surname','')}".strip()
            players_map[p["playerId"]] = {"name": pname, "team": p.get("squadName", "")}
            player_wpa[pname]["name"] = pname
            player_wpa[pname]["team"] = p.get("squadName", "")
            player_wpa[pname]["gp"].add(mid)

        trxs = sorted(pbp.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))

        # Build list of discrete team chains first so we can look ahead for turnover penalties
        chains = []
        curr_chain = []
        curr_sq = None
        prev_q = None

        for trx in trxs:
            sq = trx.get("squadId")
            if sq not in (h_sq, a_sq):
                continue
            q = trx.get("period")
            if prev_q is not None and q != prev_q:
                if curr_chain:
                    chains.append((curr_sq, curr_chain))
                curr_chain = []
                curr_sq = None
            prev_q = q

            stats = set(trx.get("stats") or [])
            if stats & POSS_START:
                if curr_sq is not None and sq != curr_sq:
                    if curr_chain:
                        chains.append((curr_sq, curr_chain))
                    curr_chain = []
                curr_sq = sq

            curr_chain.append(trx)

            if stats & {"goal", "behind"}:
                if curr_chain:
                    chains.append((curr_sq, curr_chain))
                curr_chain = []
                curr_sq = None

        if curr_chain:
            chains.append((curr_sq, curr_chain))

        # Score and attribute each chain
        for idx, (team_sq, ch) in enumerate(chains):
            is_home = (team_sq == h_sq)
            last_ev = ch[-1]
            last_stats = set(last_ev.get("stats") or [])
            is_score = bool(last_stats & {"goal", "behind"})

            if not is_score:
                continue

            q_start = ch[0]["period"]
            sec_start = ch[0]["periodSeconds"]
            q_end = last_ev["period"]
            sec_end = last_ev["periodSeconds"]

            # Use 1-second precision: right BEFORE chain started vs right AFTER score landed
            wp_h_s, mar_s, _ = get_state(q_start, max(0, sec_start - 1))
            wp_h_e, mar_e, _ = get_state(q_end, sec_end + 1)

            wp_s = wp_h_s if is_home else (1.0 - wp_h_s)
            wp_e = wp_h_e if is_home else (1.0 - wp_h_e)
            d_wp = wp_e - wp_s

            if d_wp <= 0:
                continue

            is_clutch = (q_end == 4 and abs(mar_s) <= 18)

            # Collect distinct credit-eligible players in touch order
            touch_pids = []
            for ev in ch:
                ev_s = set(ev.get("stats") or [])
                if not (ev_s & TRUE_CREDIT_TOUCH):
                    continue
                # Skip plain kick-in as a "chain launch" if someone else moved it forward
                pid = ev.get("playerId")
                if pid and pid not in touch_pids:
                    touch_pids.append(pid)

            if not touch_pids:
                continue

            if len(touch_pids) == 1:
                shares = {touch_pids[0]: 1.0}
            elif len(touch_pids) == 2:
                shares = {touch_pids[0]: 0.45, touch_pids[1]: 0.55}
            else:
                shares = {touch_pids[0]: 0.25, touch_pids[-1]: 0.35}
                mid_share = 0.40 / (len(touch_pids) - 2)
                for mp in touch_pids[1:-1]:
                    shares[mp] = mid_share

            for pid, sh in shares.items():
                pinfo = players_map.get(pid)
                if not pinfo:
                    continue
                pn = pinfo["name"]
                gain = d_wp * sh
                player_wpa[pn]["wpa_pos"] += gain
                player_wpa[pn]["scoring_chains"] += 1
                if is_clutch:
                    player_wpa[pn]["wpa_clutch"] += gain

            # TURNOVER LOOK-BACK: If the immediately preceding chain (same quarter, < 35s ago)
            # belonged to the opponent and ended in a turnover/clanger, charge 50% of this goal's ΔWP!
            if idx > 0:
                prev_sq, prev_ch = chains[idx - 1]
                if prev_sq != team_sq and prev_ch[-1]["period"] == q_start:
                    gap = sec_start - prev_ch[-1]["periodSeconds"]
                    if 0 <= gap <= 35:
                        to_pid = None
                        for ev in reversed(prev_ch):
                            if set(ev.get("stats") or []) & {"turnover", "clanger"}:
                                to_pid = ev.get("playerId")
                                break
                        if to_pid and to_pid in players_map:
                            pn = players_map[to_pid]["name"]
                            pen = -0.50 * d_wp
                            player_wpa[pn]["wpa_to"] += pen
                            player_wpa[pn]["turnovers_cost"] += 1
                            if is_clutch:
                                player_wpa[pn]["wpa_clutch"] += pen

    rows = []
    for d in player_wpa.values():
        gp = len(d["gp"])
        if gp < 5:
            continue
        net_wpa = d["wpa_pos"] + d["wpa_to"]
        rows.append({
            "Player": d["name"],
            "Team": d["team"],
            "GP": gp,
            "Net_WPA": round(net_wpa, 3),
            "WPA/G": round(net_wpa / gp, 4),
            "Pos_WPA": round(d["wpa_pos"], 3),
            "TO_Pen": round(d["wpa_to"], 3),
            "Clutch_Q4": round(d["wpa_clutch"], 3),
            "SC": d["scoring_chains"],
            "CostTO": d["turnovers_cost"],
        })

    df = pd.DataFrame(rows)

    print("\n=== TOP 20 BY NET WIN PROBABILITY ADDED (2025, Min 5 GP) ===")
    print(df.sort_values("Net_WPA", ascending=False).head(20).to_string(index=False))

    print("\n=== TOP 15 BY NET WPA PER GAME (Min 10 GP) ===")
    print(df[df["GP"] >= 10].sort_values("WPA/G", ascending=False).head(15).to_string(index=False))

    print("\n=== TOP 10 MOST CLUTCH (Q4 MARGIN <= 18 PTS) ===")
    print(df.sort_values("Clutch_Q4", ascending=False).head(10)[
        ["Player", "Team", "GP", "Clutch_Q4", "Net_WPA", "SC"]
    ].to_string(index=False))

    print("\n=== TOP 10 MOST COSTLY TURNOVER DEFENDERS/MIDS (Leading to Direct Opp Score) ===")
    print(df.sort_values("TO_Pen", ascending=True).head(10)[
        ["Player", "Team", "GP", "TO_Pen", "CostTO", "Net_WPA"]
    ].to_string(index=False))


if __name__ == "__main__":
    main()