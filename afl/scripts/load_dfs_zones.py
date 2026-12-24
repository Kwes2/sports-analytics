from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import threading
import requests
from tqdm import tqdm

AFL_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = AFL_DIR / "data" / "raw" / "dfs_zones"
STATE_FILE = OUT_DIR / "_scanned_ids.json"

URL = "https://dfsaustralia.com/wp-admin/admin-ajax.php?action=afl_game_stats_call_mysql"
START_GAME_ID = 1
END_GAME_ID = 10000
WORKERS = 3
POLITE_DELAY = 0.08  # Seconds per worker after each request

_tls = threading.local()


def get_session() -> requests.Session:
    if not hasattr(_tls, "session"):
        _tls.session = requests.Session()
    return _tls.session


def fetch_game_id(gid: int) -> tuple[int, str | None, dict | None]:
    """Returns (game_id, match_id_or_None, cleaned_payload_or_None)."""
    sess = get_session()
    for attempt in range(3):
        try:
            r = sess.post(URL, data={"gameId": gid}, timeout=15)
            if r.status_code != 200 or not r.text.strip():
                time.sleep(0.5 * (attempt + 1))
                continue
            d = r.json()
            ht = d.get("homeTeam") or []
            if not ht:
                time.sleep(POLITE_DELAY)
                return gid, None, None

            h_info = ht[0]
            mid = str(h_info.get("matchId") or "").strip()
            if not mid.startswith("CD_M"):
                time.sleep(POLITE_DELAY)
                return gid, None, None

            # Keep only structured stats/zones (drop empty highlights & bulky image URLs)
            def slim_players(plist: list) -> list[dict]:
                out = []
                for p in (plist or []):
                    out.append({
                        "pid": p.get("playerId"),
                        "name": p.get("playerName"),
                        "pos": p.get("startingPosition"),
                        "d50": p.get("defensive50"),
                        "dm": p.get("defensiveMidfield"),
                        "am": p.get("attackingMidfield"),
                        "a50": p.get("attacking50"),
                        "sc": p.get("superCoachPoints"),
                        "fp": p.get("dreamTeamPoints"),
                        "tog": p.get("timeOnGroundPercentage"),
                        "bench": p.get("benchReason"),
                    })
                return out

            payload = {
                "gameId": gid,
                "matchId": mid,
                "year": h_info.get("year"),
                "round": h_info.get("round"),
                "venueAbbr": h_info.get("venueAbbr"),
                "homeAbbr": h_info.get("teamAbbr"),
                "awayAbbr": (d.get("awayTeam") or [{}])[0].get("teamAbbr"),
                "home": slim_players(d.get("home") or []),
                "away": slim_players(d.get("away") or []),
            }
            time.sleep(POLITE_DELAY)
            return gid, mid, payload
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return gid, "ERROR", None


def save_state(scanned: set[int]) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(scanned), separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    if STATE_FILE.exists():
        scanned: set[int] = set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    else:
        scanned = set()

    target_ids = [gid for gid in range(START_GAME_ID, END_GAME_ID + 1) if gid not in scanned]
    print(f"DFS Australia Zones & SuperCoach Crawler ({START_GAME_ID}..{END_GAME_ID})")
    print(f"  Already scanned: {len(scanned):,}")
    print(f"  Remaining IDs:   {len(target_ids):,}")
    if not target_ids:
        print("Everything already scanned!")
        return

    saved_count = 0
    empty_count = 0
    error_count = 0
    since_checkpoint = 0

    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = {pool.submit(fetch_game_id, gid): gid for gid in target_ids}
            for fut in tqdm(as_completed(futs), total=len(target_ids), desc="Crawling DFS Zones"):
                gid, mid, payload = fut.result()
                if mid == "ERROR":
                    error_count += 1
                    continue

                scanned.add(gid)
                since_checkpoint += 1

                if payload and mid:
                    out_file = OUT_DIR / f"{mid}.json"
                    tmp = out_file.with_suffix(".tmp")
                    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
                    os.replace(tmp, out_file)
                    saved_count += 1
                else:
                    empty_count += 1

                # Checkpoint every 250 IDs so Ctrl+C loses almost nothing
                if since_checkpoint >= 250:
                    save_state(scanned)
                    since_checkpoint = 0
    except KeyboardInterrupt:
        print("\nInterrupted by user — saving progress checkpoint...")
    finally:
        save_state(scanned)

    existing_files = len(list(OUT_DIR.glob("CD_M*.json")))
    print(f"\n[Done] Newly saved: {saved_count:,} | Empty/Non-AFL: {empty_count:,} | Errors: {error_count:,}")
    print(f"Total unique match JSONs on disk: {existing_files:,} -> {OUT_DIR}")


if __name__ == "__main__":
    main()