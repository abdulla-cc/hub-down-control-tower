# Offline geographic data

`asiaCountries.geojson` is a 22-feature regional extract of **Natural Earth 1:50m Admin 0 Countries**. It supplies country boundaries and coastlines with no tile service. Natural Earth data is public domain. Attribution is not legally required, but the map displays **“Map: Natural Earth (public domain)”** for clarity. Source: https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_50m_admin_0_countries.geojson and terms: https://www.naturalearthdata.com/about/terms-of-use/

`hubCoordinates.json` has all 16 hub coordinates from **OurAirports airports.csv**, also public domain. Each row includes the exact airport name, IATA and ICAO identifiers, and source. The mapping from the challenge's `JKT` hub to Halim airport `HLP` is explicit; `CGK` maps to Soekarno-Hatta. Source: https://ourairports.com/data/ and https://davidmegginson.github.io/ourairports-data/airports.csv

`legs.csv` is an unchanged local copy of `../../../data/network/legs.csv`, supplied by the organisers. The UI parses it and groups departures by **directed origin, destination, and mode**. Only those groups are drawn. `lane_aliases.csv` is likewise copied from the supplied data to expand the Corridor Alpha notice.

`scripts/build_geo_data.py` documents how the coordinate and country files were generated. The two large downloaded source files were removed after the smaller offline outputs were made.

Map rendering uses **d3-geo** (ISC license) for a Mercator projection and SVG paths; CSV parsing uses **d3-dsv** (ISC license). No online tiles or external map requests are used.
