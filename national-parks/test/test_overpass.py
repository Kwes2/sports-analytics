import urllib.request
import urllib.parse
import json

# Query OSM Overpass for all National Parks in Australia (count only first)
query = """
[out:json][timeout:30];
area["ISO3166-1"="AU"][admin_level=2]->.au;
(
  relation["boundary"="national_park"](area.au);
  way["boundary"="national_park"](area.au);
);
out count;
"""

url = "https://overpass-api.de/api/interpreter"
data = urllib.parse.urlencode({"data": query}).encode("utf-8")

req = urllib.request.Request(url, data=data, headers={"User-Agent": "SportsAnalyticsHub/1.0"})
try:
    with urllib.request.urlopen(req, timeout=35) as resp:
        res = json.loads(resp.read().decode())
        print("Overpass count:", res)
except Exception as e:
    print("Error:", e)
