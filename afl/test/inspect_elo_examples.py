from pathlib import Path
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent / "data"


def main() -> None:
    df = pd.read_parquet(DATA_DIR / "six_elos_matches.parquet")

    print("=== Mean Actual vs Expected Outcomes (2002–2026, Should Be ~0.500) ===")
    sub = df[df["season"] >= 2002]
    for col in ["act_h_pts", "act_a_pts", "act_h_spd", "act_a_spd", "act_h_ctr", "act_a_ctr"]:
        print(f"  {col:<14}: {sub[col].mean():.4f}")

    print("\n=== 5 Concrete 2026 Match Examples ===")
    sample = df[df["season"] == 2026].head(5)
    for row in sample.itertuples():
        print(f"\n[{row.match_dt.strftime('%Y-%m-%d')}] {row.home_team} ({int(row.home_score)}) vs {row.away_team} ({int(row.away_score)})")
        print(f"  Scoring/Def: {row.home_team} Atk {row.h_atk_pts} vs {row.away_team} Def {row.a_def_pts} -> Exp: {row.exp_h_pts:.3f} | Ratio: {row.h_pts_ratio}x (lg avg {row.lg_avg_pts}) -> Act: {row.act_h_pts:.3f} | Delta: {row.d_h_atk_pts:+.1f}")
        print(f"  Scoring/Def: {row.away_team} Atk {row.a_atk_pts} vs {row.home_team} Def {row.h_def_pts} -> Exp: {row.exp_a_pts:.3f} | Ratio: {row.a_pts_ratio}x (lg avg {row.lg_avg_pts}) -> Act: {row.act_a_pts:.3f} | Delta: {row.d_a_atk_pts:+.1f}")
        if pd.notna(row.h_consec_dt):
            print(f"  Score Speed: {row.home_team} AtkSpd {row.h_atk_spd} vs {row.away_team} DefSpd {row.a_def_spd} -> Exp: {row.exp_h_spd:.3f} | Consec {row.h_consec_dt:.0f}s ({row.h_consec_ratio}x of {row.lg_avg_consec_dt:.0f}s) -> Act: {row.act_h_spd:.3f} | Delta: {row.d_h_atk_spd:+.1f}")
        if pd.notna(row.h_counter_dt):
            print(f"  Counter Spd: {row.home_team} CtrAtk {row.h_atk_ctr} vs {row.away_team} CtrDef {row.a_def_ctr} -> Exp: {row.exp_h_ctr:.3f} | Counter {row.h_counter_dt:.0f}s ({row.h_counter_ratio}x of {row.lg_avg_counter_dt:.0f}s) -> Act: {row.act_h_ctr:.3f} | Delta: {row.d_h_atk_ctr:+.1f}")


if __name__ == "__main__":
    main()