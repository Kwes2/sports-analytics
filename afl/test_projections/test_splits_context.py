from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"

START_YEAR = 2012

TEAM_STATE = {
    "Adelaide Crows": "SA", "Port Adelaide": "SA",
    "Brisbane Lions": "QLD", "Gold Coast SUNS": "QLD",
    "Fremantle": "WA", "West Coast Eagles": "WA",
    "GWS GIANTS": "NSW", "Sydney Swans": "NSW",
    "Carlton": "VIC", "Collingwood": "VIC", "Essendon": "VIC",
    "Geelong Cats": "VIC", "Hawthorn": "VIC", "Melbourne": "VIC",
    "North Melbourne": "VIC", "Richmond": "VIC", "St Kilda": "VIC",
    "Western Bulldogs": "VIC",
}

VENUE_RULES = [
    ("m.c.g", "VIC"), ("mcg", "VIC"), ("melbourne cricket", "VIC"),
    ("marvel", "VIC"), ("etihad", "VIC"), ("docklands", "VIC"),
    ("gmhba", "VIC"), ("simonds", "VIC"), ("kardinia", "VIC"), ("skilled", "VIC"),
    ("mars stadium", "VIC"), ("eureka", "VIC"), ("ikon", "VIC"), ("princes park", "VIC"),
    ("whitten", "VIC"), ("punt road", "VIC"), ("victoria park", "VIC"),
    ("optus", "WA"), ("perth stadium", "WA"), ("domain", "WA"),
    ("patersons", "WA"), ("subiaco", "WA"), ("hands oval", "WA"),
    ("adelaide oval", "SA"), ("aami", "SA"), ("football park", "SA"),
    ("norwood", "SA"), ("mount barker", "SA"), ("summit sport", "SA"),
    ("adelaide hills", "SA"), ("barossa", "SA"),
    ("s.c.g", "NSW"), ("scg", "NSW"), ("sydney cricket", "NSW"),
    ("engie", "NSW"), ("giants", "NSW"), ("spotless", "NSW"), ("showground", "NSW"),
    ("anz stadium", "NSW"), ("accor", "NSW"), ("stadium australia", "NSW"),
    ("blacktown", "NSW"), ("coffs harbour", "NSW"), ("north sydney", "NSW"), ("henson", "NSW"),
    ("gabba", "QLD"), ("brisbane cricket", "QLD"),
    ("people first", "QLD"), ("heritage bank", "QLD"), ("metricon", "QLD"), ("carrara", "QLD"),
    ("cazaly", "QLD"), ("riverway", "QLD"), ("brighton homes", "QLD"), ("springfield", "QLD"),
    ("blundstone", "TAS"), ("bellerive", "TAS"), ("ninja", "TAS"),
    ("utas", "TAS"), ("university of tasmania", "TAS"), ("aurora", "TAS"), ("york park", "TAS"),
    ("manuka", "ACT"), ("unsw canberra", "ACT"), ("startrack", "ACT"),
    ("tio stadium", "NT"), ("marrara", "NT"), ("traeger", "NT"),
    ("jiangwan", "INTL"), ("shanghai", "INTL"), ("westpac", "INTL"), ("sky stadium", "INTL"), ("wellington", "INTL"),
]


def get_venue_state(venue_name: str) -> str:
    v = str(venue_name or "").strip().lower()
    for substr, st in VENUE_RULES:
        if substr in v:
            return st
    return "UNKNOWN"


def pos_group(pos: str) -> str:
    p = str(pos or "").upper()
    if "RUCK" in p:
        return "RUCK"
    if "DEFENDER" in p:
        return "DEFENDER"
    if "FORWARD" in p and "MIDFIELDER" not in p:
        return "FORWARD"
    if "MIDFIELDER" in p:
        return "MIDFIELDER"
    return "OTHER"


def summarize_group(df: pd.DataFrame, group_col: str, order: list[str] | None = None) -> pd.DataFrame:
    keys = order if order is not None else sorted(df[group_col].dropna().unique().tolist())
    rows = []
    for k in keys:
        sub = df[df[group_col] == k]
        if sub.empty:
            continue
        n = len(sub)
        res = sub["disp_loo_resid"].to_numpy(dtype=float)
        se = float(np.std(res, ddof=1) / np.sqrt(n)) if n > 1 else 0.0
        rows.append({
            group_col: k,
            "N": n,
            "Raw_Disp": round(float(sub["disp"].mean()), 2),
            "Avg_TOG%": round(float(sub["tog"].mean()), 1),
            "LOO_Disp_Diff": round(float(np.mean(res)), 3),
            "SE": round(se, 3),
            "LOO_TOG_Diff": round(float(sub["tog_loo_resid"].mean()), 2),
            "LOO_Rate_Diff": round(float(sub["rate_loo_resid"].mean()), 3),
            "Win%": round(float((sub["res"] == 1).mean() * 100.0), 1),
        })
    return pd.DataFrame(rows)


def pos_pivot(df: pd.DataFrame, row_col: str, order: list[str]) -> pd.DataFrame:
    sub = df[df["pos_grp"].isin(["DEFENDER", "FORWARD", "MIDFIELDER", "RUCK"])]
    piv = sub.groupby([row_col, "pos_grp"])["disp_loo_resid"].mean().unstack("pos_grp")
    piv["All_Pos"] = df.groupby(row_col)["disp_loo_resid"].mean()
    piv = piv.reindex([k for k in order if k in piv.index])
    return piv.round(3)


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text(encoding="utf-8"))
    players = json.loads((WEB_DIR / "players.json").read_text(encoding="utf-8"))
    fields = meta["row_fields"]
    tog_i = fields.index("tog")
    disp_i = fields.index("disp")

    seasons = [y for y in meta["seasons"] if y >= START_YEAR]

    # =========================================================================
    # PASS 1: Build Chronological Pre-Game Elo + Team Rest Days from matches
    # =========================================================================
    elo = defaultdict(lambda: 1500.0)
    match_ctx: dict[tuple[int, int], dict] = {}
    elo_correct, elo_total = 0, 0

    for yr in seasons:
        matches_path = WEB_DIR / f"matches_{yr}.json"
        if not matches_path.exists():
            continue
        matches = json.loads(matches_path.read_text(encoding="utf-8"))

        # Regress Elos 20% toward 1500 between seasons
        if yr > seasons[0]:
            for t in list(elo.keys()):
                elo[t] = 0.80 * elo[t] + 0.20 * 1500.0

        # Track each team's previous game date in this season
        last_team_date: dict[int, date] = {}

        # Process chronologically by (date, m_idx)
        indexed = sorted(enumerate(matches), key=lambda x: (x[1][1], x[0]))
        for m_idx, m in indexed:
            dt = date.fromisoformat(m[1])
            v_idx, ht, at = m[4], m[5], m[6]
            hs, aws = m[9], m[12]

            h_rest = (dt - last_team_date[ht]).days if ht in last_team_date else None
            a_rest = (dt - last_team_date[at]).days if at in last_team_date else None
            last_team_date[ht] = dt
            last_team_date[at] = dt

            ht_name = meta["teams"][ht] if ht >= 0 else ""
            at_name = meta["teams"][at] if at >= 0 else ""
            v_name = meta["venues"][v_idx] if v_idx >= 0 else ""
            v_st = get_venue_state(v_name)
            h_in = (TEAM_STATE.get(ht_name) == v_st) and (v_st != "UNKNOWN")
            a_in = (TEAM_STATE.get(at_name) == v_st) and (v_st != "UNKNOWN")

            # Home ground advantage: +35 Elo if Home is in-state & Away is interstate,
            # +15 if neutral/same-state home team, 0 if Home is interstate & Away is in-state
            if h_in and not a_in:
                hga = 35.0
            elif not h_in and a_in:
                hga = 0.0
            else:
                hga = 15.0

            h_elo, a_elo = elo[ht], elo[at]
            exp_h = 1.0 / (1.0 + 10.0 ** ((a_elo - (h_elo + hga)) / 400.0))

            match_ctx[(yr, m_idx)] = {
                "exp_home_wp": exp_h,
                "h_elo": h_elo,
                "a_elo": a_elo,
                "h_rest": h_rest,
                "a_rest": a_rest,
            }

            if hs is not None and aws is not None:
                if yr > seasons[0] and hs != aws:
                    elo_total += 1
                    if (exp_h > 0.5) == (hs > aws):
                        elo_correct += 1

                margin = float(hs - aws)
                act_h = 1.0 if margin > 0 else (0.0 if margin < 0 else 0.5)
                mov = math.log(abs(margin) + 1.0) * (2.2 / ((abs(h_elo - a_elo) * 0.002) + 2.2))
                k = 24.0 * max(0.6, min(2.5, mov))
                delta = k * (act_h - exp_h)
                elo[ht] += delta
                elo[at] -= delta

    print(f"Pre-Game Elo Accuracy ({seasons[0]+1}–{seasons[-1]}): {elo_correct / max(1, elo_total) * 100:.2f}% ({elo_total:,} matches)\n")

    # =========================================================================
    # PASS 2: Load Player Stats + Attach Context & Player Layoff Gap
    # =========================================================================
    records = []
    for yr in seasons:
        stats_path = WEB_DIR / f"stats_{yr}.json"
        if not stats_path.exists():
            continue
        stats = json.loads(stats_path.read_text(encoding="utf-8"))

        # Track each player's previous played date within season for layoff check
        p_dates: dict[int, list[tuple[date, dict]]] = defaultdict(list)
        for r in stats:
            tog = r[tog_i]
            disp = r[disp_i]
            if tog is None or tog <= 0 or disp is None:
                continue

            m_idx = r[1]
            ctx = match_ctx.get((yr, m_idx))
            if not ctx:
                continue

            dt = date.fromisoformat(r[2])
            is_home = int(r[6])
            t_rest = ctx["h_rest"] if is_home == 1 else ctx["a_rest"]
            o_rest = ctx["a_rest"] if is_home == 1 else ctx["h_rest"]
            exp_wp = ctx["exp_home_wp"] if is_home == 1 else (1.0 - ctx["exp_home_wp"])

            p_dates[r[0]].append((dt, {
                "season": yr,
                "p_idx": r[0],
                "dt": dt,
                "pos_grp": pos_group(players[r[0]][2]),
                "is_home": is_home,
                "res": r[8],
                "margin": r[9],
                "r_std": r[11],
                "r_r20": r[12],
                "t_rest": t_rest,
                "o_rest": o_rest,
                "exp_wp": exp_wp,
                "disp": float(disp),
                "tog": float(tog),
                "rate100": float(disp) / float(tog) * 100.0,
            }))

        for p_idx, items in p_dates.items():
            items.sort(key=lambda x: x[0])
            for i, (dt, rec) in enumerate(items):
                rec["p_gap"] = (dt - items[i - 1][0]).days if i > 0 else None
                records.append(rec)

    df = pd.DataFrame(records)

    # Leave-One-Out (LOO) player-season residuals
    grp = df.groupby(["season", "p_idx"])
    df["s_gp"] = grp["disp"].transform("count")
    df = df[df["s_gp"] >= 2].copy()
    grp = df.groupby(["season", "p_idx"])
    for col, rcol in [("disp", "disp_loo_resid"), ("tog", "tog_loo_resid"), ("rate100", "rate_loo_resid")]:
        s_sum = grp[col].transform("sum")
        df[rcol] = df[col] - (s_sum - df[col]) / (df["s_gp"] - 1)

    # =========================================================================
    # 1. REST DAYS
    # =========================================================================
    rest_df = df[df["t_rest"].notna() & (df["t_rest"] <= 17)].copy()
    rest_df["rest_bucket"] = pd.cut(
        rest_df["t_rest"],
        bins=[0, 5, 6, 7, 10, 17],
        labels=["<=5d (Short)", "6d", "7d (Std)", "8-10d (Long)", "11-17d (Bye)"],
    ).astype(str)
    rest_order = ["<=5d (Short)", "6d", "7d (Std)", "8-10d (Long)", "11-17d (Bye)"]

    print("=== 1. TEAM REST DAYS ===")
    print(summarize_group(rest_df, "rest_bucket", rest_order).to_string(index=False))

    print("\n=== 1b. TEAM REST DAYS BY POSITION (LOO Disp Diff) ===")
    print(pos_pivot(rest_df, "rest_bucket", rest_order).to_string())

    # Rest Differential (excluding bye weeks > 10d for clean comparison)
    rd_df = df[df["t_rest"].notna() & df["o_rest"].notna() & (df["t_rest"] <= 10) & (df["o_rest"] <= 10)].copy()
    rd_df["rest_diff"] = rd_df["t_rest"] - rd_df["o_rest"]
    rd_df["rd_bucket"] = pd.cut(
        rd_df["rest_diff"],
        bins=[-99, -2, -1, 0, 1, 99],
        labels=["-2d+ Disadv", "-1d Disadv", "0d Equal", "+1d Adv", "+2d+ Adv"],
    ).astype(str)
    rd_order = ["-2d+ Disadv", "-1d Disadv", "0d Equal", "+1d Adv", "+2d+ Adv"]

    print("\n=== 1c. REST DIFFERENTIAL (Team Rest - Opp Rest, Non-Bye <=10d) ===")
    print(summarize_group(rd_df, "rd_bucket", rd_order).to_string(index=False))

    # Player Layoff Return (player missed games vs played last team match)
    lay_df = df[df["t_rest"].notna() & df["p_gap"].notna() & (df["t_rest"] <= 10)].copy()
    lay_df["layoff_bucket"] = np.where(
        lay_df["p_gap"] <= lay_df["t_rest"] + 1, "Played Prev Game",
        np.where(lay_df["p_gap"] <= 21, "Missed 1-2 Wks (12-21d)", "Long Layoff (22d+)")
    )
    print("\n=== 1d. PLAYER IN-SEASON LAYOFF / RETURN ===")
    print(summarize_group(
        lay_df, "layoff_bucket",
        ["Played Prev Game", "Missed 1-2 Wks (12-21d)", "Long Layoff (22d+)"]
    ).to_string(index=False))

    # =========================================================================
    # 2. OPPONENT LADDER STRENGTH (r_r20 & r_std)
    # =========================================================================
    r20_df = df[df["r_r20"].notna()].copy()
    r20_df["opp_tier_r20"] = pd.cut(
        r20_df["r_r20"],
        bins=[0, 4, 8, 14, 18],
        labels=["Top 4 (1-4)", "5-8", "9-14", "Bot 4 (15-18)"],
    ).astype(str)
    tier_order = ["Top 4 (1-4)", "5-8", "9-14", "Bot 4 (15-18)"]

    print("\n=== 2. OPPONENT STRENGTH — ROLLING LAST 20 RANK (r_r20) ===")
    print(summarize_group(r20_df, "opp_tier_r20", tier_order).to_string(index=False))

    print("\n=== 2b. OPPONENT STRENGTH (r_r20) BY POSITION (LOO Disp Diff) ===")
    print(pos_pivot(r20_df, "opp_tier_r20", tier_order).to_string())

    std_df = df[df["r_std"].notna()].copy()
    std_df["opp_tier_std"] = pd.cut(
        std_df["r_std"],
        bins=[0, 4, 8, 14, 18],
        labels=["Top 4 (1-4)", "5-8", "9-14", "Bot 4 (15-18)"],
    ).astype(str)
    print("\n=== 2c. OPPONENT STRENGTH — CURRENT LADDER AT MATCH TIME (r_std) ===")
    print(summarize_group(std_df, "opp_tier_std", tier_order).to_string(index=False))

    # =========================================================================
    # 3. PRE-GAME WIN / LOSS EXPECTATION (Elo WP, 2013-2026) vs ACTUAL RESULT
    # =========================================================================
    wp_df = df[df["season"] > seasons[0]].copy()
    wp_df["wp_bucket"] = pd.cut(
        wp_df["exp_wp"],
        bins=[0.0, 0.30, 0.42, 0.58, 0.70, 1.01],
        labels=["Heavy Dog (<30%)", "Underdog (30-42%)", "Toss-Up (42-58%)", "Favorite (58-70%)", "Heavy Fav (>70%)"],
        include_lowest=True,
    ).astype(str)
    wp_order = ["Heavy Dog (<30%)", "Underdog (30-42%)", "Toss-Up (42-58%)", "Favorite (58-70%)", "Heavy Fav (>70%)"]

    print(f"\n=== 3. PRE-GAME WIN EXPECTATION (Elo WP, {seasons[0]+1}–{seasons[-1]}) ===")
    print(summarize_group(wp_df, "wp_bucket", wp_order).to_string(index=False))

    print("\n=== 3b. PRE-GAME WIN EXPECTATION BY POSITION (LOO Disp Diff) ===")
    print(pos_pivot(wp_df, "wp_bucket", wp_order).to_string())

    # Sanity reference: Actual Result + Margin buckets
    act_df = wp_df[wp_df["margin"].notna()].copy()
    act_df["act_margin_bucket"] = pd.cut(
        act_df["margin"],
        bins=[-999, -30, -1, 0, 29, 999],
        labels=["Big Loss (<=-30)", "Close Loss (-29..-1)", "Draw (0)", "Close Win (+1..+29)", "Big Win (>=+30)"],
    ).astype(str)
    act_order = ["Big Loss (<=-30)", "Close Loss (-29..-1)", "Draw (0)", "Close Win (+1..+29)", "Big Win (>=+30)"]

    print("\n=== 3c. ACTUAL MATCH OUTCOME REFERENCE BY POSITION (LOO Disp Diff) ===")
    print(pos_pivot(act_df, "act_margin_bucket", act_order).to_string())


if __name__ == "__main__":
    main()