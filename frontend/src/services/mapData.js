// Map geography: hub coordinates, country outlines and the scheduled lanes grouped from legs.csv.
// Disruptions come from the backend (/events, /network), never from this file.
import { csvParse } from 'd3-dsv';
import hubCoordinates from '../geo/hubCoordinates.json';
import countryData from '../geo/asiaCountries.geojson?raw';
import legsCsv from '../geo/legs.csv?raw';
import aliasesCsv from '../geo/lane_aliases.csv?raw';

export const hubs = hubCoordinates;
export const countries = JSON.parse(countryData);
export const legs = csvParse(legsCsv);
export const laneAliases = csvParse(aliasesCsv);
export const hubByCode = Object.fromEntries(hubs.map((hub) => [hub.code, hub]));

export const laneKey = (origin, dest, mode) => `${origin}|${dest}|${mode}`;
const laneGroups = new Map();
for (const leg of legs) {
  const key = laneKey(leg.origin, leg.dest, leg.mode);
  if (!laneGroups.has(key)) laneGroups.set(key, { key, origin: leg.origin, dest: leg.dest, mode: leg.mode, count: 0, legIds: [], firstDeparture: leg.depart, lastDeparture: leg.depart });
  const lane = laneGroups.get(key);
  lane.count += 1;
  lane.legIds.push(leg.leg_id);
  if (leg.depart < lane.firstDeparture) lane.firstDeparture = leg.depart;
  if (leg.depart > lane.lastDeparture) lane.lastDeparture = leg.depart;
}
export const lanes = [...laneGroups.values()].sort((a, b) => a.key.localeCompare(b.key));
