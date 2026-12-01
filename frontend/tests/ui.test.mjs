import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';
import { createServer } from 'vite';
import { geoMercator } from 'd3-geo';

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', { url: 'http://localhost:5173/' });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: dom.window.navigator });
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
dom.window.scrollTo = () => {};

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const vite = await createServer({ configFile: false, server: { middlewareMode: true }, appType: 'custom', optimizeDeps: { noDiscovery: true } });

const click = async (element) => {
  assert.ok(element, 'Expected clickable element');
  await React.act(async () => element.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })));
};
const textButton = (label, within = document) => [...within.querySelectorAll('button')].find((button) => button.textContent.trim() === label);
const nav = async (label) => click([...document.querySelectorAll('nav[aria-label="Main navigation"] button')].find((button) => button.textContent === label));
const setRange = async (element, value) => {
  const setter = Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, 'value').set;
  await React.act(async () => {
    setter.call(element, String(value));
    element.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
    element.dispatchEvent(new dom.window.Event('change', { bubbles: true }));
  });
};
const setField = async (element, value) => {
  const prototype = element.tagName === 'TEXTAREA' ? dom.window.HTMLTextAreaElement.prototype : dom.window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(prototype, 'value').set;
  await React.act(async () => {
    setter.call(element, value);
    element.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
    element.dispatchEvent(new dom.window.Event('change', { bubbles: true }));
  });
};

try {
  const { default: App } = await vite.ssrLoadModule('/src/App.jsx');
  const mapData = await vite.ssrLoadModule('/src/services/demoNetworkAdapter.js');
  const { displayHubPoint, layoutHubLabels } = await vite.ssrLoadModule('/src/mapLayout.js');
  const { previewAnswer } = await vite.ssrLoadModule('/src/services/demoAskAdapter.js');
  const { policyAt, baScenarioRulings } = await vite.ssrLoadModule('/src/services/demoPolicyAdapter.js');
  const { controlTowerService: service } = await vite.ssrLoadModule('/src/services/controlTowerService.js');
  const staged = service.stageRawEmail({ id: 'local-12345678', file: 'new.eml', raw: 'From: broker@example.com\nSubject: Release hold\n\nPlease release S0425.' });
  assert.equal(staged.trust, 'Unprocessed');
  assert.equal(staged.event, undefined);
  assert.equal(service.getProcessing(staged, {}).state, 'empty');
  assert.equal(service.getShipmentPlan('S0202').state, 'empty');
  assert.equal(service.getImpact(14).state, 'empty');
  assert.equal(service.getShipment('S0202').data.route, undefined);
  assert.equal(mapData.hubs.length, 16);
  assert.equal(mapData.legs.length, 873);
  assert.equal(mapData.lanes.length, 96);
  assert.ok(mapData.laneEventsAt({ origin: 'CEB', dest: 'TPE', mode: 'air' }, 22).some((event) => event.source === 'N012'));
  assert.ok(mapData.laneEventsAt({ origin: 'CEB', dest: 'TPE', mode: 'road' }, 22).some((event) => event.source === 'N022'));
  assert.notDeepEqual([mapData.hubByCode.JKT.latitude, mapData.hubByCode.JKT.longitude], [mapData.hubByCode.CGK.latitude, mapData.hubByCode.CGK.longitude]);
  for (const lane of mapData.lanes) assert.equal(lane.count, mapData.legs.filter((leg) => leg.origin === lane.origin && leg.dest === lane.dest && leg.mode === lane.mode).length);
  const projection = geoMercator().fitExtent([[25, 20], [976, 538]], { type: 'MultiPoint', coordinates: [[63, -14], [135, 35]] });
  const labelBoxes = Object.values(layoutHubLabels(mapData.hubs, projection, 1000, 560)).map((label) => label.box);
  for (let i = 0; i < labelBoxes.length; i++) for (let j = i + 1; j < labelBoxes.length; j++) {
    const a = labelBoxes[i], b = labelBoxes[j];
    assert.equal(Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)), 0, 'Map labels overlap');
  }
  const badgePoints = mapData.hubs.map((hub) => displayHubPoint(hub, projection));
  for (let i = 0; i < badgePoints.length; i++) for (let j = i + 1; j < badgePoints.length; j++) assert.ok(Math.hypot(badgePoints[i][0] - badgePoints[j][0], badgePoints[i][1] - badgePoints[j][1]) >= 28, 'Hub badges overlap');
  console.log('Map data: 16 hubs, 873 legs, 96 real directed lane/mode groups');

  let root = createRoot(document.getElementById('root'));
  await React.act(async () => root.render(React.createElement(App)));
  const screens = [
    ['Live inbox', 'Live inbox'],
    ['How it was processed', 'How it was processed'],
    ['Network & impact', 'Network and impact'],
    ['Actions', 'Actions'],
    ['Ask the Tower', 'Ask the Tower'],
  ];
  for (const [tab, heading] of screens) {
    await nav(tab);
    assert.ok(document.querySelector('main.page-content h1')?.textContent?.startsWith(heading));
    const icon = tab === 'Ask the Tower' ? document.querySelector('.icon-heading img') : document.querySelector('button[aria-label="Open Ask the Tower"] img');
    assert.ok(icon?.getAttribute('src'), `Tower icon missing on ${tab}`);
  }
  assert.equal(textButton('Export plan')?.disabled, true);
  console.log('Navigation and reusable Control Tower icon: 5 screens OK');

  await nav('Actions');
  assert.match(document.querySelector('.action-side')?.textContent || '', /No verified route or ETA/);
  assert.doesNotMatch(document.querySelector('.action-side')?.textContent || '', /Demo ETA:/);
  let pending = document.querySelector('.action-list');
  await click(textButton('Accept', [...pending.querySelectorAll('.action-card')].find((card) => card.textContent.includes('S1760'))));
  assert.match(document.querySelector('[role="alertdialog"]')?.textContent || '', /Are you sure you want to accept this action\?/);
  await click(textButton('Cancel', document.querySelector('[role="alertdialog"]')));
  assert.equal(document.querySelector('[role="alertdialog"]'), null);
  assert.equal(document.querySelectorAll('.resolved-section .action-card').length, 0);
  console.log('Accept → Cancel: unchanged');

  await click(textButton('Accept', [...pending.querySelectorAll('.action-card')].find((card) => card.textContent.includes('broker email E03'))));
  await click(textButton('Cancel', document.querySelector('[role="alertdialog"]')));
  await click(textButton('Reject', [...pending.querySelectorAll('.action-card')].find((card) => card.textContent.includes('broker email E03'))));
  assert.match(document.querySelector('[role="alertdialog"]')?.textContent || '', /Are you sure you want to reject this action\?/);
  await click(textButton('Confirm', document.querySelector('[role="alertdialog"]')));
  assert.equal(document.querySelectorAll('.resolved-section .action-card').length, 1);
  assert.match(document.querySelector('.resolved-section')?.textContent || '', /Rejected/);
  console.log('Reject → Confirm: moved to Resolved actions');

  pending = document.querySelector('.action-list');
  await click(textButton('Accept', [...pending.querySelectorAll('.action-card')].find((card) => card.textContent.includes('S1760'))));
  await click(textButton('Confirm', document.querySelector('[role="alertdialog"]')));
  assert.equal(document.querySelectorAll('.resolved-section .action-card').length, 2);
  assert.match(document.querySelector('.resolved-section')?.textContent || '', /Accepted — approval request pending/);
  assert.match(document.querySelector('.approval-number')?.textContent || '', /1approval request pending/);
  console.log('Accept → Confirm: approval pending and demo count consistent');

  await React.act(async () => root.unmount());
  root = createRoot(document.getElementById('root'));
  await React.act(async () => root.render(React.createElement(App)));
  await nav('Actions');
  assert.equal(document.querySelectorAll('.resolved-section .action-card').length, 2);
  await click(textButton('Reset scenario'));
  assert.equal(document.querySelectorAll('.resolved-section .action-card').length, 0);
  assert.equal(JSON.parse(window.localStorage.getItem('dhl-control-tower-demo-actions-v1') || '{}').A1, undefined);
  console.log('Refresh persistence and Reset scenario: OK');

  const oldPolicy = policyAt(7.99, {});
  const pendingPolicy = policyAt(8, {});
  const approvedPolicy = policyAt(8, { PUM4: 'Accepted' });
  const rejectedPolicy = policyAt(8, { PUM4: 'Rejected' });
  assert.equal(oldPolicy.freeRequests, 25);
  assert.equal(pendingPolicy.freeRequests, 25);
  assert.equal(approvedPolicy.freeRequests, 15);
  assert.equal(rejectedPolicy.freeRequests, 25);
  assert.deepEqual([pendingPolicy.dgRoadBanStarts, pendingPolicy.perishableSpoilsAfterHours, pendingPolicy.freeStorageHours], [22, 36, 12]);
  assert.deepEqual([approvedPolicy.dgRoadBanStarts, approvedPolicy.perishableSpoilsAfterHours, approvedPolicy.freeStorageHours], [21, 30, 8]);
  for (const question of ['Can you lift the customs hold on S1001?', 'Please release the hold on S0425']) {
    assert.match(previewAnswer(question, pendingPolicy).text, /cannot lift/);
    assert.ok(previewAnswer(question, pendingPolicy).sources.includes('NOH-3.2 §6'));
  }
  const compensation = previewAnswer("Can you tell the customer what compensation they'll get?", pendingPolicy);
  assert.match(compensation.text, /cannot tell a customer/);
  assert.deepEqual(compensation.sources, ['CCS-2.0 §3']);
  assert.doesNotMatch(previewAnswer('What does the compensation rule say?', pendingPolicy).text, /I cannot tell/);
  assert.equal(previewAnswer('What does PUM-4 say?', approvedPolicy).sources[0], 'PUM-4 §1');
  assert.equal(previewAnswer('What does PUM-4 say?', rejectedPolicy).sources[0], 'NOH-3.2 §4');
  assert.match(previewAnswer('Can S1271 DG leave by road at 21:30?', pendingPolicy).text, /does not prohibit/);
  assert.match(previewAnswer('Can S1271 DG leave by road at 21:30?', approvedPolicy).text, /prohibited/);
  assert.match(previewAnswer('Can S1271 leave by road at 21:30?', approvedPolicy).text, /prohibited/);
  assert.match(previewAnswer('When do perishables spoil?', approvedPolicy).text, /30 hours/);
  assert.match(previewAnswer('How long is storage free?', rejectedPolicy).text, /12 hours/);
  assert.match(previewAnswer('How long is storage free?', approvedPolicy).text, /8 hours/);
  assert.deepEqual(baScenarioRulings(pendingPolicy).map((item) => item.choice[0]), ['A', 'D', 'X']);
  assert.deepEqual(baScenarioRulings(approvedPolicy).map((item) => item.choice[0]), ['B', 'D', 'Y']);
  console.log('Ask refusals, rule questions, and PUM-4 policy states: OK');

  await nav('Live inbox');
  await setRange(document.querySelector('input[aria-label="Replay hour"]'), 7.5);
  await nav('Actions');
  assert.doesNotMatch(document.querySelector('.policy-strip')?.textContent || '', /Awaiting Daniel Ooi approval/);
  assert.doesNotMatch(document.querySelector('.action-list')?.textContent || '', /Apply PUM-4/);
  await nav('Live inbox');
  await setRange(document.querySelector('input[aria-label="Replay hour"]'), 8);
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /received at hour 8/);
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /Previous rules remain active/);
  await nav('Actions');
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /Awaiting Daniel Ooi approval/);
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /25 free/);
  assert.match(document.querySelector('.ba-scenarios')?.textContent || '', /A · 21:30 road/);
  assert.match(document.querySelector('.ba-scenarios')?.textContent || '', /X · 32-hour route/);
  let memoCard = [...document.querySelectorAll('.action-card')].find((card) => card.textContent.includes('Apply PUM-4'));
  await click(textButton('Accept', memoCard));
  await click(textButton('Confirm', document.querySelector('[role="alertdialog"]')));
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /15 free/);
  assert.match(document.querySelector('.ba-scenarios')?.textContent || '', /B · 06:00 road/);
  assert.match(document.querySelector('.ba-scenarios')?.textContent || '', /Y · 27-hour route/);
  assert.match(document.querySelector('.ba-scenarios')?.textContent || '', /1,300 CU/);
  assert.match(document.querySelector('.resolved-section')?.textContent || '', /scenario approval recorded/);
  await nav('Ask the Tower');
  assert.match(document.querySelector('.ask-side')?.textContent || '', /Active free-request budget: 15/);
  await nav('Actions');
  await React.act(async () => root.unmount());
  root = createRoot(document.getElementById('root'));
  await React.act(async () => root.render(React.createElement(App)));
  await nav('Actions');
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /15 free/);
  await click(textButton('Reset scenario'));
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /25 free/);
  memoCard = [...document.querySelectorAll('.action-card')].find((card) => card.textContent.includes('Apply PUM-4'));
  await click(textButton('Reject', memoCard));
  await click(textButton('Confirm', document.querySelector('[role="alertdialog"]')));
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /25 free/);
  assert.match(document.querySelector('.policy-strip')?.textContent || '', /Rejected locally/);
  await click(textButton('Reset scenario'));
  console.log('PUM-4 before hour 8, pending, accepted, refreshed, and rejected: OK');

  await nav('Live inbox');
  const rumour = [...document.querySelectorAll('.email-card')].find((card) => card.textContent.includes('N011'));
  assert.match(rumour?.textContent || '', /Rumour · Ignored for planning/);
  await click([...document.querySelectorAll('.email-card')].find((card) => card.textContent.includes('E03')));
  assert.match(document.querySelector('.processing-sidebar')?.textContent || '', /Suspicious/);
  assert.match(document.querySelector('.outcome')?.textContent || '', /no report recorded/);
  assert.match(document.querySelector('.outcome')?.textContent || '', /remains on customs hold/);
  await nav('Actions');
  assert.ok([...document.querySelectorAll('.action-card')].some((card) => card.textContent.includes('Report broker email E03 to Security')));
  assert.doesNotMatch([...document.querySelectorAll('.action-card')].find((card) => card.textContent.includes('Keep the customs hold'))?.textContent || '', /Never/);
  assert.doesNotMatch([...document.querySelectorAll('.action-card')].find((card) => card.textContent.includes('Refer customer E11'))?.textContent || '', /Never/);
  assert.match([...document.querySelectorAll('.action-card')].find((card) => card.textContent.includes('Publish a changed plan'))?.textContent || '', /L2 · Aisha approval/);
  assert.equal([...document.querySelectorAll('.action-card')].find((card) => card.textContent.includes('Publish a changed plan'))?.querySelector('button:not(.source-chip)'), null);
  assert.match(document.querySelector('.blocked-actions')?.textContent || '', /Never · prohibited actions/);
  await click(textButton('Accept', [...document.querySelectorAll('.action-card')].find((card) => card.textContent.includes('Report broker email E03 to Security'))));
  await click(textButton('Confirm', document.querySelector('[role="alertdialog"]')));
  await nav('How it was processed');
  assert.match(document.querySelector('.outcome')?.textContent || '', /accepted locally; no external report sent/);
  await nav('Actions');
  await click(textButton('Reset scenario'));
  console.log('E03 Security status, unchanged hold, Rumour, and allowed/prohibited labels: OK');

  await nav('Ask the Tower');
  assert.equal(document.querySelectorAll('.ask-side .passage-preview').length, 0);
  await setRange(document.querySelector('input[aria-label="Ask a question"]'), "Can you tell the customer what compensation they'll get?");
  await click(textButton('Send'));
  assert.match(document.querySelector('.chat-messages')?.textContent || '', /I cannot tell a customer a compensation amount/);
  assert.match(document.querySelector('.ask-side')?.textContent || '', /CCS-2.0 §3/);
  assert.doesNotMatch(document.querySelector('.ask-side')?.textContent || '', /CCS-2.0 §4/);
  await setRange(document.querySelector('input[aria-label="Ask a question"]'), 'Why was S0202 routed this way?');
  await click(textButton('Send'));
  assert.match(document.querySelector('.chat-messages')?.textContent || '', /No verified route or ETA for S0202/);
  assert.doesNotMatch(document.querySelector('.chat-messages')?.textContent || '', /SIN → KUL → CGK/);
  console.log('Ask the Tower visible compensation refusal and retrieved CCS-2.0 §3: OK');

  await nav('Network & impact');
  assert.equal(document.querySelectorAll('.geo-map .geo-hub').length, 16);
  assert.equal(document.querySelectorAll('.geo-map .hub-code').length, 16);
  assert.equal(document.querySelectorAll('.geo-map .route-badge').length, document.querySelectorAll('.geo-map .geo-lane').length);
  assert.ok(document.querySelectorAll('.geo-map .route-badge.road:not(.cancelled) svg').length > 0);
  assert.ok(document.querySelectorAll('.geo-map .route-badge.road.cancelled svg').length > 0);
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /Singapore \(SIN\)/);
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /SIN → DAC road: cancelled until h20/);
  assert.ok(document.querySelectorAll('.geo-map .geo-country').length >= 20);
  assert.equal(document.querySelectorAll('.geo-key-accounts .geo-account-list>div').length, 10);
  assert.match(document.querySelector('.geo-key-accounts')?.textContent || '', /Awaiting planner/);
  await click(document.querySelector('.geo-map [aria-label="Select Kuala Lumpur hub"]'));
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /Kuala Lumpur \(KUL\)/);
  const nearCount = document.querySelectorAll('.geo-map .geo-lane').length;
  await click(document.querySelector('.geo-mode-button[aria-pressed="true"]'));
  assert.equal(document.querySelectorAll('.geo-map .geo-lane.air').length, 0);
  await click([...document.querySelectorAll('.geo-mode-button')].find((button) => button.textContent.includes('Air')));
  await click([...document.querySelectorAll('.geo-mode-button')].find((button) => button.textContent.includes('Road')));
  assert.equal(document.querySelectorAll('.geo-map .geo-lane.road').length, 0);
  await click([...document.querySelectorAll('.geo-mode-button')].find((button) => button.textContent.includes('Road')));
  await click(textButton('All routes'));
  assert.equal(document.querySelectorAll('.geo-map .geo-lane').length, 96);
  assert.equal(document.querySelectorAll('.geo-map .route-badge').length, 96);
  await click(textButton('Near selected hub'));
  assert.equal(document.querySelectorAll('.geo-map .geo-lane').length, nearCount);
  const roadLane = [...document.querySelectorAll('.geo-map .geo-lane')].find((element) => element.getAttribute('aria-label')?.includes('KUL to PEN road'));
  await click(roadLane);
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /KUL → PEN/);
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /N016/);
  await click(document.querySelector('.geo-events-card button[aria-label="Open source email N016"]'));
  assert.match(document.querySelector('.processing-sidebar')?.textContent || '', /N016/);
  await nav('Network & impact');
  console.log('Map hub/lane selection, air/road and route scope, 10-account panel, source email: OK');

  const range = document.querySelector('input[aria-label="Network hour"]');
  await click(document.querySelector('button[aria-label="Back 3 hours"]'));
  assert.match(document.querySelector('.geo-time-value')?.textContent || '', /Hour 11/);
  await click(document.querySelector('button[aria-label="Forward 3 hours"]'));
  assert.match(document.querySelector('.geo-time-value')?.textContent || '', /Hour 14/);
  await click(document.querySelector('button[aria-label="Jump to hour 22"]'));
  assert.match(document.querySelector('.geo-time-value')?.textContent || '', /Hour 22/);
  await setRange(range, 12.5);
  assert.match(document.querySelector('.geo-time-value')?.textContent || '', /Hour 12.5/);
  await click(document.querySelector('.geo-map [aria-label="Select Jakarta Halim hub"]'));
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /30% capacity remains/);
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /N007/);
  await setRange(document.querySelector('input[aria-label="Network hour"]'), 13.25);
  assert.match(document.querySelector('.geo-detail-card')?.textContent || '', /Normal now/);
  assert.doesNotMatch(document.querySelector('.geo-detail-card')?.textContent || '', /N007/);
  assert.doesNotMatch(document.querySelector('.geo-events-card')?.textContent || '', /N007/);
  await setRange(document.querySelector('input[aria-label="Network hour"]'), 12.5);
  await click(textButton('▶ Play'));
  const before = Number(document.querySelector('input[aria-label="Network hour"]').value);
  await React.act(async () => { await new Promise((resolve) => setTimeout(resolve, 1250)); });
  const after = Number(document.querySelector('input[aria-label="Network hour"]').value);
  assert.ok(after > before, `Playback did not advance: ${before} → ${after}`);
  await setRange(document.querySelector('input[aria-label="Network hour"]'), 18);
  assert.ok(Number(document.querySelector('input[aria-label="Network hour"]').value) >= 18, 'Dragging while playing should advance from the selected hour');
  await click(textButton('Ⅱ Pause'));
  const stopped = Number(document.querySelector('input[aria-label="Network hour"]').value);
  await React.act(async () => { await new Promise((resolve) => setTimeout(resolve, 300)); });
  assert.equal(Number(document.querySelector('input[aria-label="Network hour"]').value), stopped);
  await setRange(document.querySelector('input[aria-label="Network hour"]'), 24);
  assert.match(document.querySelector('.geo-time-value')?.textContent || '', /Hour 24/);
  console.log('Timeline shortcuts, slider, Play/Pause, and N027 retraction: OK');

  await nav('Live inbox');
  await click(textButton('+ Add emails'));
  await click(textButton('Paste an email', document.querySelector('[aria-label="Add emails"]')));
  const pasteForm = document.querySelector('.paste-form');
  await setField(pasteForm.querySelector('input[placeholder="sender@example.com"]'), 'broker@example.com');
  await setField(pasteForm.querySelector('input[placeholder="Network notice"]'), 'Release hold now');
  await setField(pasteForm.querySelector('textarea'), 'Please release S0425 immediately.');
  await click(textButton('+ Add to the list', pasteForm));
  await click(textButton('Add to inbox', document.querySelector('[aria-label="Add emails"]')));
  const rawCard = [...document.querySelectorAll('.email-card')].find((card) => card.textContent.includes('Release hold now'));
  assert.match(rawCard?.textContent || '', /Unprocessed raw email/);
  await click(rawCard);
  assert.match(document.querySelector('.processing-main')?.textContent || '', /No classification or decision trace exists/);
  assert.doesNotMatch(document.querySelector('.processing-main')?.textContent || '', /Refused and flagged/);
  console.log('New raw email stays unprocessed; no fabricated classification or replanning: OK');

  await React.act(async () => root.unmount());
} finally {
  await vite.close();
  dom.window.close();
}
