import urllib.request
import urllib.parse
import json
import re
from pathlib import Path
from collections import defaultdict

BASE_DIR = Path("/home/kaiden/sports-analytics/national-parks")
API_URL = "https://services8.arcgis.com/Ug7MTgYyTNfMm1XG/arcgis/rest/services/Terrestrial_PAs_filter/FeatureServer/0/query"

def slugify(text, state):
    clean = re.sub(r'[^a-zA-Z0-9]+', '_', text.strip().lower()).strip('_')
    return f"{clean}_{state.lower()}"

def fetch_and_merge_parks():
    print("Fetching and consolidating CAPAD 2024 National Parks...")
    offset = 0
    record_count = 500
    all_raw_features = []

    while True:
        params = {
            "where": "TYPE = 'National Park' OR TYPE_ABBR = 'NP'",
            "outFields": "FID,NAME,TYPE,STATE,area_ha,GAZ_DATE",
            "returnGeometry": "true",
            "geometryPrecision": 4,
            "maxAllowableOffset": 0.005,
            "outSR": 4326,
            "f": "geojson",
            "resultOffset": offset,
            "resultRecordCount": record_count
        }
        
        req_url = API_URL + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(req_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode('utf-8'))

        features = data.get("features", [])
        if not features:
            break

        all_raw_features.extend(features)
        print(f"  Fetched {len(all_raw_features)} raw parcels...")
        if len(features) < record_count:
            break
        offset += record_count

    print("Consolidating multi-part parcels into unique National Parks...")

    # Group parcels by (Name, State)
    grouped = defaultdict(list)
    for f in all_raw_features:
        props = f.get("properties", {})
        name = props.get("NAME", "").strip()
        state = props.get("STATE", "").strip()
        if not name:
            continue
        grouped[(name, state)].append(f)

    parks_list = []
    geojson_features = []

    for (name, state), parcels in grouped.items():
        park_id = slugify(name, state)
        
        # Sum areas across parcels
        total_area_ha = sum(p.get("properties", {}).get("area_ha") or 0 for p in parcels)
        area_str = f"{total_area_ha:,.0f} ha" if total_area_ha > 0 else "N/A"

        # Combine all polygon geometries into a single MultiPolygon
        combined_coordinates = []
        all_pts = []

        for p in parcels:
            geom = p.get("geometry", {})
            gtype = geom.get("type")
            coords = geom.get("coordinates", [])

            if gtype == "Polygon":
                combined_coordinates.append(coords)
            elif gtype == "MultiPolygon":
                combined_coordinates.extend(coords)

            def extract_pts(c):
                if isinstance(c[0], (int, float)):
                    all_pts.append(c)
                else:
                    for sub in c: extract_pts(sub)
            if coords:
                extract_pts(coords)

        # Center point
        center_lat, center_lng = None, None
        if all_pts:
            center_lng = round(sum(pt[0] for pt in all_pts) / len(all_pts), 4)
            center_lat = round(sum(pt[1] for pt in all_pts) / len(all_pts), 4)

        # Add to clean ParksList.json
        parks_list.append({
            "id": park_id,
            "name": name,
            "state": state,
            "area": area_str,
            "lat": center_lat,
            "lng": center_lng
        })

        # Add to parks_shapes.geojson
        geojson_features.append({
            "type": "Feature",
            "properties": {
                "id": park_id,
                "name": name,
                "state": state,
                "area": area_str
            },
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": combined_coordinates
            }
        })

    # Sort alphabetical by State, then Name
    parks_list.sort(key=lambda x: (x["state"], x["name"]))

    # Write ParksList.json
    parks_file = BASE_DIR / "ParksList.json"
    with open(parks_file, "w") as out:
        json.dump(parks_list, out, indent=2)
    print(f"Successfully merged into {len(parks_list)} unique National Parks -> {parks_file}")

    # Write parks_shapes.geojson
    shapes_file = BASE_DIR / "parks_shapes.geojson"
    with open(shapes_file, "w") as out:
        json.dump({
            "type": "FeatureCollection",
            "features": geojson_features
        }, out)
    print(f"Saved combined polygons -> {shapes_file} ({shapes_file.stat().st_size / (1024*1024):.2f} MB)")

if __name__ == "__main__":
    fetch_and_merge_parks()