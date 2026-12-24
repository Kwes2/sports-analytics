import json
import requests

MATCH_ID = "CD_M20260140001"
tok = requests.post("https://api.afl.com.au/cfs/afl/WMCTok", timeout=15).json()["token"]
headers = {"x-media-mis-token": tok}

# 1. Inspect matchItem['score'] and matchItem['match']
r = requests.get(f"https://api.afl.com.au/cfs/afl/matchItem/{MATCH_ID}", headers=headers, timeout=15)
data = r.json()
print("=== matchItem['score'] ===")
print(json.dumps(data.get("score"), indent=2))
print("\n=== matchItem['match'] keys ===")
print(list(data.get("match", {}).keys()))

# 2. Check a couple other public AFL match-centre endpoints
for url in [
    f"https://aflapi.afl.com.au/afl/v2/matches/{MATCH_ID}?include=scoreFlow",
    f"https://api.afl.com.au/cfs/afl/matchItems?matchId={MATCH_ID}",
    f"https://api.afl.com.au/cfs/afl/stats/match/{MATCH_ID}",
]:
    res = requests.get(url, headers=headers, timeout=15)
    print(f"\n{url} -> {res.status_code}")
    if res.ok:
        print(str(res.json())[:400])