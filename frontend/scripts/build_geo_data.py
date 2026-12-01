"""Build offline frontend map assets from public-domain source datasets.

Run after downloading:
  https://davidmegginson.github.io/ourairports-data/airports.csv
  https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson

The first is the OurAirports public-domain airports.csv. The second is
Natural Earth 1:50m Admin 0 Countries, also public domain. The source files
are temporary and are not needed by the app after generation.
"""

import csv
import json
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1]
GEO = FRONTEND / "src" / "geo"
ROOT = FRONTEND.parent

# Hub codes come from the supplied hub_aliases.csv. JKT is the Jakarta Halim
# hub (HLP airport), while CGK is Soekarno-Hatta. This explicit mapping keeps
# the two separate even though JKT is also a Jakarta city code in aviation.
AIRPORT_IATA = {
    "KUL": "KUL", "PEN": "PEN", "SIN": "SIN", "BKK": "BKK",
    "JKT": "HLP", "MNL": "MNL", "HKG": "HKG", "TPE": "TPE",
    "SGN": "SGN", "HAN": "HAN", "DAC": "DAC", "BOM": "BOM",
    "DEL": "DEL", "CGK": "CGK", "SUB": "SUB", "CEB": "CEB",
}

aliases = {row["code"]: row for row in csv.DictReader((ROOT / "data" / "network" / "hub_aliases.csv").open(encoding="utf-8"))}
source_rows = list(csv.DictReader((GEO / "airports_source.csv").open(encoding="utf-8")))
hubs = []
for code, iata in AIRPORT_IATA.items():
    matches = [row for row in source_rows if row["iata_code"] == iata]
    if len(matches) != 1:
        raise ValueError(f"Expected one airport for {code} ({iata}), found {len(matches)}")
    row = matches[0]
    hubs.append({
        "code": code,
        "location": aliases[code]["name"],
        "airport": row["name"],
        "iata": iata,
        "icao": row["ident"],
        "latitude": float(row["latitude_deg"]),
        "longitude": float(row["longitude_deg"]),
        "coordinateSource": "OurAirports airports.csv",
    })

(GEO / "hubCoordinates.json").write_text(json.dumps(hubs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

countries = json.loads((GEO / "ne_50m_admin_0_countries.geojson").read_text(encoding="utf-8"))
region_names = {
    "Afghanistan", "Bangladesh", "Bhutan", "Brunei", "Cambodia", "China",
    "India", "Indonesia", "Laos", "Malaysia", "Myanmar", "Nepal",
    "Pakistan", "Philippines", "Singapore", "Sri Lanka", "Taiwan",
    "Thailand", "East Timor", "Vietnam", "Hong Kong S.A.R.", "Papua New Guinea",
}
features = [
    {"type": "Feature", "properties": {"name": feature["properties"]["ADMIN"]}, "geometry": feature["geometry"]}
    for feature in countries["features"]
    if feature["properties"]["ADMIN"] in region_names
]
missing = region_names - {feature["properties"]["name"] for feature in features}
if missing:
    raise ValueError(f"Missing Natural Earth features: {sorted(missing)}")
(GEO / "asiaCountries.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")), encoding="utf-8")

# Keep the exact organiser schedule inside the frontend so local preview works
# offline and Vite never needs to read beyond the frontend project root.
(GEO / "legs.csv").write_bytes((ROOT / "data" / "network" / "legs.csv").read_bytes())
print(f"Generated {len(hubs)} hubs, {len(features)} country polygons, and copied legs.csv")
