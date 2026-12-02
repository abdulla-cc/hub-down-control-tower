import assert from 'node:assert/strict';
import { createLiveNetworkProvider } from '../src/services/liveViewData.js';

const events = [
  { event_id: 'EV-BKK', kind: 'hub_loss', hub: 'BKK', factor: 0.6, from_h: 7, to_h: 25, source_email_id: 'N008', history: [{ email_id: 'N008', change: 'created', at_h: 5 }, { email_id: 'N024', change: 'extended', at_h: 12 }] },
  { event_id: 'EV-DAC', kind: 'hub_loss', hub: 'DAC', factor: 0.5, from_h: 6, to_h: 15, source_email_id: 'N004', history: [{ email_id: 'N004', change: 'created', at_h: 2 }] },
  { event_id: 'EV-JKT', kind: 'hub_loss', hub: 'JKT', factor: 0.3, from_h: 12, to_h: 24, source_email_id: 'N007', history: [{ email_id: 'N007', change: 'created', at_h: 5 }, { email_id: 'N027', change: 'retracted', at_h: 13 }] },
  { event_id: 'EV-ROAD', kind: 'cancellation', origin: 'SIN', dest: 'DAC', mode: 'road', from_h: 3, to_h: 20, source_email_id: 'N001', history: [{ email_id: 'N001', change: 'created', at_h: 0 }] },
  { event_id: 'EV-AIR', kind: 'cancellation', origin: 'CEB', dest: 'TPE', mode: 'air', from_h: 21, to_h: 33, source_email_id: 'N012', history: [{ email_id: 'N012', change: 'created', at_h: 8 }] },
];
const snapshot = { h: 14, hubs: [
  { code: 'BKK', factor: 0.6, event_id: 'EV-BKK', source_email_id: 'N024' },
  { code: 'DAC', factor: 0.5, event_id: 'EV-DAC', source_email_id: 'N004' },
  { code: 'JKT', factor: 1, event_id: null, source_email_id: null },
], cancellations: [{ event_id: 'EV-ROAD', origin: 'SIN', dest: 'DAC', mode: 'road', from_h: 3, to_h: 20, source_email_id: 'N001' }] };

const provider = createLiveNetworkProvider(snapshot, events);
assert.deepEqual([provider.hubEventsAt('BKK', 14)[0].from, provider.hubEventsAt('BKK', 14)[0].to], [7, 25]);
assert.deepEqual([provider.hubEventsAt('DAC', 14)[0].from, provider.hubEventsAt('DAC', 14)[0].to], [6, 15]);
for (const hour of [14.1, 14.4, 14.8, 15.2, 17.9]) {
  assert.ok(provider.hubEventsAt('BKK', hour).length, `BKK disappeared at h${hour}`);
  assert.ok(provider.laneEventsAt({ origin: 'SIN', dest: 'DAC', mode: 'road' }, hour).length, `Cancelled lane disappeared at h${hour}`);
  assert.equal(provider.hubEventsAt('JKT', hour).length, 0, `N007 reappeared at h${hour}`);
}
assert.ok(provider.laneEventsAt({ origin: 'CEB', dest: 'TPE', mode: 'air' }, 22).length);
assert.equal(provider.hubEventsAt('DAC', 15.2).length, 0);
console.log('Connected map windows, playback highlights, retraction, and air cancellation: OK');
