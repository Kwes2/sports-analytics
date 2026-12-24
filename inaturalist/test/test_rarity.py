import json
import os
import sqlite3
import time
import urllib.parse
import urllib.request
from collections import Counter

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "inat_test.db")
BASE_URL = "https://api.inaturalist.org/v1"
HEADERS = {"User-Agent": "kaiden-inat-rarity-test/0.1"}


def api_get(path, params):
    qs = urllib.parse.urlencode(params)
    url = f"{BASE_URL}{path}?{qs}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def init_db(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS taxon_cache (
            taxon_id INTEGER PRIMARY KEY,
            name TEXT,
            common_name TEXT,
            rank TEXT,
            total_obs INTEGER,
            total_observers INTEGER,
            fetched_at INTEGER
        )
    """)
    conn.commit()


def fetch_user_observations(username):
    obs_list = []
    id_above = 0
    while True:
        params = {
            "user_login": username,
            "per_page": 200,
            "order_by": "id",
            "order": "asc",
        }
        if id_above:
            params["id_above"] = id_above
        data = api_get("/observations", params)
        results = data.get("results", [])
        if not results:
            break
        obs_list.extend(results)
        id_above = results[-1]["id"]
        print(f"Fetched {len(obs_list)} / {data.get('total_results', '?')} observations...")
        if len(results) < 200:
            break
        time.sleep(0.6)
    return obs_list


def get_taxon_stats(conn, taxon, cache_ttl=7 * 86400):
    tid = taxon["id"]
    now = int(time.time())
    row = conn.execute(
        "SELECT total_obs, total_observers, fetched_at FROM taxon_cache WHERE taxon_id = ?",
        (tid,),
    ).fetchone()
    if row and (now - row[2]) < cache_ttl:
        return row[0], row[1]

    # Query verifiable=true so counts are consistent with standard iNat totals
    obs_data = api_get("/observations", {"taxon_id": tid, "verifiable": "true", "per_page": 1})
    time.sleep(0.6)
    observer_data = api_get("/observations/observers", {"taxon_id": tid, "verifiable": "true", "per_page": 1})
    time.sleep(0.6)

    total_obs = obs_data.get("total_results", 0)
    total_observers = observer_data.get("total_results", 0)

    conn.execute("""
        INSERT OR REPLACE INTO taxon_cache
        (taxon_id, name, common_name, rank, total_obs, total_observers, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        tid,
        taxon.get("name"),
        taxon.get("preferred_common_name") or "",
        taxon.get("rank"),
        total_obs,
        total_observers,
        now,
    ))
    conn.commit()
    return total_obs, total_observers


def main(username="kaidenwest", enrich_limit=25):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    init_db(conn)

    obs_list = fetch_user_observations(username)

    # Count how many verifiable obs this user has per taxon_id
    user_verifiable_counts = Counter()
    taxa_by_id = {}
    for o in obs_list:
        t = o.get("taxon")
        if not t:
            continue
        taxa_by_id[t["id"]] = t
        if o.get("quality_grade") in ("research", "needs_id"):
            user_verifiable_counts[t["id"]] += 1

    print(f"\nTotal observations: {len(obs_list)} | Unique taxa: {len(taxa_by_id)}")

    # Sort unique taxa roughly by taxon.observations_count first so we enrich rarest first
    sorted_taxa = sorted(
        taxa_by_id.values(),
        key=lambda t: t.get("observations_count") or 0
    )

    print(f"Enriching top {min(enrich_limit, len(sorted_taxa))} rarest taxa (cached in SQLite)...")
    taxon_stats = {}
    for t in sorted_taxa[:enrich_limit]:
        taxon_stats[t["id"]] = get_taxon_stats(conn, t)

    # Build observation rows for enriched taxa
    rows = []
    for o in obs_list:
        t = o.get("taxon")
        if not t or t["id"] not in taxon_stats:
            continue
        tid = t["id"]
        total_obs, total_observers = taxon_stats[tid]
        user_obs = user_verifiable_counts[tid]
        other_obs = max(0, total_obs - user_obs)
        other_observers = max(0, total_observers - (1 if user_obs > 0 else 0))
        rows.append({
            "obs_id": o["id"],
            "date": o.get("observed_on") or "",
            "name": t.get("preferred_common_name") or t.get("name"),
            "sci": t.get("name"),
            "rank": t.get("rank"),
            "grade": o.get("quality_grade"),
            "total_obs": total_obs,
            "other_obs": other_obs,
            "other_observers": other_observers,
            "user_obs": user_obs,
        })

    rows.sort(key=lambda r: (r["other_observers"], r["other_obs"], r["total_obs"]))

    print(f"\n{'Obs ID':<10} {'Date':<11} {'Rank':<10} {'Grade':<11} {'TotObs':>8} {'OthObs':>8} {'OthObsrv':>8}  Species")
    print("-" * 95)
    for r in rows[:30]:
        print(
            f"{r['obs_id']:<10} {r['date']:<11} {r['rank']:<10} {r['grade']:<11} "
            f"{r['total_obs']:>8} {r['other_obs']:>8} {r['other_observers']:>8}  {r['name']} ({r['sci']})"
        )


if __name__ == "__main__":
    main()