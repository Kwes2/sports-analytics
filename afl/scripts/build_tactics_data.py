from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

WP_LOW = 0.35
WP_HIGH = 0.65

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


def eval_wp_formula(
    wp_cfg: dict,
    margin: float,
    est_rem: float,
    frac_rem: float,
    last_scorer: int,
    mom5: float,
    mom10: float,
    tot_pts: float,
    is_2020: bool,
) -> float:
    c = wp_cfg.get("coefficients", {})
    intercept = wp_cfg.get("intercept", 0.19540)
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


def build_match_timelines(worm: dict, wp_cfg: dict, yr: int):
    """
    Returns:
      - state_secs_home: {'win', 'close', 'lose'} seconds
      - q4_secs_home: {'lead', 'trail'} seconds (Home +4..+24 vs -24..-4)
      - get_home_wp(q, sec) -> float
      - get_q4_home_margin(sec) -> int | None
    """
    is_2020 = yr == 2020
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q, exp_q, exp_q, exp_q]
    evs = sorted(worm.get("ev") or [], key=lambda x: (x[0] or 0, x[1] or 0))

    wp_grid: dict[tuple[int, int], float] = {}
    q_max_wp_bucket: dict[int, int] = {}
    q4_margin_grid: dict[int, int] = {}

    state_secs_home = {"win": 0.0, "close": 0.0, "lose": 0.0}
    q4_secs_home = {"lead": 0.0, "trail": 0.0}

    h_sc = a_sc = last_scorer = 0
    margin_hist = [(0.0, 0)]

    for q_idx in range(len(q_secs)):
        q = q_idx + 1
        q_dur = float(q_secs[q_idx] or exp_q)
        q_evs = [e for e in evs if e[0] == q]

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

            est_q_dur = max(
                t + 30.0,
                (1200.0 if is_2020 else 1620.0) + (40.0 if is_2020 else 50.0) * goals_q,
            )
            est_rem = max((est_q_dur - t) + (3 - q_idx) * exp_q, 1.0)
            frac_rem = min(est_rem / exp_match, 1.0)

            curr_elap = q_idx * exp_q + t
            m5 = m10 = 0
            for ht, hm in margin_hist:
                if ht <= curr_elap - 300.0:
                    m5 = hm
                if ht <= curr_elap - 600.0:
                    m10 = hm

            diff = h_sc - a_sc
            tot_pts = h_sc + a_sc
            wp_h = eval_wp_formula(
                wp_cfg, diff, est_rem, frac_rem, last_scorer, diff - m5, diff - m10, tot_pts, is_2020
            )

            bucket = t // 5
            wp_grid[(q, bucket)] = wp_h
            q_max_wp_bucket[q] = bucket

            if t < q_dur:
                if wp_h > WP_HIGH:
                    state_secs_home["win"] += 5.0
                elif wp_h < WP_LOW:
                    state_secs_home["lose"] += 5.0
                else:
                    state_secs_home["close"] += 5.0

            if q == 4:
                q4_margin_grid[bucket] = diff
                if t < q_dur:
                    if 4 <= diff <= 24:
                        q4_secs_home["lead"] += 5.0
                    elif -24 <= diff <= -4:
                        q4_secs_home["trail"] += 5.0

    def get_home_wp(q: int, sec: int) -> float:
        b = sec // 5
        if (q, b) in wp_grid:
            return wp_grid[(q, b)]
        fb = q_max_wp_bucket.get(q)
        return wp_grid[(q, fb)] if fb is not None else 0.5

    q4_max_b = max(q4_margin_grid.keys()) if q4_margin_grid else None

    def get_q4_home_margin(sec: int) -> int | None:
        if q4_max_b is None:
            return None
        b = sec // 5
        return q4_margin_grid.get(b, q4_margin_grid[q4_max_b])

    return state_secs_home, q4_secs_home, get_home_wp, get_q4_home_margin


def new_gs_bucket() -> dict:
    return {
        "mins": 0.0,
        "disp": 0,
        "eff_disp": 0,
        "k": 0,
        "hb": 0,
        "mk": 0,
        "mk_alw": 0,
        "cp": 0,
        "up": 0,
        "to": 0,
        "clg": 0,
        "clr": 0,
        "chains": 0,
        "chain_disp": 0,
    }


def new_q4_bucket() -> dict:
    return {
        "mins": 0.0,
        "disp": 0,
        "eff_disp": 0,
        "k": 0,
        "hb": 0,
        "mk": 0,
        "mk_alw": 0,
        "cp": 0,
        "up": 0,
        "to": 0,
    }


def round_bucket(b: dict) -> dict:
    out = dict(b)
    out["mins"] = round(out["mins"], 2)
    return out


def main() -> None:
    meta_path = WEB_DIR / "meta.json"
    wp_path = WEB_DIR / "wp_formula.json"
    if not meta_path.exists() or not wp_path.exists():
        raise FileNotFoundError("Missing meta.json or wp_formula.json in afl/data/web/.")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    wp_cfg = json.loads(wp_path.read_text(encoding="utf-8"))

    # seasons_data[str(yr)][team_name] = { gp, gs: {win, close, lose}, q4: {lead, trail} }
    seasons_data: dict[str, dict[str, dict]] = {}
    seasons_included: list[int] = []
    total_matches = 0

    for yr in meta["seasons"]:
        if yr < 2017:
            continue
        m_path = WEB_DIR / f"matches_{yr}.json"
        w_path = WEB_DIR / f"worms_{yr}.json"
        if not m_path.exists() or not w_path.exists():
            continue

        matches = json.loads(m_path.read_text(encoding="utf-8"))
        worms = json.loads(w_path.read_text(encoding="utf-8"))

        yr_teams = defaultdict(
            lambda: {
                "gp": 0,
                "gs": {"win": new_gs_bucket(), "close": new_gs_bucket(), "lose": new_gs_bucket()},
                "q4": {"lead": new_q4_bucket(), "trail": new_q4_bucket()},
            }
        )
        yr_matches = 0

        for m, w in zip(matches, worms):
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
            h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
            h_name = norm_team(mi.get("homeSquadName"))
            a_name = norm_team(mi.get("awaySquadName"))
            if not h_sq or not a_sq or not h_name or not a_name:
                continue

            gs_secs_h, q4_secs_h, get_home_wp, get_q4_home_margin = build_match_timelines(w, wp_cfg, yr)

            yr_teams[h_name]["gp"] += 1
            yr_teams[h_name]["gs"]["win"]["mins"] += gs_secs_h["win"] / 60.0
            yr_teams[h_name]["gs"]["close"]["mins"] += gs_secs_h["close"] / 60.0
            yr_teams[h_name]["gs"]["lose"]["mins"] += gs_secs_h["lose"] / 60.0
            yr_teams[h_name]["q4"]["lead"]["mins"] += q4_secs_h["lead"] / 60.0
            yr_teams[h_name]["q4"]["trail"]["mins"] += q4_secs_h["trail"] / 60.0

            yr_teams[a_name]["gp"] += 1
            yr_teams[a_name]["gs"]["win"]["mins"] += gs_secs_h["lose"] / 60.0
            yr_teams[a_name]["gs"]["close"]["mins"] += gs_secs_h["close"] / 60.0
            yr_teams[a_name]["gs"]["lose"]["mins"] += gs_secs_h["win"] / 60.0
            yr_teams[a_name]["q4"]["lead"]["mins"] += q4_secs_h["trail"] / 60.0
            yr_teams[a_name]["q4"]["trail"]["mins"] += q4_secs_h["lead"] / 60.0

            # Chain tracking across full match
            curr_chain_sq = None
            curr_chain_state = None
            curr_chain_disps = 0

            def close_chain() -> None:
                nonlocal curr_chain_sq, curr_chain_state, curr_chain_disps
                if curr_chain_sq is not None and curr_chain_disps > 0:
                    tn = h_name if curr_chain_sq == h_sq else a_name
                    yr_teams[tn]["gs"][curr_chain_state]["chains"] += 1
                    yr_teams[tn]["gs"][curr_chain_state]["chain_disp"] += curr_chain_disps
                curr_chain_sq = None
                curr_chain_state = None
                curr_chain_disps = 0

            trxs = sorted(
                pbp.get("matchTrxs") or [],
                key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)),
            )
            prev_q = None

            for trx in trxs:
                sq = trx.get("squadId")
                if sq not in (h_sq, a_sq):
                    continue
                q, sec = trx.get("period"), trx.get("periodSeconds")
                if q is None or sec is None:
                    continue
                q = int(q)
                sec = int(sec)

                if prev_q is not None and q != prev_q:
                    close_chain()
                prev_q = q

                is_home = sq == h_sq
                t_name = h_name if is_home else a_name
                opp_name = a_name if is_home else h_name

                wp_h = get_home_wp(q, sec)
                t_wp = wp_h if is_home else (1.0 - wp_h)
                opp_wp = 1.0 - t_wp

                t_state = "win" if t_wp > WP_HIGH else ("lose" if t_wp < WP_LOW else "close")
                opp_state = "win" if opp_wp > WP_HIGH else ("lose" if opp_wp < WP_LOW else "close")

                stats = set(trx.get("stats") or [])
                gs_b = yr_teams[t_name]["gs"][t_state]
                opp_gs_b = yr_teams[opp_name]["gs"][opp_state]

                # Chain logic
                if stats & {"disposal", "possGain", "mark", "contestedPossession"}:
                    if curr_chain_sq != sq:
                        close_chain()
                        curr_chain_sq = sq
                        curr_chain_state = t_state

                if "disposal" in stats:
                    gs_b["disp"] += 1
                    curr_chain_disps += 1
                if "effectiveDisposal" in stats:
                    gs_b["eff_disp"] += 1
                if "kick" in stats:
                    gs_b["k"] += 1
                if "handball" in stats:
                    gs_b["hb"] += 1
                if "mark" in stats:
                    gs_b["mk"] += 1
                    opp_gs_b["mk_alw"] += 1
                if "contestedPossession" in stats:
                    gs_b["cp"] += 1
                if "uncontestedPossession" in stats:
                    gs_b["up"] += 1
                if "turnover" in stats:
                    gs_b["to"] += 1
                    close_chain()
                if "clanger" in stats:
                    gs_b["clg"] += 1
                if stats & {"centreClearance", "stoppageClearance"}:
                    gs_b["clr"] += 1
                if stats & {"goal", "behind"}:
                    close_chain()

                # Q4 Close-ish Tactical Shift bucket
                if q == 4:
                    h_mar = get_q4_home_margin(sec)
                    if h_mar is not None:
                        t_mar = h_mar if is_home else -h_mar
                        q4_key = "lead" if (4 <= t_mar <= 24) else ("trail" if (-24 <= t_mar <= -4) else None)
                        opp_q4_key = "trail" if q4_key == "lead" else ("lead" if q4_key == "trail" else None)

                        if q4_key:
                            qb = yr_teams[t_name]["q4"][q4_key]
                            if "disposal" in stats:
                                qb["disp"] += 1
                            if "effectiveDisposal" in stats:
                                qb["eff_disp"] += 1
                            if "kick" in stats:
                                qb["k"] += 1
                            if "handball" in stats:
                                qb["hb"] += 1
                            if "mark" in stats:
                                qb["mk"] += 1
                                yr_teams[opp_name]["q4"][opp_q4_key]["mk_alw"] += 1
                            if "contestedPossession" in stats:
                                qb["cp"] += 1
                            if "uncontestedPossession" in stats:
                                qb["up"] += 1
                            if "turnover" in stats:
                                qb["to"] += 1

            close_chain()
            yr_matches += 1

        if yr_matches > 0:
            seasons_included.append(yr)
            total_matches += yr_matches
            seasons_data[str(yr)] = {
                team: {
                    "gp": d["gp"],
                    "gs": {k: round_bucket(v) for k, v in d["gs"].items()},
                    "q4": {k: round_bucket(v) for k, v in d["q4"].items()},
                }
                for team, d in sorted(yr_teams.items())
            }
            print(f"[{yr}] Compiled tactics for {yr_matches} matches ({len(yr_teams)} clubs)")

    payload = {
        "built_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        "wp_low": WP_LOW,
        "wp_high": WP_HIGH,
        "q4_band": [4, 24],
        "seasons": seasons_included,
        "total_matches": total_matches,
        "data": seasons_data,
    }

    out_path = WEB_DIR / "tactics.json"
    tmp_path = out_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp_path, out_path)
    print(f"\n[Done] Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB) across {total_matches} matches.")


if __name__ == "__main__":
    main()