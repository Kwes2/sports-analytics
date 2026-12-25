from pathlib import Path
import pandas as pd

RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"


def main() -> None:
    df = pd.read_parquet(RAW_DIR / "player_stats" / "season_2026.parquet")

    # Exclude 0% time-on-ground appearances (e.g., unused emergencies/subs)
    played = df[df["timeOnGroundPercentage"] > 0].copy()
    played["full_name"] = played["player.givenName"] + " " + played["player.surname"]

    # Primary aggregation by match jumper number
    by_jumper = (
        played.groupby("player.jumperNumber", as_index=False)
        .agg(
            games=("disposals", "count"),
            unique_players=("player.playerId", "nunique"),
            total_disposals=("disposals", "sum"),
            avg_disposals=("disposals", "mean"),
            median_disposals=("disposals", "median"),
            max_disposals=("disposals", "max"),
        )
        .rename(columns={"player.jumperNumber": "jumper_number"})
    )

    # Find the highest-averaging player (min 5 games) for each jumper number
    player_avgs = (
        played.groupby(["player.jumperNumber", "player.playerId", "full_name", "team.name"], as_index=False)
        .agg(player_games=("disposals", "count"), player_avg=("disposals", "mean"))
    )
    qualified_players = player_avgs[player_avgs["player_games"] >= 5]
    top_wearer = (
        qualified_players.sort_values(["player.jumperNumber", "player_avg"], ascending=[True, False])
        .drop_duplicates("player.jumperNumber")
        .assign(
            top_wearer=lambda x: x["full_name"]
            + " ("
            + x["team.name"]
            + ", "
            + x["player_avg"].round(1).astype(str)
            + ")"
        )[["player.jumperNumber", "top_wearer"]]
        .rename(columns={"player.jumperNumber": "jumper_number"})
    )

    result = (
        by_jumper.merge(top_wearer, on="jumper_number", how="left")
        .sort_values(["avg_disposals", "games"], ascending=[False, False])
        .reset_index(drop=True)
    )
    result["avg_disposals"] = result["avg_disposals"].round(2)

    print(f"2026 rows (TOG > 0): {len(played):,} / {len(df):,}")
    print("\n=== 2026 Season: All Jumper Numbers Sorted by Avg Disposals/Game ===")
    print(result.to_string(index=False))

    print("\n=== Top 15 Jumper Numbers (Min 30 Player-Games) ===")
    print(result[result["games"] >= 30].head(15).to_string(index=False))


if __name__ == "__main__":
    main()