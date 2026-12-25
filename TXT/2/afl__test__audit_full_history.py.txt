from pathlib import Path
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent / "data"

def main():
    season_df = pd.read_parquet(DATA_DIR / "season_matches.parquet")
    details_df = pd.read_parquet(DATA_DIR / "matches_detail.parquet")
    events_df = pd.read_parquet(DATA_DIR / "scoring_events.parquet")
    player_df = pd.read_parquet(DATA_DIR / "player_stats.parquet")

    print(f"=== FULL SCRAPED DATA AUDIT ===")
    print(f"1. Season Matches: {len(season_df):,} matches ({season_df['season'].min()} to {season_df['season'].max()})")
    print(f"2. Match Details:   {len(details_df):,} matches ({details_df['season'].min()} to {details_df['season'].max()})")
    print(f"3. Scoring Events:  {len(events_df):,} events across {events_df['match_id'].nunique():,} matches")
    print(f"4. Player Logs:     {len(player_df):,} rows across {player_df['match_id'].nunique():,} matches")

    print("\nMatches per decade:")
    season_df["decade"] = (season_df["season"] // 10) * 10
    print(season_df.groupby("decade")["match_id"].count().to_string())

    print("\nVenues with most matches in history:")
    print(details_df["venue"].value_counts().head(10).to_string())

if __name__ == "__main__":
    main()