from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr
from tqdm import tqdm

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

EVAL_YEAR = 2025
POSS_OWN_TAGS = {
    "disposal", "kick", "handball", "mark",
    "contestedPossession", "uncontestedPossession",
    "groundBallGet", "possGain", "hitoutToAdvantage",
}


def eval_wp_formula(wp_cfg: dict, margin: float, est_rem: float, frac_rem: float, tot_pts: float) -> float:
    c = wp_cfg["coefficients"]
    intercept = wp_cfg["intercept"]
    margin_scaled = margin / math.sqrt(est_rem + 60.0)
    z = (
        intercept
        + c.get("margin_scaled", 5.738872) * margin_scaled
        + c.get("margin", -0.017096) * margin
        + c.get("frac_remaining", -0.222547) * frac_rem
        + c.get("total_pts", -0.000423) * tot_pts
    )
    return 1.0 / (1.0 + math.exp(-z))


def build_timelines(worm: dict, wp_cfg: dict):
    exp_q = 1830.0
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

    def wp_home_at(q: int, sec: int) -> float:
        if q not in q_arrays: return 0.5
        t_arr, h_arr, a_arr, q_dur = q_arrays[q]
        idx = max(0, min(np.searchsorted(t_arr, sec, side="right") - 1, len(t_arr) - 1))
        hs, aws = int(h_arr[idx]), int(a_arr[idx])
        est_rem = max((q_dur - sec) + (4 - q) * exp_q, 1.0)
        return eval_wp_formula(wp_cfg, hs - aws, est_rem, min(est_rem / exp_match, 1.0), hs + aws)

    return wp_home_at


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text())
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text())
    web_players = json.loads((WEB_DIR / "players.json").read_text())
    matches = json.loads((WEB_DIR / f"matches_{EVAL_YEAR}.json").read_text())
    worms = json.loads((WEB_DIR / f"worms_{EVAL_YEAR}.json").read_text())

    # Ground truth
    stats = json.loads((WEB_DIR / f"stats_{EVAL_YEAR}.json").read_text())
    fields = meta["row_fields"]
    rat_i, af_i, tog_i = fields.index("rat"), fields.index("af"), fields.index("tog")
    gt = defaultdict(lambda: {"name": "", "pos": "", "gp": 0, "rat": 0.0, "af": 0.0})
    for r in stats:
        if not r[tog_i] or r[tog_i] <= 0: continue
        p = web_players[r[0]]
        k = p[1].strip().lower()
        gt[k]["name"] = p[1]
        gt[k]["pos"] = p[2] or "UNKNOWN"
        gt[k]["gp"] += 1
        gt[k]["rat"] += float(r[rat_i] or 0.0)
        gt[k]["af"] += float(r[af_i] or 0.0)

    gt_df = pd.DataFrame([v for v in gt.values()])
    gt_df["rat_pg"] = gt_df["rat"] / gt_df["gp"]
    gt_df["af_pg"] = gt_df["af"] / gt_df["gp"]
    gt_df["short"] = gt_df["name"].apply(lambda x: f"{x.split()[0][0]}.{x.split()[-1]}".lower() if len(x.split()) >= 2 else x.lower())
    gt_unique = gt_df.drop_duplicates("short", keep=False)
    pos_map = dict(zip(gt_unique["short"], gt_unique["pos"]))

    # Accumulators
    p_info = {}
    p_gp = defaultdict(set)
    acc = defaultdict(lambda: defaultdict(float))

    for m, w in tqdm(zip(matches, worms), total=len(matches), desc="Refining Model 4"):
        if not w or not w.get("ev"): continue
        mid = str(m[0]).replace("CD_M", "").strip()
        p_path = RAW_PBP_DIR / f"{mid}.json"
        if not p_path.exists(): continue
        pbp = json.loads(p_path.read_text(encoding="utf-8"))
        mi = pbp.get("matchInfo", {})
        h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
        if h_sq is None or a_sq is None: continue

        wp_home_at = build_timelines(w, wp_cfg)
        for pl in pbp.get("players", []):
            pid = pl["playerId"]
            pname = pl.get("displayName") or f"{pl.get('firstname','')} {pl.get('surname','')}".strip()
            p_gp[pid].add(mid)
            if pid not in p_info:
                p_info[pid] = {"name": pname, "team": pl.get("squadName", ""), "pos": pos_map.get(pname.lower(), "UNKNOWN")}

        trxs = sorted(pbp.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))
        collapsed = []
        for trx in trxs:
            sq = trx.get("squadId")
            if sq not in (h_sq, a_sq): continue
            q, sec, pid = trx.get("period"), trx.get("periodSeconds"), trx.get("playerId")
            if q is None or sec is None or pid is None: continue
            stats_s = set(trx.get("stats") or [])
            if not stats_s: continue
            if collapsed and collapsed[-1]["q"] == q and collapsed[-1]["sec"] == sec and collapsed[-1]["sq"] == sq and collapsed[-1]["pid"] == pid:
                collapsed[-1]["stats"].update(stats_s)
            else:
                collapsed.append({"q": int(q), "sec": int(sec), "sq": sq, "pid": pid, "stats": stats_s})

        # Segment all chains
        chains = []
        curr_ch, curr_sq, prev_q = [], None, None
        for row in collapsed:
            if prev_q is not None and row["q"] != prev_q:
                if curr_ch: chains.append((curr_sq, curr_ch))
                curr_ch, curr_sq = [], None
            prev_q = row["q"]
            if row["stats"] & POSS_OWN_TAGS:
                if curr_sq is not None and row["sq"] != curr_sq:
                    if curr_ch: chains.append((curr_sq, curr_ch))
                    curr_ch = []
                curr_sq = row["sq"]
            curr_ch.append(row)
            if row["stats"] & {"goal", "behind"}:
                if curr_ch: chains.append((curr_sq, curr_ch))
                curr_ch, curr_sq = [], None
        if curr_ch: chains.append((curr_sq, curr_ch))

        for idx, (sq, ch) in enumerate(chains):
            last_s = ch[-1]["stats"]
            is_goal = "goal" in last_s
            is_behind = "behind" in last_s
            if not (is_goal or is_behind):
                continue

            pts = 6.0 if is_goal else 1.0
            is_home = (sq == h_sq)
            wp_s = wp_home_at(ch[0]["q"], max(0, ch[0]["sec"] - 1))
            wp_e = wp_home_at(ch[-1]["q"], ch[-1]["sec"] + 1)
            d_wp = (wp_e - wp_s) if is_home else ((1.0 - wp_e) - (1.0 - wp_s))
            d_wp = max(0.0, d_wp)

            # Unique players vs touch-count share
            touch_pids = [r["pid"] for r in ch if r["pid"]]
            uniq_pids = list(dict.fromkeys(touch_pids))
            if not uniq_pids:
                continue

            # Variant A: Equal split per unique player (WPA)
            sh_u_wp = d_wp / len(uniq_pids)
            for pid in uniq_pids:
                acc[pid]["wpa_uniq"] += sh_u_wp
                acc[pid]["pts_uniq"] += pts / len(uniq_pids)
                acc[pid]["sc_cnt"] += 1

            # Variant B: Proportional to touch count in chain (WPA & PTS)
            tot_t = len(touch_pids)
            for pid in touch_pids:
                acc[pid]["wpa_touch"] += d_wp / tot_t
                acc[pid]["pts_touch"] += pts / tot_t

            # Variant C: Turnover attribution (direct preceding chain ended in turnover/clanger)
            if idx > 0:
                prev_sq, prev_ch = chains[idx - 1]
                if prev_sq != sq and prev_ch[-1]["q"] == ch[0]["q"]:
                    if 0 <= (ch[0]["sec"] - prev_ch[-1]["sec"]) <= 35:
                        to_pid = None
                        for r in reversed(prev_ch):
                            if r["stats"] & {"turnover", "clanger"}:
                                to_pid = r["pid"]
                                break
                        if to_pid:
                            acc[to_pid]["to_wp_pen"] -= d_wp
                            acc[to_pid]["to_pts_pen"] -= pts

    rows = []
    for pid, info in p_info.items():
        gp = len(p_gp[pid])
        if gp < 10 or info["pos"] == "UNKNOWN":
            continue
        a = acc[pid]
        rows.append({
            "short": info["name"].lower(),
            "team": info["team"],
            "pos": info["pos"],
            "gp": gp,
            "wpa_uniq_pg": a["wpa_uniq"] / gp,
            "wpa_touch_pg": a["wpa_touch"] / gp,
            "pts_uniq_pg": a["pts_uniq"] / gp,
            "pts_touch_pg": a["pts_touch"] / gp,
            "net_wpa_uniq_pg": (a["wpa_uniq"] + a["to_wp_pen"]) / gp,
            "net_pts_uniq_pg": (a["pts_uniq"] + a["to_pts_pen"]) / gp,
            "net_pts_touch_pg": (a["pts_touch"] + a["to_pts_pen"]) / gp,
        })

    df = pd.DataFrame(rows)
    # Apply Position-VORP to every variant
    variants = ["wpa_uniq_pg", "wpa_touch_pg", "pts_uniq_pg", "pts_touch_pg", "net_wpa_uniq_pg", "net_pts_uniq_pg", "net_pts_touch_pg"]
    for v in variants:
        df[v + "_vorp"] = df[v] - df.groupby("pos")[v].transform("mean")

    merged = df.merge(gt_unique[["short", "name", "rat_pg", "af_pg"]], on="short", how="inner")

    print(f"\n=== 2025 BENCHMARK vs OFFICIAL PLAYER RATINGS ('rat_pg') [n={len(merged)}, min 10 GP] ===")
    print(f"{'Variant':<34} | {'Raw r':>7} | {'VORP r':>7} | {'VORP ρ':>7} | {'vs AF r':>7}")
    print("-" * 76)
    best_col = None
    best_r = -1
    for v in variants:
        r_raw, _ = pearsonr(merged[v], merged["rat_pg"])
        r_vorp, _ = pearsonr(merged[v + "_vorp"], merged["rat_pg"])
        rho_vorp, _ = spearmanr(merged[v + "_vorp"], merged["rat_pg"])
        r_af, _ = pearsonr(merged[v + "_vorp"], merged["af_pg"])
        print(f"{v:<34} | {r_raw:+.3f}  | {r_vorp:+.3f}  | {rho_vorp:+.3f}  | {r_af:+.3f}")
        if r_vorp > best_r:
            best_r = r_vorp
            best_col = v + "_vorp"

    print(f"\n=== TOP 15 OVERALL — BEST VARIANT: {best_col} ===")
    print(merged.sort_values(best_col, ascending=False).head(15)[
        ["name", "team", "pos", "gp", best_col, "rat_pg"]
    ].round(3).to_string(index=False))

    print(f"\n=== TOP 5 BY POSITION GROUP ({best_col}) ===")
    for pos in ["MIDFIELDER", "KEY_FORWARD", "MEDIUM_FORWARD", "MEDIUM_DEFENDER", "KEY_DEFENDER", "RUCK"]:
        sub = merged[merged["pos"] == pos].sort_values(best_col, ascending=False).head(5)
        if not sub.empty:
            print(f"\n-- {pos} --")
            print(sub[["name", "team", "gp", best_col, "rat_pg"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()