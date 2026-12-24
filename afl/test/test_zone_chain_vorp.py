from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr
from sklearn.linear_model import Ridge

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"

TEST_YEARS = [2025, 2026]


def main() -> None:
    chain_data = json.loads((WEB_DIR / "chain_ratings.json").read_text(encoding="utf-8"))
    zone_data = json.loads((WEB_DIR / "zones.json").read_text(encoding="utf-8"))

    for yr in TEST_YEARS:
        c_rows = chain_data["by_season"].get(str(yr), [])
        z_rows = zone_data["players_by_season"].get(str(yr), [])
        if not c_rows or not z_rows:
            print(f"[{yr}] Missing data in chain_ratings.json or zones.json.")
            continue

        z_map = {r["pid"]: r for r in z_rows}

        merged_rows = []
        for c in c_rows:
            pid = c.get("pid")
            if not pid or pid not in z_map:
                continue
            gp = c["gp"]
            if gp < 10 or c["rat"] <= 0:
                continue
            z = z_map[pid]
            tot_z = z["d50"] + z["dm"] + z["am"] + z["a50"]
            if tot_z <= 0:
                continue

            merged_rows.append({
                "pid": pid,
                "name": c["name"],
                "team": c["team"],
                "listed_pos": c["pos"],
                "dfs_pos": z["pos"] or "INT",
                "gp": gp,
                "pts_pg": c["pts"] / gp,
                "wpa_pg": c["wpa"] / gp,
                "sc_pg": z["sc"] / max(1, z["gp"]),
                "rat_pg": c["rat"] / gp,
                "af_pg": c["af"] / gp,
                "d50_pct": z["d50"] / tot_z,
                "dm_pct": z["dm"] / tot_z,
                "am_pct": z["am"] / tot_z,
                "a50_pct": z["a50"] / tot_z,
                "fpos": z["fpos"],
            })

        df = pd.DataFrame(merged_rows)
        if len(df) < 50:
            continue

        # 1. Fixed Listed Position VORP (previous champion)
        df["vorp_listed"] = df["pts_pg"] - df.groupby("listed_pos")["pts_pg"].transform("mean")

        # 2. Match-Day DFS Starting Position VORP (FB/HBFR/C/R/CHF/FF/INT)
        df["vorp_dfs_pos"] = df["pts_pg"] - df.groupby("dfs_pos")["pts_pg"].transform("mean")

        # 3. Continuous 4-Zone Regression Baseline (Ridge on [D50%, DM%, AM%, A50%], weighted by GP!)
        # Out-of-fold / LOO not even needed for 4 linear params on ~450 players, but tiny alpha prevents overfitting
        X_zones = df[["d50_pct", "dm_pct", "am_pct", "a50_pct"]].values
        y_pts = df["pts_pg"].values
        weights = df["gp"].values.astype(float)

        reg_z = Ridge(alpha=0.5, fit_intercept=True)
        reg_z.fit(X_zones, y_pts, sample_weight=weights)
        df["exp_pts_zone"] = reg_z.predict(X_zones)
        df["vorp_zone"] = df["pts_pg"] - df["exp_pts_zone"]

        # 4. Combined: 4-Zone Shares + Listed Position One-Hot (Hybrid Zone + Role!)
        pos_dummies = pd.get_dummies(df["listed_pos"], dtype=float).values
        X_hybrid = np.hstack([X_zones, pos_dummies])
        reg_h = Ridge(alpha=1.0, fit_intercept=True)
        reg_h.fit(X_hybrid, y_pts, sample_weight=weights)
        df["vorp_hybrid"] = df["pts_pg"] - reg_h.predict(X_hybrid)

        # Also check WPA with Zone-Baseline!
        y_wpa = df["wpa_pg"].values
        reg_wpa_z = Ridge(alpha=0.5, fit_intercept=True)
        reg_wpa_z.fit(X_zones, y_wpa, sample_weight=weights)
        df["wpa_vorp_zone"] = df["wpa_pg"] - reg_wpa_z.predict(X_zones)

        print(f"\n==================== {yr} BAKE-OFF vs OFFICIAL PLAYER RATINGS ('rat_pg') [n={len(df)}, min 10 GP] ====================")
        print(f"Zone Baseline Expected Chain Pts/G: intercept={reg_z.intercept_:+.2f} | "
              f"D50={reg_z.coef_[0]:+.2f} | DM={reg_z.coef_[1]:+.2f} | AM={reg_z.coef_[2]:+.2f} | A50={reg_z.coef_[3]:+.2f}")
        print(f"{'Model Variant':<36} | {'vs RAT r':>8} | {'vs RAT ρ':>8} | {'vs SC r':>8} | {'vs AF r':>8}")
        print("-" * 80)

        for col, label in [
            ("pts_pg", "A. Raw Chain Pts/G (No Adjust)"),
            ("vorp_listed", "B. Fixed Listed Pos VORP (Prev)"),
            ("vorp_dfs_pos", "C. Starting Lineup Pos VORP"),
            ("vorp_zone", "D. 4-Zone Regression VORP (NEW!)"),
            ("vorp_hybrid", "E. Hybrid Zone + Pos VORP"),
            ("wpa_vorp_zone", "F. 4-Zone WPA VORP (Clutch)"),
        ]:
            rp, _ = pearsonr(df[col], df["rat_pg"])
            rs, _ = spearmanr(df[col], df["rat_pg"])
            rsc, _ = pearsonr(df[col], df["sc_pg"])
            raf, _ = pearsonr(df[col], df["af_pg"])
            print(f"{label:<36} | {rp:+.3f}   | {rs:+.3f}   | {rsc:+.3f}   | {raf:+.3f}")

        if yr == 2025:
            print("\n=== 2025 TOP 15 — 4-ZONE REGRESSION VORP (D) ===")
            print(df.sort_values("vorp_zone", ascending=False).head(15)[
                ["name", "team", "listed_pos", "dfs_pos", "fpos", "pts_pg", "exp_pts_zone", "vorp_zone", "rat_pg", "sc_pg"]
            ].round(2).to_string(index=False))

            print("\n=== BIGGEST SANITY CHECK: Luke Parker & Cameron Zurhaar (Old Bias!) ===")
            check_sub = df[df["name"].isin(["Luke Parker", "Cameron Zurhaar", "Dayne Zorko", "Nick Daicos", "Marcus Bontempelli", "James Sicily"])]
            print(check_sub[["name", "listed_pos", "dfs_pos", "fpos", "vorp_listed", "vorp_zone", "rat_pg"]].round(2).to_string(index=False))


if __name__ == "__main__":
    main()