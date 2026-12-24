import json
import requests

MATCH_ID = "CD_M20260140001"
tok = requests.post("https://api.afl.com.au/cfs/afl/WMCTok", timeout=15).json()["token"]
headers = {"x-media-mis-token": tok}

r = requests.get(f"https://api.afl.com.au/cfs/afl/matchItem/{MATCH_ID}", headers=headers, timeout=15)
data = r.json().get("score", {})

print("=== matchClock object ===")
print(json.dumps(data.get("matchClock"), indent=2))

print("\n=== Sample 3 scoringEvents clock fields ===")
events = (data.get("scoreWorm") or {}).get("scoringEvents", [])[:3]
for ev in events:
    print(f"  Q{ev.get('periodNumber')} periodSeconds: {ev.get('periodSeconds')} | score: {ev.get('scoreType')} {ev.get('scoreValue')}")