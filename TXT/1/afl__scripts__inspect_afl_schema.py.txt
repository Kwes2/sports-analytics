from pathlib import Path
import pandas as pd


def get_raw_dir() -> Path:
    script_path = Path(__file__).resolve()
    if script_path.parent.name == "scripts" and script_path.parent.parent.name == "afl":
        return script_path.parent.parent / "data" / "raw"
    return Path("afl/data/raw")


def inspect_parquet(path: Path, name: str) -> None:
    print(f"\n==================== {name} ====================")
    if not path.exists():
        print(f"File not found: {path}")
        return

    df = pd.read_parquet(path)
    print(f"Path:  {path}")
    print(f"Shape: {df.shape[0]:,} rows x {df.shape[1]} columns")

    print("\nColumns & Non-Null Counts:")
    for i, col in enumerate(df.columns, start=1):
        non_null = df[col].notna().sum()
        dtype = df[col].dtype
        sample = df[col].dropna().iloc[0] if non_null > 0 else None
        print(f"  {i:3d}. {col:<45} | {str(dtype):<12} | non-null: {non_null:>7,} | sample: {repr(sample)[:60]}")


def main() -> None:
    raw_dir = get_raw_dir()
    inspect_parquet(raw_dir / "player_stats" / "season_2026.parquet", "2026 Player Stats")
    inspect_parquet(raw_dir / "player_details.parquet", "Player Details")


if __name__ == "__main__":
    main()