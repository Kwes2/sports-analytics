import os
import time
import json
import requests
import pandas as pd
from tqdm import tqdm

FIXTURE = "data/raw_fixture.csv"
OUTPUT_DIR = "data/play_by_play"
DELAY = 10
TOKEN = "3c5452a845aba060082d5b6645356586"

# Define the earliest year that has vision data available on the server
START_YEAR = 2017

os.makedirs(OUTPUT_DIR, exist_ok=True)


def load_fixture():
    print("Loading fixture...")
    df = pd.read_csv(FIXTURE)

    # Extract numeric ID from providerId (e.g., CD_M20260140205 -> 20260140205)
    df["vision_id"] = (
        df["providerId"]
        .astype(str)
        .str.replace("CD_M", "", regex=False)
    )

    df["vision_id"] = pd.to_numeric(df["vision_id"], errors="coerce")
    df = df.dropna(subset=["vision_id"])
    df["vision_id"] = df["vision_id"].astype(int)

    # Filter out historical seasons prior to START_YEAR to avoid legacy HTTP 403 errors
    df["year"] = df["vision_id"].apply(lambda x: int(str(x)[:4]))
    df = df[df["year"] >= START_YEAR]

    print(f"Fixture matches found (from {START_YEAR} onwards):", len(df))
    return df


def download_match(match_id):
    url = f"https://www.afl.com.au/statspro/json/vision-trxs-{match_id}.json"

    headers = {
        "User-Agent": "AFL(Android)",
        "Accept-Encoding": "gzip",
        "x-media-mis-token": TOKEN
    }

    max_retries = 3
    retry_delay = 15

    for attempt in range(max_retries):
        try:
            r = requests.get(url, headers=headers, timeout=15)

            if r.status_code != 200:
                tqdm.write(f"Failed to download {match_id}: HTTP {r.status_code}")
                return None

            try:
                data = r.json()["report"]
                return data
            except Exception as json_err:
                tqdm.write(f"Invalid JSON structure for {match_id}: {json_err}")
                return None

        except requests.exceptions.RequestException as e:
            tqdm.write(f"Network issue for {match_id} on attempt {attempt + 1}/{max_retries}: {e}")
            if attempt < max_retries - 1:
                time.sleep(retry_delay)
            else:
                tqdm.write(f"Max retries exceeded for match ID {match_id}.")
                
    return None


def main():
    fixture = load_fixture()
    all_ids = sorted(fixture["vision_id"].unique().tolist())

    # Filter out games we already have downloaded and contain data
    remaining_ids = []
    for match_id in all_ids:
        filename = os.path.join(OUTPUT_DIR, f"{match_id}.json")
        if os.path.exists(filename) and os.path.getsize(filename) > 0:
            continue
        remaining_ids.append(match_id)

    print(f"Total target matches: {len(all_ids)}")
    print(f"Already downloaded: {len(all_ids) - len(remaining_ids)}")
    print(f"Remaining to download: {len(remaining_ids)}")

    if not remaining_ids:
        print("All target matches already downloaded.")
        return

    # Go through the remaining games systematically
    for match_id in tqdm(remaining_ids, desc="Downloading matches"):
        data = download_match(match_id)

        if data:
            filename = os.path.join(OUTPUT_DIR, f"{match_id}.json")
            try:
                with open(filename, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                tqdm.write(f"Saved: {match_id}")
            except Exception as e:
                tqdm.write(f"Error saving file for {match_id}: {e}")
        else:
            tqdm.write(f"Skipping save for {match_id} due to download failure.")

        # Delay to respect the API endpoint
        time.sleep(DELAY)

    print("Finished processing matches.")


if __name__ == "__main__":
    main()




okay nice, we've got an old script from a different project, lets update it to match this

we're keeping this PullPlayByPlay.py script within the afl/test/ directory for now
we'll play around with it - and the data - until we're ready to push to our main prod

the data has been copied into afl/data/playbyplay/raw/
we'll clean it etc and save to afl/data/playbyplay/cleaned/

then to test our ideas we'll save in the afl/test/data/ directory

now lets begin
changes that we need to make:
 - update locations in this file
 - check it runs and saves to the correct location

lets plan how we're going to get this set-up