import urllib.request
import urllib.parse
import json

# Australian Government CAPAD 2022 Terrestrial Protected Areas ArcGIS FeatureServer
url = "https://gis.environment.gov.au/gispub/rest/services/ogc_services/CAPAD_Terrestrial_2022/FeatureServer/0/query"

params = {
    "where": "TYPE='National Park'",
    "returnCountOnly": "true",
    "f": "json"
}

full_url = url + "?" + urllib.parse.urlencode(params)
print("Querying:", full_url)

try:
    req = urllib.request.Request(full_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode())
        print("Result:", data)
except Exception as e:
    print("Error:", e)
