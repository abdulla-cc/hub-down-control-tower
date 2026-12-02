import React, { useMemo, useState } from 'react';
import { geoMercator, geoPath } from 'd3-geo';
import { controlTowerService as service } from './services/controlTowerService.js';
import { layoutHubLabels, placeRouteBadges } from './mapLayout.js';
import GeographicCanvas from './GeographicCanvas.jsx';
import BusIcon from './BusIcon.jsx';
import ServiceState from './ServiceState.jsx';

const START = service.start;
const { countries, hubByCode, hubs, lanes } = service.network;


const WIDTH = 1000;
const HEIGHT = 560;
const PRESETS = [0, 14, 22, 30, 36, 48, 96];
const clampHour = (value) => Math.max(0, Math.min(96, value));
const timeLabel = (hour) => new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kuala_Lumpur', weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(START + hour * 3600000)) + ' MYT';
const windowLabel = (event) => `h${event.from}–h${event.to} · ${timeLabel(event.from)} to ${timeLabel(event.to)}`;
const scheduledLane = (event) => lanes.find((lane) => lane.origin === event.origin && lane.dest === event.dest && lane.mode === event.mode);
const eventKey = (event) => `${event.source}-${event.type === 'hub' ? event.hub : `${event.origin}-${event.dest}-${event.mode}`}-${event.from}`;

function MapLegend() {
  return <div className="geo-legend" aria-label="Map legend">
    <span><i className="geo-key air-route" /> Air route</span>
    <span><i className="geo-key road-route" /> Road route</span>
    <span><i className="geo-key normal-route" /> Running normally</span>
    <span><i className="geo-key cancelled-lane" /> Cancelled now</span>
    <span><i className="geo-key upcoming-lane" /> Will be cancelled later</span>
    <span><i className="geo-key upcoming-hub" /> Hub reduced later</span>
    <span><i className="geo-key normal-hub" /> Normal hub</span>
    <span><i className="geo-key reduced-hub" /> Reduced hub</span>
  </div>;
}

function Timeline({ hour, setHour, playing, setPlaying }) {
  const move = (delta) => setHour((current) => clampHour(current + delta));
  return <section className="geo-timeline" aria-label="Network timeline"><div className="geo-time-heading"><div><strong>Timeline · hour 0–96</strong><span className="geo-time-value"><b>Hour {Number(hour.toFixed(2))}</b> · {timeLabel(hour)}</span></div><div className="geo-play-controls"><button className="button dark" onClick={() => setPlaying(true)} disabled={playing || hour >= 96} aria-label="Play network timeline">▶ Play</button><button className="button outline" onClick={() => setPlaying(false)} disabled={!playing} aria-label="Pause network timeline">Ⅱ Pause</button></div></div><div className="geo-shortcuts"><button className="button outline" onClick={() => move(-3)} disabled={hour <= 0} aria-label="Back 3 hours">− 3 h</button><button className="button outline" onClick={() => move(3)} disabled={hour >= 96} aria-label="Forward 3 hours">+ 3 h</button><span>Jump to</span>{PRESETS.map((preset) => <button key={preset} className="geo-preset" aria-label={`Jump to hour ${preset}`} aria-pressed={hour === preset} onClick={() => setHour(preset)}>{preset === 14 ? 'Now · h14' : `h${preset}`}</button>)}</div><input className="time-range geo-full-range" type="range" min="0" max="96" step="0.25" value={hour} onChange={(event) => setHour(Number(event.target.value))} aria-label="Network hour" style={{ '--progress': `${hour / 96 * 100}%` }} /><div className="range-labels"><span>Hour 0</span><span>24</span><span>48</span><span>72</span><span>Hour 96</span></div><p className="subtle">Play advances one simulated hour per second. Shortcuts and slider work while playing or paused.</p></section>;
}

function SelectionSummary({ selection, hour, onClear, onEmail, provider }) {
  const { activeEventsAt, hubEventsAt, laneEventsAt, nextRelevantEvent } = provider;
  const hub = selection.type === 'hub' ? hubByCode[selection.code] : null;
  const lane = selection.type === 'lane' ? selection.lane : null;
  const hubEvents = hub ? hubEventsAt(hub.code, hour) : [];
  const connectedEvents = hub ? activeEventsAt(hour).filter((event) => event.type === 'cancel' && scheduledLane(event) && (event.origin === hub.code || event.dest === hub.code)) : [];
  const events = hub ? [...hubEvents, ...connectedEvents] : lane ? laneEventsAt(lane, hour) : [];
  const next = hub || lane ? nextRelevantEvent(selection, hour) : null;
  const connected = hub ? lanes.filter((item) => item.origin === hub.code || item.dest === hub.code) : [];
  const destinations = new Set(connected.map((item) => item.origin === hub?.code ? item.dest : item.origin));
  return <section className="geo-selection geo-detail-card" aria-label="Selected map item">{hub || lane ? <><div className="geo-selection-heading"><div><strong>{hub ? `${hub.location} (${hub.code})` : `${lane.origin} → ${lane.dest} · ${lane.mode.toUpperCase()}`}</strong><span>{hub ? `${destinations.size} connected hubs · ${connected.length} scheduled directed route groups` : `${lane.count} scheduled departures in legs.csv · ${lane.legIds[0]} to ${lane.legIds.at(-1)}`}</span></div><span className={`pill ${hubEvents.length || (lane && events.length) ? 'critical' : 'trusted'}`}>{hub ? hubEvents.length ? 'Reduced now' : 'Normal now' : events.length ? 'Cancelled now' : 'Scheduled now'}</span><button className="source-link-button" onClick={onClear}>Clear selection</button></div><div className="geo-selection-status">{events.length ? events.map((event) => <div className="geo-selection-line" key={eventKey(event)}><b>{event.type === 'hub' ? `${Math.round(event.factor * 100)}% capacity remains until h${event.to}` : `${event.origin} → ${event.dest} ${event.mode}: cancelled until h${event.to}`}</b><span>{windowLabel(event)}</span><button className="source-link-button" onClick={() => onEmail(event.source)}>Open source email {event.source} →</button></div>) : <span>No active disruption on this hub or its routes at hour {Number(hour.toFixed(2))}.</span>}{next && <div className="geo-selection-upcoming"><b>Upcoming: {next.type === 'hub' ? `${Math.round(next.factor * 100)}% capacity` : `${next.mode} cancellation`}</b><span>{windowLabel(next)}</span><button className="source-link-button" onClick={() => onEmail(next.source)}>Open {next.source} →</button></div>}</div></> : <p>Select a hub or route to see its scheduled connections, status, disruption window, and source email.</p>}</section>;
}

function DisruptionsPanel({ hour, onSelectHub, onSelectLane, onEmail, provider, live }) {
  const { noticeEvents, effectiveEvent } = provider;
  const published = noticeEvents.map((event) => effectiveEvent(event, hour)).filter((event) => event && event.to > hour && (event.type === 'hub' || scheduledLane(event)));
  published.sort((a, b) => Number(a.from > hour) - Number(b.from > hour) || a.from - b.from || a.source.localeCompare(b.source));
  return <section className="card geo-events-card"><div className="geo-panel-title">Disruptions and their source <span>{live ? 'Connected notice state' : 'Scenario notice state'}</span></div><div className="geo-event-list">{published.length ? published.map((event) => { const current = event.from <= hour; const lane = event.type === 'cancel' ? scheduledLane(event) : null; return <div className="geo-event-row" key={eventKey(event)}><span className={`pill ${current ? 'critical' : 'later'}`}>{current ? 'Active' : 'Later'}</span><button className="geo-event-select" onClick={() => event.type === 'hub' ? onSelectHub(event.hub) : onSelectLane(lane)}><strong>{event.type === 'hub' ? `${event.hub} · ${Math.round(event.factor * 100)}% capacity` : `${event.origin} → ${event.dest} · ${event.mode} cancelled`}</strong><small>h{event.from}–h{event.to} · {event.type === 'hub' ? 'hub' : 'directed lane'}</small></button><button className="source-link-button" onClick={() => onEmail(event.source)} aria-label={`Open source email ${event.source}`}>{event.source} →</button></div>; }) : <p className="subtle">No published active or upcoming disruptions at this hour.</p>}</div></section>;
}

function KeyAccountPanel({ impact, accounts, live, impactHour }) {
  const displayedAccounts = accounts ?? (live ? [] : service.keyAccounts);
  return <section className="card geo-key-accounts"><div className="geo-panel-title">Key-account exposure</div><p>{live ? (impactHour == null ? 'Loading planner exposure...' : `Planner result at hour ${Number(impactHour.toFixed(2))} from the connected service.`) : `${impact.message} Account roster from KAC-2026.`}</p><div className="geo-account-list">{displayedAccounts.map((account) => <div key={account.code || account.account}><strong>{account.code || account.account} · {account.name}</strong><span>Manager: {account.manager || account.account_manager}</span><small>{live ? `${account.delivered_pct}% delivered; ${account.late} late; ${account.undelivered} undelivered` : 'Exposure: awaiting planner'}</small></div>)}</div></section>;
}

export default function NetworkMap({ hour, setHour, playing, setPlaying, onEmail, live }) {
  const provider = live?.provider || service.network;
  const { activeEventsAt, effectiveEvent, hubEventsAt, laneEventsAt, noticeEvents } = provider;
  const [modes, setModes] = useState({ air: true, road: true });
  const [scope, setScope] = useState('selected');
  const [selection, setSelection] = useState({ type: 'hub', code: 'SIN' });
  const [hovered, setHovered] = useState(null);
  const projection = useMemo(() => geoMercator().fitExtent([[25, 20], [WIDTH - 24, HEIGHT - 22]], { type: 'MultiPoint', coordinates: [[63, -14], [135, 35]] }).clipExtent([[0, 0], [WIDTH, HEIGHT]]), []);
  const path = useMemo(() => geoPath(projection), [projection]);
  const labels = useMemo(() => layoutHubLabels(hubs, projection, WIDTH, HEIGHT), [projection]);
  const active = activeEventsAt(hour);
  const activeHubCodes = new Set(active.filter((event) => event.type === 'hub').map((event) => event.hub));
  const upcoming = noticeEvents.map((event) => effectiveEvent(event, hour)).filter((event) => event && event.from > hour && event.to > hour);
  const futureHubEvents = Object.fromEntries(upcoming.filter((event) => event.type === 'hub').map((event) => [event.hub, event]));
  const futureLaneKeys = new Set(upcoming.filter((event) => event.type === 'cancel' && scheduledLane(event)).map((event) => `${event.origin}|${event.dest}|${event.mode}`));
  const selectedHub = selection.type === 'hub' ? selection.code : null;
  const selectedLane = selection.type === 'lane' ? selection.lane : null;
  const nearLane = (lane) => selectedHub ? lane.origin === selectedHub || lane.dest === selectedHub : selectedLane ? lane.origin === selectedLane.origin || lane.dest === selectedLane.dest : true;
  const visibleLanes = lanes.filter((lane) => modes[lane.mode] && (scope === 'all' || nearLane(lane) || laneEventsAt(lane, hour).length));
  const badgeRoutes = [...visibleLanes].sort((a, b) => Number(laneEventsAt(b, hour).length > 0) - Number(laneEventsAt(a, hour).length > 0));
  const routeBadges = placeRouteBadges(badgeRoutes, projection, hubByCode, hubs, labels);
  const selectedConnected = new Set(lanes.filter((lane) => selectedHub && (lane.origin === selectedHub || lane.dest === selectedHub)).flatMap((lane) => [lane.origin, lane.dest]));
  const selectHub = (code) => { setSelection({ type: 'hub', code }); setHovered(null); };
  const selectLane = (lane) => { setSelection({ type: 'lane', lane }); setHovered(null); };
  const cancelledCount = active.filter((event) => event.type === 'cancel' && scheduledLane(event)).length;
  const impact = live ? (live.impact ? { state: 'ready', data: live.impact } : { state: 'loading', message: 'Loading planner impact...' }) : service.getImpact(hour);

  return <>
    <div className="page-heading"><div><h1>Network and impact</h1><p>Real geographic hubs and scheduled lanes. {live ? 'Notice and planner state from the connected service.' : 'Scenario notices shown; planner impact is unavailable.'}</p></div>{!live && <span className="preview-label">Scenario data</span>}</div>
    <div className="geo-summary"><div><strong>{hubs.length}</strong><span>verified airport hubs</span></div><div><strong>{lanes.length}</strong><span>scheduled directed route groups</span></div><div><strong>{activeHubCodes.size}</strong><span>reduced hubs now</span></div><div><strong>{cancelledCount}</strong><span>cancelled scheduled lanes now</span></div></div>
    <div className="network-grid geo-layout"><section className="card geo-card"><div className="geo-toolbar"><div className="section-title">Hubs and lanes at hour {Number(hour.toFixed(2))}</div><div className="geo-toggles"><button className="geo-mode-button" aria-pressed={modes.air} onClick={() => setModes((current) => ({ ...current, air: !current.air }))}><span aria-hidden="true">âœˆ</span> Air</button><button className="geo-mode-button" aria-pressed={modes.road} onClick={() => setModes((current) => ({ ...current, road: !current.road }))}><BusIcon /> Road</button><div role="group" aria-label="Which routes to show" className="geo-scope"><button aria-pressed={scope === 'selected'} onClick={() => setScope('selected')}>Near selected hub</button><button aria-pressed={scope === 'all'} onClick={() => setScope('all')}>All routes</button></div></div></div><MapLegend />
      <GeographicCanvas width={WIDTH} height={HEIGHT} countries={countries} path={path} projection={projection} labels={labels} visibleLanes={visibleLanes} routeBadges={routeBadges} activeHubCodes={activeHubCodes} futureHubEvents={futureHubEvents} futureLaneKeys={futureLaneKeys} selectedHub={selectedHub} selectedLane={selectedLane} selectedConnected={selectedConnected} scope={scope} hour={hour} hovered={hovered} setHovered={setHovered} selectHub={selectHub} selectLane={selectLane} provider={provider} />
      <SelectionSummary provider={provider} selection={selection} hour={hour} onClear={() => setSelection({ type: 'none' })} onEmail={onEmail} /><Timeline hour={hour} setHour={setHour} playing={playing} setPlaying={setPlaying} /><div className="geo-attribution">Map: Natural Earth 1:50m (public domain) · Airport coordinates: OurAirports (public domain) · Projection: d3-geo · Routes: supplied legs.csv · <a href="/THIRD_PARTY_NOTICES.txt" target="_blank" rel="noreferrer">Licences and attribution</a></div></section>
      <aside className="network-side geo-side"><DisruptionsPanel provider={provider} live={!!live} hour={hour} onSelectHub={selectHub} onSelectLane={selectLane} onEmail={onEmail} /><KeyAccountPanel impact={impact} accounts={live?.impact?.key_accounts} live={!!live} impactHour={live?.impactHour} /><section className="card geo-impact-card"><div className="geo-panel-title">Shipment and cost impact</div>{live?.impact ? <div className="side-body"><strong>{live.impact.at_risk?.length ?? 0} shipments at risk</strong><p>Total plan cost at hour {Number(live.impactHour?.toFixed(2) ?? 0)}: {live.impact.cost?.total_cu} CU; plan revision {live.impact.plan_rev}</p></div> : <ServiceState result={impact} className="geo-impact-state" />}</section></aside></div>
  </>;
}
