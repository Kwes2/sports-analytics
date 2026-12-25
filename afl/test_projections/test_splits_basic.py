from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"

START_YEAR = 2012
RECENT_YEAR = 2023

TEAM_STATE = {
    "Adelaide Crows": "SA",
    "Port Adelaide": "SA",
    "Brisbane Lions": "QLD",
    "Gold Coast SUNS": "QLD",
    "Fremantle": "WA",
    "West Coast Eagles": "WA",
    "GWS GIANTS": "NSW",
    "Sydney Swans": "NSW",
    "Carlton": "VIC",
    "Collingwood": "VIC",
    "Essendon": "VIC",
    "Geelong Cats": "VIC",
    "Hawthorn": "VIC",
    "Melbourne": "VIC",
    "North Melbourne": "VIC",
    "Richmond": "VIC",
    "St Kilda": "VIC",
    "Western Bulldogs": "VIC",
}

VENUE_RULES = [
    # VIC
    ("m.c.g", "VIC"), ("mcg", "VIC"), ("melbourne cricket", "VIC"),
    ("marvel", "VIC"), ("etihad", "VIC"), ("docklands", "VIC"),
    ("gmhba", "VIC"), ("simonds", "VIC"), ("kardinia", "VIC"), ("skilled", "VIC"),
    ("mars stadium", "VIC"), ("eureka", "VIC"), ("ikon", "VIC"), ("princes park", "VIC"),
    ("whitten", "VIC"), ("punt road", "VIC"), ("victoria park", "VIC"),
    # WA
    ("optus", "WA"), ("perth stadium", "WA"), ("domain", "WA"),
    ("patersons", "WA"), ("subiaco", "WA"),
    # SA
    ("adelaide oval", "SA"), ("aami", "SA"), ("football park", "SA"),
    ("norwood", "SA"), ("mount barker", "SA"), ("summit sport", "SA"), ("adelaide hills", "SA"),
    # NSW
    ("s.c.g", "NSW"), ("scg", "NSW"), ("sydney cricket", "NSW"),
    ("engie", "NSW"), ("giants", "NSW"), ("spotless", "NSW"), ("showground", "NSW"),
    ("anz stadium", "NSW"), ("accor", "NSW"), ("stadium australia", "NSW"),
    ("blacktown", "NSW"), ("coffs harbour", "NSW"), ("north sydney", "NSW"), ("henson", "NSW"),
    # QLD
    ("gabba", "QLD"), ("brisbane cricket", "QLD"),
    ("people first", "QLD"), ("heritage bank", "QLD"), ("metricon", "QLD"), ("carrara", "QLD"),
    ("cazaly", "QLD"), ("riverway", "QLD"), ("brighton homes", "QLD"), ("springfield", "QLD"),
    # TAS
    ("blundstone", "TAS"), ("bellerive", "TAS"), ("ninja", "TAS"),
    ("utas", "TAS"), ("university of tasmania", "TAS"), ("aurora", "TAS"), ("york park", "TAS"),
    # ACT
    ("manuka", "ACT"), ("unsw canberra", "ACT"), ("startrack", "ACT"),
    # NT
    ("tio stadium", "NT"), ("marrara", "NT"), ("traeger", "NT"),
    # INTL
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
            "Disp/100TOG": round(float((sub["disp"] / sub["tog"] * 100.0).mean()), 2),
            "LOO_Disp_Diff": round(float(np.mean(res)), 3),
            "SE": round(se, 3),
            "LOO_TOG_Diff": round(float(sub["tog_loo_resid"].mean()), 2),
            "LOO_Rate_Diff": round(float(sub["rate_loo_resid"].mean()), 3),
            "Win%": round(float((sub["res"] == 1).mean() * 100.0), 1),
        })
    return pd.DataFrame(rows)


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text(encoding="utf-8"))
    players = json.loads((WEB_DIR / "players.json").read_text(encoding="utf-8"))

    fields = meta["row_fields"]
    tog_i = fields.index("tog")
    disp_i = fields.index("disp")

    seasons = [y for y in meta["seasons"] if y >= START_YEAR]
    records = []

    for yr in seasons:
        stats_path = WEB_DIR / f"stats_{yr}.json"
        if not stats_path.exists():
            continue
        stats = json.loads(stats_path.read_text(encoding="utf-8"))

        for r in stats:
            tog = r[tog_i]
            disp = r[disp_i]
            if tog is None or tog <= 0 or disp is None:
                continue

            team_name = meta["teams"][r[3]] if r[3] >= 0 else ""
            opp_name = meta["teams"][r[4]] if r[4] >= 0 else ""
            venue_name = meta["venues"][r[5]] if r[5] >= 0 else ""
            t_state = TEAM_STATE.get(team_name, "UNKNOWN")
            v_state = get_venue_state(venue_name)

            records.append({
                "season": yr,
                "p_idx": r[0],
                "pos_grp": pos_group(players[r[0]][2]),
                "team": team_name,
                "opp": opp_name,
                "venue": venue_name,
                "t_state": t_state,
                "v_state": v_state,
                "is_home": int(r[6]),
                "is_final": int(r[7]),
                "res": r[8],
                "margin": r[9],
                "disp": float(disp),
                "tog": float(tog),
                "rate100": float(disp) / float(tog) * 100.0,
            })

    df = pd.DataFrame(records)

    # Flag any unmapped venues or teams before filtering
    unk_venues = df[df["v_state"] == "UNKNOWN"]["venue"].value_counts()
    if not unk_venues.empty:
        print("=== WARNING: Unmapped Venues ===")
        print(unk_venues.to_string())
        print()

    # Compute Leave-One-Out (LOO) player-season baselines (require >= 2 games in season)
    grp = df.groupby(["season", "p_idx"])
    df["s_gp"] = grp["disp"].transform("count")
    df = df[df["s_gp"] >= 2].copy()

    grp = df.groupby(["season", "p_idx"])
    for col, resid_col in [("disp", "disp_loo_resid"), ("tog", "tog_loo_resid"), ("rate100", "rate_loo_resid")]:
        s_sum = grp[col].transform("sum")
        loo_mean = (s_sum - df[col]) / (df["s_gp"] - 1)
        df[resid_col] = df[col] - loo_mean

    df["ha_label"] = np.where(df["is_home"] == 1, "Home", "Away")

    valid_state = (df["t_state"] != "UNKNOWN") & (df["v_state"] != "UNKNOWN")
    df["travel_label"] = np.where(
        ~valid_state, "Unknown",
        np.where(df["t_state"] == df["v_state"], "In-State", "Interstate")
    )
    df["quad_label"] = df["ha_label"] + " + " + df["travel_label"]

    print(f"Loaded {len(df):,} player-games ({seasons[0]}–{seasons[-1]}, TOG > 0, >=2 GP in season)\n")

    # =========================================================================
    # 1. HOME vs AWAY
    # =========================================================================
    print("=== 1. HOME vs AWAY (All Seasons) ===")
    print(summarize_group(df, "ha_label", ["Home", "Away"]).to_string(index=False))

    print("\n=== 1b. HOME vs AWAY BY POSITION (LOO Disp Diff) ===")
    ha_pos = (
        df.groupby(["pos_grp", "ha_label"])["disp_loo_resid"]
        .agg(["count", "mean"])
        .unstack("ha_label")
    )
    ha_pos_out = pd.DataFrame({
        "N_Home": ha_pos["count"]["Home"],
        "N_Away": ha_pos["count"]["Away"],
        "Home_Diff": ha_pos["mean"]["Home"].round(3),
        "Away_Diff": ha_pos["mean"]["Away"].round(3),
        "Home_Edge": (ha_pos["mean"]["Home"] - ha_pos["mean"]["Away"]).round(3),
    })
    print(ha_pos_out.to_string())

    # =========================================================================
    # 2. IN-STATE vs INTERSTATE (+ 2x2 Breakdown)
    # =========================================================================
    st_df = df[df["travel_label"] != "Unknown"].copy()
    print("\n=== 2. IN-STATE vs INTERSTATE ===")
    print(summarize_group(st_df, "travel_label", ["In-State", "Interstate"]).to_string(index=False))

    print("\n=== 2b. 2x2 MATRIX: HOME/AWAY x IN-STATE/INTERSTATE ===")
    print(summarize_group(
        st_df, "quad_label",
        ["Home + In-State", "Away + In-State", "Home + Interstate", "Away + Interstate"]
    ).to_string(index=False))

    print("\n=== 2c. IN-STATE vs INTERSTATE BY TEAM HOME STATE (LOO Disp Diff) ===")
    ts_tbl = (
        st_df.groupby(["t_state", "travel_label"])["disp_loo_resid"]
        .agg(["count", "mean"])
        .unstack("travel_label")
    )
    ts_out = pd.DataFrame({
        "N_InState": ts_tbl["count"]["In-State"],
        "N_Interstate": ts_tbl["count"]["Interstate"],
        "InState_Diff": ts_tbl["mean"]["In-State"].round(3),
        "Interstate_Diff": ts_tbl["mean"]["Interstate"].round(3),
        "Travel_Drop": (ts_tbl["mean"]["In-State"] - ts_tbl["mean"]["Interstate"]).round(3),
    }).sort_values("Travel_Drop", ascending=False)
    print(ts_out.to_string())

    # =========================================================================
    # 3. VS TEAM (Opponent Disposal Concession)
    # =========================================================================
    print(f"\n=== 3. VS OPPONENT TEAM — ALL-TIME ({seasons[0]}–{seasons[-1]}) vs RECENT ({RECENT_YEAR}–{seasons[-1]}) ===")
    all_opp = summarize_group(df, "opp").rename(columns={
        "N": "N_All", "Raw_Disp": "Raw_All", "LOO_Disp_Diff": "Diff_All", "LOO_Rate_Diff": "Rate_All"
    })[["opp", "N_All", "Raw_All", "Diff_All", "Rate_All"]]

    rec_df = df[df["season"] >= RECENT_YEAR]
    rec_opp = summarize_group(rec_df, "opp").rename(columns={
        "N": "N_Rec", "Raw_Disp": "Raw_Rec", "LOO_Disp_Diff": "Diff_Rec", "LOO_Rate_Diff": "Rate_Rec"
    })[["opp", "N_Rec", "Raw_Rec", "Diff_Rec", "Rate_Rec"]]

    opp_merged = all_opp.merge(rec_opp, on="opp", how="outer").sort_values("Diff_Rec", ascending=False)
    print(opp_merged.to_string(index=False))

    print(f"\n=== 3b. RECENT ({RECENT_YEAR}–{seasons[-1]}) VS TEAM BY POSITION (LOO Disp Diff) ===")
    pos_opp = (
        rec_df[rec_df["pos_grp"].isin(["MIDFIELDER", "DEFENDER", "FORWARD", "RUCK"])]
        .groupby(["opp", "pos_grp"])["disp_loo_resid"]
        .mean()
        .unstack("pos_grp")
        .round(2)
    )
    pos_opp["All_Pos"] = rec_df.groupby("opp")["disp_loo_resid"].mean().round(2)
    print(pos_opp.sort_values("All_Pos", ascending=False).to_string())


if __name__ == "__main__":
    main()