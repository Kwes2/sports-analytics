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


def build_continuous_wp_timeline(worm: dict, wp_cfg: dict, yr: int):
    is_2020 = (yr == 2020)
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q, exp_q, exp_q, exp_q]
    evs = worm.get("ev") or []

    grid = {}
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

            grid[(q, t // 5)] = (wp_h, diff, est_rem)

    def get_match_state(q: int, sec: int):
        b = sec // 5
        if (q, b) in grid:
            return grid[(q, b)]
        keys = [k[1] for k in grid if k[0] == q]
        if keys:
            return grid[(q, max(keys))]
        return (0.5, 0, 3600.0)

    return get_match_state


def main() -> None:
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text())
    matches = json.loads((WEB_DIR / f"matches_{TARGET_YEAR}.json").read_text())
    worms = json.loads((WEB_DIR / f"worms_{TARGET_YEAR}.json").read_text())

    # Player WPA accumulator: player_name -> { "team": ..., "wpa_total": ..., "wpa_clutch": ..., "to_penalty": ..., "chains": ... }
    player_wpa = defaultdict(lambda: {
        "name": "", "team": "", "pos": "",
        "wpa_total": 0.0, "wpa_clutch": 0.0,
        "to_penalty": 0.0, "chains_involved": 0
    })

    print(f"Parsing 2025 Possession Chains & Computing WPA ({len(matches)} matches)...")

    for m, w in tqdm(zip(matches, worms), total=len(matches), desc="Attributing Chain WPA"):
        if not w or not w.get("ev"):
            continue
        mid = str(m[0]).replace("CD_M", "").strip()
        pbp_path = RAW_PBP_DIR / f"{mid}.json"
        if not pbp_path.exists():
            continue

        try:
            pbp = json.loads(pbp_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        mi = pbp.get("matchInfo", {})
        h_sq = mi.get("homeSquadId")
        a_sq = mi.get("awaySquadId")
        if h_sq is None or a_sq is None:
            continue

        get_state = build_continuous_wp_timeline(w, wp_cfg, TARGET_YEAR)

        players_map = {}
        for p in pbp.get("players", []):
            pname = p.get("displayName") or f"{p.get('firstname','')} {p.get('surname','')}".strip()
            players_map[p["playerId"]] = {
                "name": pname,
                "team": p.get("squadName", ""),
            }

        trxs = pbp.get("matchTrxs") or []
        trxs.sort(key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))

        # Chain segmentation state
        curr_chain: list[dict] = []
        curr_sq = None

        def evaluate_and_attribute(chain: list[dict], team_sq: int):
            if not chain:
                return

            first_ev = chain[0]
            last_ev = chain[-1]
            q_start, sec_start = first_ev["period"], first_ev["periodSeconds"]
            q_end, sec_end = last_ev["period"], last_ev["periodSeconds"]

            wp_h_start, mar_start, rem_start = get_state(q_start, sec_start)
            wp_h_end, mar_end, rem_end = get_state(q_end, sec_end)

            is_home = (team_sq == h_sq)
            wp_start = wp_h_start if is_home else (1.0 - wp_h_start)
            wp_end = wp_h_end if is_home else (1.0 - wp_h_end)
            delta_wp = wp_end - wp_start

            # Clutch flag: Q4 and |margin| <= 18 pts
            is_clutch = (q_end == 4 and abs(mar_end) <= 18)

            # Extract distinct player touches in this chain
            chain_pids = []
            turnover_pid = None

            for ev in chain:
                pid = ev.get("playerId")
                if pid and pid not in chain_pids:
                    chain_pids.append(pid)
                stats = ev.get("stats") or []
                if "turnover" in stats or "clanger" in stats:
                    turnover_pid = pid

            if not chain_pids:
                return

            if delta_wp > 0:
                # Positive Chain (e.g. Goal, Behind, Territory gain)
                launch_pid = chain_pids[0]
                finish_pid = chain_pids[-1]
                mid_pids = chain_pids[1:-1]

                if len(chain_pids) == 1:
                    # Solo effort (e.g. bounce & goal)
                    shares = {launch_pid: 1.0}
                elif len(chain_pids) == 2:
                    shares = {launch_pid: 0.5, finish_pid: 0.5}
                else:
                    shares = {launch_pid: 0.30, finish_pid: 0.35}
                    mid_share = 0.35 / len(mid_pids)
                    for mp in mid_pids:
                        shares[mp] = mid_share

                for pid, share in shares.items():
                    pinfo = players_map.get(pid)
                    if not pinfo:
                        continue
                    pname = pinfo["name"]
                    earned_wpa = delta_wp * share
                    player_wpa[pname]["name"] = pname
                    player_wpa[pname]["team"] = pinfo["team"]
                    player_wpa[pname]["wpa_total"] += earned_wpa
                    player_wpa[pname]["chains_involved"] += 1
                    if is_clutch:
                        player_wpa[pname]["wpa_clutch"] += earned_wpa

            elif delta_wp < 0 and turnover_pid:
                # Negative Turnover Chain: heavily penalize the turnover culprit (-75%)
                pinfo = players_map.get(turnover_pid)
                if pinfo:
                    pname = pinfo["name"]
                    penalty = delta_wp * 0.75  # delta_wp is negative!
                    player_wpa[pname]["name"] = pname
                    player_wpa[pname]["team"] = pinfo["team"]
                    player_wpa[pname]["wpa_total"] += penalty
                    player_wpa[pname]["to_penalty"] += abs(penalty)
                    if is_clutch:
                        player_wpa[pname]["wpa_clutch"] += penalty

        prev_q = None
        for trx in trxs:
            sq = trx.get("squadId")
            if sq not in (h_sq, a_sq):
                continue
            q = trx.get("period")
            if prev_q is not None and q != prev_q:
                evaluate_and_attribute(curr_chain, curr_sq)
                curr_chain = []
                curr_sq = None
            prev_q = q

            stats = set(trx.get("stats") or [])

            # Possession change resets chain
            if stats & {"disposal", "kick", "handball", "mark", "contestedPossession", "uncontestedPossession", "groundBallGet", "possGain", "kickIn"}:
                if curr_sq is not None and sq != curr_sq:
                    evaluate_and_attribute(curr_chain, curr_sq)
                    curr_chain = []
                curr_sq = sq

            curr_chain.append(trx)

            # Scores or stoppages terminate chain
            if stats & {"goal", "behind"}:
                evaluate_and_attribute(curr_chain, curr_sq)
                curr_chain = []
                curr_sq = None

        evaluate_and_attribute(curr_chain, curr_sq)

    rows = []
    for d in player_wpa.values():
        if d["chains_involved"] < 15:
            continue
        rows.append({
            "Player": d["name"],
            "Team": d["team"],
            "WPA_Total": round(d["wpa_total"], 3),
            "WPA_Clutch": round(d["wpa_clutch"], 3),
            "TO_Penalty": round(d["to_penalty"], 3),
            "Chains": d["chains_involved"],
        })

    df = pd.DataFrame(rows)

    print("\n=== TOP 20 PLAYERS IN THE AFL BY WIN PROBABILITY ADDED (2025 SEASON) ===")
    print(df.sort_values("WPA_Total", ascending=False).head(20).to_string(index=False))

    print("\n=== TOP 10 MOST CLUTCH PLAYERS (WPA IN Q4 MARGIN <= 18 PTS) ===")
    print(df.sort_values("WPA_Clutch", ascending=False).head(10)[
        ["Player", "Team", "WPA_Clutch", "WPA_Total", "Chains"]
    ].to_string(index=False))

    print("\n=== TOP 10 PLAYERS WITH MOST COSTLY TURNOVER PENALTIES ===")
    print(df.sort_values("TO_Penalty", ascending=False).head(10)[
        ["Player", "Team", "TO_Penalty", "WPA_Total", "Chains"]
    ].to_string(index=False))


if __name__ == "__main__":
    main()