from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

AFL_DIR = Path(__file__).resolve().parent.parent
RAW_BASE = AFL_DIR / "data" / "raw"

TYPE_CODE = {"GOAL": 1, "BEHIND": 2, "RUSHED_BEHIND": 3}


class AFLTokenClient:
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

    def fetch_match_item(self, match_id: str) -> dict | None:
        url = f"https://api.afl.com.au/cfs/afl/matchItem/{match_id}"
        for attempt in range(3):
            tok = self.get_token(force_refresh=(attempt > 0))
            try:
                r = self._session.get(url, headers={"x-media-mis-token": tok}, timeout=20)
                if r.status_code in (401, 403):
                    continue
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                return r.json()
            except requests.RequestException:
                time.sleep(1.5 * (attempt + 1))
        return None


def summarize_match_item(match_id: str, data: dict) -> dict:
    sc = data.get("score") or {}
    hts = sc.get("homeTeamScore") or {}
    ats = sc.get("awayTeamScore") or {}

    def extract_quarters(team_score: dict) -> list[list[int | None]]:
        out = []
        for p in sorted(team_score.get("periodScore") or [], key=lambda x: x.get("periodNumber", 0)):
            ps = p.get("score") or {}
            out.append([ps.get("goals"), ps.get("behinds"), ps.get("totalScore")])
        return out

    periods = sorted((sc.get("matchClock") or {}).get("periods") or [], key=lambda x: x.get("periodNumber", 0))
    q_secs = [p.get("periodSeconds") for p in periods]

    w = sc.get("weather") or {}
    weather = [w.get("description"), w.get("tempInCelsius"), w.get("weatherType")] if w else None

    def extract_chart(chart: dict | None, team_sc: dict) -> list[int | None]:
        c = chart or {}
        return [
            c.get("rushedBehinds", team_sc.get("rushedBehinds")),
            c.get("touchedBehinds"),
            c.get("leftBehinds"),
            c.get("rightBehinds"),
            c.get("leftPosters"),
            c.get("rightPosters"),
            team_sc.get("minutesInFront"),
        ]

    raw_events = ((sc.get("scoreWorm") or {}).get("scoringEvents")) or []
    events = []
    max_h_lead = 0
    max_a_lead = 0
    lead_changes = 0
    prev_leader = 0

    for ev in raw_events:
        q = ev.get("periodNumber")
        sec = ev.get("periodSeconds")
        is_home = 1 if ev.get("homeOrAway") == "HOME" else 0
        t_code = TYPE_CODE.get(ev.get("scoreType"), 2)
        pts = ev.get("scoreValue")
        h_agg = ev.get("aggregateHomeScore")
        a_agg = ev.get("aggregateAwayScore")

        ps = ev.get("playerScore") or {}
        pl = (ps.get("player") or {}).get("playerName") or {}
        pname = f"{pl.get('givenName', '')} {pl.get('surname', '')}".strip()
        if not pname and t_code == 3:
            pname = "Rushed Behind"

        if h_agg is not None and a_agg is not None:
            diff = h_agg - a_agg
            if diff > max_h_lead:
                max_h_lead = diff
            if -diff > max_a_lead:
                max_a_lead = -diff
            curr_leader = 1 if diff > 0 else (-1 if diff < 0 else 0)
            if curr_leader != 0:
                if prev_leader != 0 and curr_leader != prev_leader:
                    lead_changes += 1
                prev_leader = curr_leader

        events.append([q, sec, is_home, t_code, pts, h_agg, a_agg, pname])

    h_tot = (hts.get("matchScore") or {}).get("totalScore")
    a_tot = (ats.get("matchScore") or {}).get("totalScore")
    if h_tot is not None and a_tot is not None:
        comeback = max_a_lead if h_tot > a_tot else (max_h_lead if a_tot > h_tot else max(max_h_lead, max_a_lead))
    else:
        comeback = None

    return {
        "q_secs": q_secs,
        "qh": extract_quarters(hts),
        "qa": extract_quarters(ats),
        "w": weather,
        "hc": extract_chart(sc.get("homeTeamScoreChart"), hts),
        "ac": extract_chart(sc.get("awayTeamScoreChart"), ats),
        "lc": lead_changes,
        "mhl": max_h_lead,
        "mal": max_a_lead,
        "cb": comeback,
        "ev": events,
    }


def process_comp(client: AFLTokenClient, comp_name: str, raw_dir: Path, web_dir: Path) -> None:
    meta_path = web_dir / "meta.json"
    if not meta_path.exists():
        return

    worms_raw_dir = raw_dir / "worms"
    worms_raw_dir.mkdir(parents=True, exist_ok=True)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    for yr in meta["seasons"]:
        out_web = web_dir / f"worms_{yr}.json"
        out_raw = worms_raw_dir / f"season_{yr}.json"
        if out_web.exists() and out_raw.exists():
            continue

        matches = json.loads((web_dir / f"matches_{yr}.json").read_text(encoding="utf-8"))
        match_ids = [m[0] for m in matches]
        print(f"[{comp_name}] Fetching {len(match_ids)} match worms for {yr}...")

        results_map: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(client.fetch_match_item, mid): mid for mid in match_ids}
            for fut in as_completed(futs):
                mid = futs[fut]
                raw = fut.result()
                if raw:
                    results_map[mid] = summarize_match_item(mid, raw)

        # Save in exact matches_YYYY.json index order (array parallel to matches_YYYY.json)
        ordered = [results_map.get(mid) for mid in match_ids]
        out_raw.write_text(json.dumps(ordered, separators=(",", ":")), encoding="utf-8")
        out_web.write_text(json.dumps(ordered, separators=(",", ":")), encoding="utf-8")
        with_worm = sum(1 for x in ordered if x and len(x.get("ev", [])) > 0)
        print(f"  -> Saved {out_web.name} ({with_worm}/{len(match_ids)} matches with score worm events)")


def main() -> None:
    client = AFLTokenClient()
    process_comp(client, "AFLM", RAW_BASE, AFL_DIR / "data" / "web")
    process_comp(client, "AFLW", RAW_BASE / "aflw", AFL_DIR / "data" / "web_aflw")
    print("Done!")


if __name__ == "__main__":
    main()