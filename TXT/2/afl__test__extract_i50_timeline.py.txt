import json
from pathlib import Path
import pandas as pd
from tqdm import tqdm

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"
OUT_DIR = AFL_DIR / "test" / "data"
OUT_DIR.mkdir(parents=True, exist_ok=True)

TARGET_STATS = {"f50Mark", "f50Tackle", "shotAtGoal", "rebound50", "kickIn"}


def extract_territory_events() -> None:
    json_files = sorted(list(RAW_PBP_DIR.glob("*.json")))
    print(f"Found {len(json_files):,} downloaded raw play-by-play files...")

    records = []

    for fpath in tqdm(json_files, desc="Extracting Territory Events"):
        match_id = fpath.stem
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue

        match_info = data.get("matchInfo", {})
        home_squad_id = match_info.get("homeSquadId")
        away_squad_id = match_info.get("awaySquadId")

        if home_squad_id is None or away_squad_id is None:
            continue

        trxs = data.get("matchTrxs", [])

        for trx in trxs:
            stats = trx.get("stats", [])
            if not isinstance(stats, list):
                continue

            matched_events = TARGET_STATS.intersection(stats)
            if not matched_events:
                continue

            squad_id = trx.get("squadId")
            if squad_id is None:
                continue

            is_home = 1 if squad_id == home_squad_id else (-1 if squad_id == away_squad_id else 0)
            if is_home == 0:
                continue

            period = trx.get("period")
            period_sec = trx.get("periodSeconds")
            match_sec = trx.get("matchSeconds")

            if period is None or period_sec is None:
                continue

            for ev_type in matched_events:
                records.append({
                    "match_id": match_id,
                    "period": int(period),
                    "period_sec": int(period_sec),
                    "match_sec": int(match_sec) if match_sec is not None else int(period_sec),
                    "event_type": ev_type,
                    "side": is_home,  # +1 = Home, -1 = Away
                    "ranking": trx.get("ranking")
                })

    df = pd.DataFrame(records)
    if df.empty:
        print("No territory events extracted.")
        return

    df = df.sort_values(["match_id", "period", "period_sec"]).reset_index(drop=True)

    out_file = OUT_DIR / "territory_events.parquet"
    df.to_parquet(out_file, index=False)
    print(f"\n[Done] Extracted {len(df):,} territory events across {df['match_id'].nunique():,} matches.")
    print(f"Saved to: {out_file}")

    print("\nBreakdown by event type:")
    print(df["event_type"].value_counts().to_string())


if __name__ == "__main__":
    extract_territory_events()