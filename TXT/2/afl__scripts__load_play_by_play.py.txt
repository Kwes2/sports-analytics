import os
import time
import json
import threading
from pathlib import Path
import requests
import pandas as pd
from tqdm import tqdm

SCRIPT_DIR = Path(__file__).resolve().parent
AFL_DIR = SCRIPT_DIR.parent

# Output directory for production play-by-play files
OUTPUT_DIR = AFL_DIR / "data" / "playbyplay" / "raw"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

DELAY = 2  # Polite delay in seconds between requests
START_YEAR = 2017


class AFLTokenClient:
    """Thread-safe dynamic token provider that auto-refreshes if expired."""
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: str | None = None
        self._session = requests.Session()

    def get_token(self, force_refresh: bool = False) -> str:
        with self._lock:
            if self._token and not force_refresh:
                return self._token
            r = self._session.post("https://api.afl.com.au/cfs/afl/WMCTok", timeout=20)
            r.raise_for_status()
            self._token = r.json()["token"]
            return self._token

    def fetch_vision_data(self, match_id: int | str) -> dict | None:
        url = f"https://www.afl.com.au/statspro/json/vision-trxs-{match_id}.json"
        headers = {
            "User-Agent": "AFL(Android)",
            "Accept-Encoding": "gzip",
        }

        for attempt in range(3):
            tok = self.get_token(force_refresh=(attempt > 0))
            headers["x-media-mis-token"] = tok
            try:
                r = self._session.get(url, headers=headers, timeout=20)
                if r.status_code in (401, 403):
                    continue
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                payload = r.json()
                return payload.get("report") or payload
            except Exception as e:
                time.sleep(2 * (attempt + 1))
        return None


def load_match_ids() -> list[int]:
    """Finds all AFL matches from START_YEAR onwards across raw datasets."""
    print("Discovering match IDs...")
    
    # Check 1: results_all.parquet
    results_parquet = AFL_DIR / "data" / "raw" / "results_all.parquet"
    if results_parquet.exists():
        print(f"Loading match IDs from {results_parquet.name}...")
        df = pd.read_parquet(results_parquet)
        col = next((c for c in ["providerId", "match.matchId", "matchId"] if c in df.columns), None)
        if col:
            raw_ids = df[col].dropna().astype(str).tolist()
            vision_ids = []
            for rid in raw_ids:
                clean = rid.replace("CD_M", "").strip()
                if clean.isdigit():
                    yr = int(clean[:4])
                    if yr >= START_YEAR:
                        vision_ids.append(int(clean))
            print(f"Found {len(vision_ids)} match IDs (>= {START_YEAR}).")
            return sorted(set(vision_ids))

    # Check 2: raw_fixture.csv fallback
    fixture_csv = AFL_DIR / "data" / "raw_fixture.csv"
    if fixture_csv.exists():
        print(f"Loading match IDs from {fixture_csv.name}...")
        df = pd.read_csv(fixture_csv)
        col = next((c for c in ["providerId", "matchId"] if c in df.columns), None)
        if col:
            df["vision_id"] = pd.to_numeric(
                df[col].astype(str).str.replace("CD_M", "", regex=False),
                errors="coerce"
            )
            df = df.dropna(subset=["vision_id"])
            df["vision_id"] = df["vision_id"].astype(int)
            df["year"] = df["vision_id"].apply(lambda x: int(str(x)[:4]))
            filtered = df[df["year"] >= START_YEAR]["vision_id"].tolist()
            return sorted(set(filtered))

    # Check 3: Read from compiled matches JSON files
    web_dir = AFL_DIR / "data" / "web"
    vision_ids = []
    for f in web_dir.glob("matches_*.json"):
        try:
            yr = int(f.stem.replace("matches_", ""))
            if yr >= START_YEAR:
                matches = json.loads(f.read_text(encoding="utf-8"))
                for m in matches:
                    clean = str(m[0]).replace("CD_M", "").strip()
                    if clean.isdigit():
                        vision_ids.append(int(clean))
        except Exception:
            pass

    return sorted(set(vision_ids))


def main():
    token_client = AFLTokenClient()
    all_ids = load_match_ids()

    if not all_ids:
        print("No match IDs discovered. Check data files in afl/data/raw/ or afl/data/web/.")
        return

    # Check which games are already downloaded
    remaining_ids = []
    for match_id in all_ids:
        filename = OUTPUT_DIR / f"{match_id}.json"
        if filename.exists() and filename.stat().st_size > 0:
            continue
        remaining_ids.append(match_id)

    print(f"Total target matches: {len(all_ids)}")
    print(f"Already downloaded:   {len(all_ids) - len(remaining_ids)}")
    print(f"Remaining to fetch:   {len(remaining_ids)}")

    if not remaining_ids:
        print("All target matches are already downloaded.")
        return

    # Download remaining systematically
    for match_id in tqdm(remaining_ids, desc="Fetching Play-by-Play"):
        data = token_client.fetch_vision_data(match_id)

        if data:
            filename = OUTPUT_DIR / f"{match_id}.json"
            try:
                temp_filename = filename.with_suffix(".tmp")
                with open(temp_filename, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                os.replace(temp_filename, filename)
            except Exception as e:
                tqdm.write(f"Error saving {match_id}: {e}")
        else:
            tqdm.write(f"No vision report available for {match_id}")

        time.sleep(DELAY)

    print(f"Finished processing. Files saved to: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()