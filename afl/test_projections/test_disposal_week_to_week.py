from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"

START_YEAR = 2012
MAX_GAP_DAYS = 11  # True week-to-week (e.g. Sun -> Thu = 4d, Thu -> Sun = 10d)


def safe_corr(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    if len(x) < 5 or np.std(x) == 0 or np.std(y) == 0:
        return float("nan"), float("nan")
    rp, _ = pearsonr(x, y)
    rs, _ = spearmanr(x, y)
    return float(rp), float(rs)


def summarize_buckets(df: pd.DataFrame, bucket_col: str, order: list[str]) -> pd.DataFrame:
    rows = []
    for b in order:
        sub = df[df[bucket_col] == b]
        if sub.empty:
            continue
        x = sub["w1_disp"].to_numpy(dtype=float)
        y = sub["w2_disp"].to_numpy(dtype=float)
        rp, rs = safe_corr(x, y)
        rows.append({
            "Bucket": b,
            "N": len(sub),
            "Share%": round(len(sub) / len(df) * 100, 1),
            "WkN_Avg": round(float(np.mean(x)), 2),
            "WkN1_Avg": round(float(np.mean(y)), 2),
            "WkN1_Med": round(float(np.median(y)), 1),
            "Delta": round(float(np.mean(y) - np.mean(x)), 2),
            "WkN1_SD": round(float(np.std(y, ddof=1)) if len(y) > 1 else 0.0, 2),
            "Within_r": round(rp, 3) if not np.isnan(rp) else np.nan,
            "Within_rho": round(rs, 3) if not np.isnan(rs) else np.nan,
        })
    return pd.DataFrame(rows)


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text(encoding="utf-8"))
    players = json.loads((WEB_DIR / "players.json").read_text(encoding="utf-8"))

    fields = meta["row_fields"]
    tog_i = fields.index("tog")
    disp_i = fields.index("disp")

    seasons = [y for y in meta["seasons"] if y >= START_YEAR]
    pairs = []

    for yr in seasons:
        stats_path = WEB_DIR / f"stats_{yr}.json"
        matches_path = WEB_DIR / f"matches_{yr}.json"
        if not stats_path.exists() or not matches_path.exists():
            continue

        stats = json.loads(stats_path.read_text(encoding="utf-8"))
        matches = json.loads(matches_path.read_text(encoding="utf-8"))

        by_player: dict[int, list[dict]] = defaultdict(list)
        for r in stats:
            tog = r[tog_i]
            disp = r[disp_i]
            if tog is None or tog <= 0 or disp is None:
                continue
            p_idx = r[0]
            m_idx = r[1]
            d_str = r[2]
            m = matches[m_idx]
            by_player[p_idx].append({
                "dt": date.fromisoformat(d_str),
                "date": d_str,
                "round_num": m[2],
                "tog": float(tog),
                "disp": float(disp),
            })

        for p_idx, logs in by_player.items():
            logs.sort(key=lambda g: g["dt"])
            pos = players[p_idx][2] or "UNKNOWN"

            # Track player's prior season-to-date average (expanding, no leakage)
            prior_disps: list[float] = []
            for i in range(len(logs) - 1):
                g1 = logs[i]
                g2 = logs[i + 1]
                prior_disps.append(g1["disp"])
                gap = (g2["dt"] - g1["dt"]).days

                if 1 <= gap <= MAX_GAP_DAYS:
                    # Prior avg BEFORE g1 (require >= 3 prior games for residual check)
                    prior_avg = float(np.mean(prior_disps[:-1])) if len(prior_disps) >= 4 else np.nan
                    pairs.append({
                        "season": yr,
                        "p_idx": p_idx,
                        "pos": pos,
                        "gap_days": gap,
                        "w1_disp": g1["disp"],
                        "w2_disp": g2["disp"],
                        "w1_tog": g1["tog"],
                        "w2_tog": g2["tog"],
                        "prior_avg": prior_avg,
                    })

    df = pd.DataFrame(pairs)
    if df.empty:
        print("No paired observations found.")
        return

    r_all, rho_all = safe_corr(df["w1_disp"].to_numpy(), df["w2_disp"].to_numpy())
    print(f"=== AFL Week N -> Week N+1 Disposal Correlations ({seasons[0]}–{seasons[-1]}, TOG > 0, gap <= {MAX_GAP_DAYS}d) ===")
    print(f"Total paired games: {len(df):,} | Unique players: {df['p_idx'].nunique():,}")
    print(f"Overall Week N -> Week N+1: Pearson r = {r_all:+.4f} | Spearman rho = {rho_all:+.4f}")
    print(f"League Avg: Week N = {df['w1_disp'].mean():.2f} | Week N+1 = {df['w2_disp'].mean():.2f} | SD = {df['w1_disp'].std():.2f}")

    # 1. Fixed Disposal Buckets
    fixed_bins = [-1, 10, 20, 30, 999]
    fixed_labels = ["0-10", "11-20", "21-30", "31+"]
    df["w1_fixed"] = pd.cut(df["w1_disp"], bins=fixed_bins, labels=fixed_labels)
    df["w2_fixed"] = pd.cut(df["w2_disp"], bins=fixed_bins, labels=fixed_labels)

    print("\n=== 1. FIXED DISPOSAL BUCKETS (Week N -> Week N+1) ===")
    print(summarize_buckets(df, "w1_fixed", fixed_labels).to_string(index=False))

    print("\n=== 1b. BUCKET TRANSITION MATRIX (% Landing in Each Week N+1 Bucket) ===")
    ct = pd.crosstab(df["w1_fixed"], df["w2_fixed"], normalize="index") * 100.0
    print(ct.round(1).to_string())

    # 2. Percentile Decile Buckets (on Week N disposals)
    df["w1_pct"] = df["w1_disp"].rank(method="average", pct=True) * 100.0
    pct_bins = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100.01]
    pct_labels = [f"P{i:02d}-{i+10:02d}" for i in range(0, 100, 10)]
    df["w1_decile"] = pd.cut(df["w1_pct"], bins=pct_bins, labels=pct_labels, include_lowest=True, right=False)

    print("\n=== 2. PERCENTILE DECILE BUCKETS (Week N Rank -> Week N+1) ===")
    print(summarize_buckets(df, "w1_decile", pct_labels).to_string(index=False))

    # 3. Within-Player Residual Check (controlling for player's own prior season avg)
    res_df = df.dropna(subset=["prior_avg"]).copy()
    res_df["w1_resid"] = res_df["w1_disp"] - res_df["prior_avg"]
    res_df["w2_resid"] = res_df["w2_disp"] - res_df["prior_avg"]
    rr_p, rr_s = safe_corr(res_df["w1_resid"].to_numpy(), res_df["w2_resid"].to_numpy())

    print(f"\n=== 3. WITHIN-PLAYER RESIDUAL CHECK (n={len(res_df):,}, min 3 prior games) ===")
    print(f"(Week N - Prior Avg) vs (Week N+1 - Prior Avg): Pearson r = {rr_p:+.4f} | Spearman rho = {rr_s:+.4f}")

    res_bins = [-999, -6, -2, 2, 6, 999]
    res_labels = ["< -6", "-6 to -2", "-2 to +2", "+2 to +6", "> +6"]
    res_df["res_bucket"] = pd.cut(res_df["w1_resid"], bins=res_bins, labels=res_labels)
    res_summary = (
        res_df.groupby("res_bucket", observed=True)
        .agg(
            N=("w1_resid", "count"),
            WkN_Resid=("w1_resid", "mean"),
            WkN1_Resid=("w2_resid", "mean"),
        )
        .reset_index()
        .round(2)
    )
    print(res_summary.to_string(index=False))


if __name__ == "__main__":
    main()