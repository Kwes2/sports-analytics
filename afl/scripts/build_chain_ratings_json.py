from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import numpy as np

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

POSS_OWN_TAGS = {
    "disposal", "kick", "handball", "mark",
    "contestedPossession", "uncontestedPossession",
    "groundBallGet", "possGain", "hitoutToAdvantage",
}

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


def short_name_key(full_name: str) -> str:
    parts = str(full_name or "").strip().split()
    if len(parts) >= 2:
        return f"{parts[0][0]}.{parts[-1]}".lower()
    return str(full_name or "").strip().lower()


def eval_wp_formula(wp_cfg: dict, margin: float, est_rem: float, frac_rem: float, tot_pts: float, is_2020: bool) -> float:
    c = wp_cfg.get("coefficients", {})
    intercept = wp_cfg.get("intercept", 0.19540)
    margin_scaled = margin / math.sqrt(est_rem + 60.0)
    z = (
        intercept
        + c.get("margin_scaled", 5.738872) * margin_scaled
        + c.get("margin", -0.017096) * margin
        + c.get("frac_remaining", -0.222547) * frac_rem
        + c.get("total_pts", -0.000423) * tot_pts
        + c.get("is_2020", 0.008227) * (1 if is_2020 else 0)
    )
    return 1.0 / (1.0 + math.exp(-z))


def build_score_wp_timeline(worm: dict, wp_cfg: dict, yr: int):
    is_2020 = (yr == 2020)
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q] * 4
    evs = sorted(worm.get("ev") or [], key=lambda x: (x[0] or 0, x[1] or 0))

    by_q = defaultdict(list)
    for e in evs:
        if e[0] is not None and e[1] is not None and e[5] is not None and e[6] is not None:
            by_q[int(e[0])].append((int(e[1]), int(e[5]), int(e[6])))

    q_arrays = {}
    prev_h = prev_a = 0
    for q in range(1, len(q_secs) + 1):
        q_dur = int(q_secs[q - 1] or exp_q)
        pts = [(0, prev_h, prev_a)] + by_q.get(q, [])
        q_arrays[q] = (
            np.array([p[0] for p in pts], dtype=np.int32),
            np.array([p[1] for p in pts], dtype=np.int32),
            np.array([p[2] for p in pts], dtype=np.int32),
            q_dur,
        )
        prev_h, prev_a = pts[-1][1], pts[-1][2]

    def state_at(q: int, sec: int):
        if q not in q_arrays:
            return 0.5, 0
        t_arr, h_arr, a_arr, q_dur = q_arrays[q]
        idx = max(0, min(np.searchsorted(t_arr, sec, side="right") - 1, len(t_arr) - 1))
        hs, aws = int(h_arr[idx]), int(a_arr[idx])
        est_rem = max((q_dur - sec) + (4 - q) * exp_q, 1.0)
        wp_h = eval_wp_formula(wp_cfg, hs - aws, est_rem, min(est_rem / exp_match, 1.0), hs + aws, is_2020)
        return wp_h, (hs - aws)

    return state_at


def build_season_player_lookup(yr: int, meta: dict, web_players: list):
    """
    Returns:
      - by_team_short[(norm_team, short_key)] -> player_info dict (most games if rare collision)
      - by_short[short_key] -> player_info dict (only if unambiguous)
    """
    stats = json.loads((WEB_DIR / f"stats_{yr}.json").read_text(encoding="utf-8"))
    fields = meta["row_fields"]
    rat_i = fields.index("rat")
    af_i = fields.index("af")
    tog_i = fields.index("tog")

    agg = defaultdict(lambda: {"pid": "", "name": "", "team": "", "pos": "", "gp": 0, "rat_sum": 0.0, "af_sum": 0.0})
    for r in stats:
        if not r[tog_i] or r[tog_i] <= 0:
            continue
        p = web_players[r[0]]
        t_name = norm_team(meta["teams"][r[3]]) if r[3] >= 0 else ""
        k = (p[0], t_name)
        d = agg[k]
        d["pid"] = p[0]
        d["name"] = p[1]
        d["team"] = t_name
        d["pos"] = p[2] or "UNKNOWN"
        d["gp"] += 1
        d["rat_sum"] += float(r[rat_i] or 0.0)
        d["af_sum"] += float(r[af_i] or 0.0)

    by_team_short: dict[tuple[str, str], dict] = {}
    by_short_candidates: dict[str, list[dict]] = defaultdict(list)

    # Sort descending by GP so primary player wins if exact same team+initial+surname
    for d in sorted(agg.values(), key=lambda x: -x["gp"]):
        sk = short_name_key(d["name"])
        tk = (d["team"], sk)
        if tk not in by_team_short:
            by_team_short[tk] = d
        by_short_candidates[sk].append(d)

    by_short = {sk: cands[0] for sk, cands in by_short_candidates.items() if len(cands) == 1}
    return by_team_short, by_short


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text(encoding="utf-8"))
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text(encoding="utf-8"))
    web_players = json.loads((WEB_DIR / "players.json").read_text(encoding="utf-8"))

    seasons_out: list[int] = []
    by_season: dict[str, list[dict]] = {}
    pos_avgs_by_season: dict[str, dict[str, dict]] = {}
    total_matches = 0

    for yr in meta["seasons"]:
        if yr < 2017:
            continue
        m_path = WEB_DIR / f"matches_{yr}.json"
        w_path = WEB_DIR / f"worms_{yr}.json"
        s_path = WEB_DIR / f"stats_{yr}.json"
        if not (m_path.exists() and w_path.exists() and s_path.exists()):
            continue

        matches = json.loads(m_path.read_text(encoding="utf-8"))
        worms = json.loads(w_path.read_text(encoding="utf-8"))
        by_team_short, by_short = build_season_player_lookup(yr, meta, web_players)

        # Accumulate strictly by unique Champion Data PBP playerId within each season
        p_acc = defaultdict(lambda: {
            "name": "", "team": "", "pid_web": "", "pos": "UNKNOWN",
            "gp": set(), "sc_cnt": 0, "pts": 0.0, "wpa": 0.0,
            "clutch_sc": 0, "clutch_wpa": 0.0, "rat_sum": 0.0, "af_sum": 0.0,
            "web_matched": False, "pbp_team_short": None,
        })

        yr_matches = 0
        for m, w in zip(matches, worms):
            if not w or not w.get("ev"):
                continue
            mid = str(m[0]).replace("CD_M", "").strip()
            p_path = RAW_PBP_DIR / f"{mid}.json"
            if not p_path.exists():
                continue

            try:
                pbp = json.loads(p_path.read_text(encoding="utf-8"))
            except Exception:
                continue

            mi = pbp.get("matchInfo", {})
            h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
            if h_sq is None or a_sq is None:
                continue

            state_at = build_score_wp_timeline(w, wp_cfg, yr)

            for pl in (pbp.get("players") or []):
                pbp_pid = pl["playerId"]
                dname = (pl.get("displayName") or f"{pl.get('firstname','')} {pl.get('surname','')}".strip()).strip()
                t_norm = norm_team(pl.get("squadName", ""))
                sk = dname.lower()

                rec = p_acc[pbp_pid]
                rec["gp"].add(mid)
                rec["team"] = t_norm

                if not rec["web_matched"]:
                    hit = by_team_short.get((t_norm, sk)) or by_short.get(sk)
                    if hit:
                        rec["pid_web"] = hit["pid"]
                        rec["name"] = hit["name"]
                        rec["pos"] = hit["pos"]
                        rec["rat_sum"] = hit["rat_sum"]
                        rec["af_sum"] = hit["af_sum"]
                        rec["web_matched"] = True
                    elif not rec["name"]:
                        rec["name"] = dname

            # Collapse stacked tags at the exact same (q, sec, sq, playerId)
            trxs = sorted(pbp.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))
            collapsed = []
            for trx in trxs:
                sq = trx.get("squadId")
                if sq not in (h_sq, a_sq):
                    continue
                q, sec, pbp_pid = trx.get("period"), trx.get("periodSeconds"), trx.get("playerId")
                if q is None or sec is None or pbp_pid is None:
                    continue
                stats_s = set(trx.get("stats") or [])
                if not stats_s:
                    continue
                if (
                    collapsed
                    and collapsed[-1]["q"] == int(q)
                    and collapsed[-1]["sec"] == int(sec)
                    and collapsed[-1]["sq"] == sq
                    and collapsed[-1]["pid"] == pbp_pid
                ):
                    collapsed[-1]["stats"].update(stats_s)
                else:
                    collapsed.append({"q": int(q), "sec": int(sec), "sq": sq, "pid": pbp_pid, "stats": stats_s})

            # Segment possession chains and split scoring chains equally among unique players
            curr_ch = []
            curr_sq = None
            prev_q = None
            for row in collapsed:
                if prev_q is not None and row["q"] != prev_q:
                    curr_ch, curr_sq = [], None
                prev_q = row["q"]
                if row["stats"] & POSS_OWN_TAGS:
                    if curr_sq is not None and row["sq"] != curr_sq:
                        curr_ch = []
                    curr_sq = row["sq"]
                curr_ch.append(row)

                if row["stats"] & {"goal", "behind"}:
                    is_goal = "goal" in row["stats"]
                    pts = 6.0 if is_goal else 1.0
                    is_home = (curr_sq == h_sq)
                    wp_s, mar_s = state_at(curr_ch[0]["q"], max(0, curr_ch[0]["sec"] - 1))
                    wp_e, _ = state_at(row["q"], row["sec"] + 1)
                    d_wp = max(0.0, (wp_e - wp_s) if is_home else ((1.0 - wp_e) - (1.0 - wp_s)))
                    is_clutch = (row["q"] == 4 and abs(mar_s) <= 18)

                    uniq_pids = list(dict.fromkeys([c["pid"] for c in curr_ch if c["pid"]]))
                    if uniq_pids:
                        sh_pts = pts / len(uniq_pids)
                        sh_wp = d_wp / len(uniq_pids)
                        for upid in uniq_pids:
                            rec = p_acc[upid]
                            rec["sc_cnt"] += 1
                            rec["pts"] += sh_pts
                            rec["wpa"] += sh_wp
                            if is_clutch:
                                rec["clutch_sc"] += 1
                                rec["clutch_wpa"] += sh_wp

                    curr_ch, curr_sq = [], None

            yr_matches += 1

        if yr_matches == 0:
            continue

        # Compile rows & compute position baselines (weighted by games played for clean baseline)
        yr_rows = []
        pos_totals = defaultdict(lambda: {"gp": 0, "pts": 0.0, "wpa": 0.0})

        for pbp_pid, d in p_acc.items():
            gp = len(d["gp"])
            if gp == 0:
                continue
            pos = d["pos"] or "UNKNOWN"
            pos_totals[pos]["gp"] += gp
            pos_totals[pos]["pts"] += d["pts"]
            pos_totals[pos]["wpa"] += d["wpa"]

            yr_rows.append({
                "pid": d["pid_web"],
                "name": d["name"],
                "team": d["team"],
                "pos": pos,
                "gp": gp,
                "sc": d["sc_cnt"],
                "pts": round(d["pts"], 3),
                "wpa": round(d["wpa"], 4),
                "csc": d["clutch_sc"],
                "cwpa": round(d["clutch_wpa"], 4),
                "rat": round(d["rat_sum"], 2),
                "af": round(d["af_sum"], 1),
            })

        pos_avgs = {
            pos: {
                "gp": t["gp"],
                "pts_pg": round(t["pts"] / t["gp"], 4) if t["gp"] else 0.0,
                "wpa_pg": round(t["wpa"] / t["gp"], 5) if t["gp"] else 0.0,
            }
            for pos, t in pos_totals.items()
        }

        seasons_out.append(yr)
        total_matches += yr_matches
        by_season[str(yr)] = yr_rows
        pos_avgs_by_season[str(yr)] = pos_avgs
        print(f"[{yr}] Compiled chain ratings for {len(yr_rows)} players across {yr_matches} matches.")

    payload = {
        "built_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        "seasons": seasons_out,
        "total_matches": total_matches,
        "by_season": by_season,
        "pos_avgs": pos_avgs_by_season,
    }

    out_path = WEB_DIR / "chain_ratings.json"
    tmp_path = out_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp_path, out_path)
    print(f"\n[Done] Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB) across {total_matches} matches.")


if __name__ == "__main__":
    main()