// Opt-in smoke check against a locally running backend. Does not mutate backend state.
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';
import { createServer } from 'vite';

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', { url: 'http://localhost:5173/' });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: dom.window.navigator });
dom.window.scrollTo = () => {};
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const vite = await createServer({ configFile: false, server: { middlewareMode: true }, appType: 'custom', optimizeDeps: { noDiscovery: true } });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
try {
  const { default: LiveApp } = await vite.ssrLoadModule('/src/LiveApp.jsx');
  const { chatAnswerForView, createLiveNetworkProvider } = await vite.ssrLoadModule('/src/services/liveViewData.js');
  const guarded = chatAnswerForView('Which documents are outdated?', { answer: 'Unrelated claim', citations: [{ doc_id: 'NOH-3.2', section: '§10', passage: 'Key accounts have a delivery target.' }] });
  assert.equal(guarded.citations.length, 0, 'Unrelated version citation must not be displayed');
  const base = process.env.DHL_SMOKE_API_BASE || 'http://localhost:8000/api/v1';
  const [events, h14, h22] = await Promise.all([
    fetch(`${base}/events`).then((response) => response.json()),
    fetch(`${base}/network?h=14`).then((response) => response.json()),
    fetch(`${base}/network?h=22`).then((response) => response.json()),
  ]);
  const at14 = createLiveNetworkProvider(h14, events.items);
  const at22 = createLiveNetworkProvider(h22, events.items);
  assert.equal(at14.hubEventsAt('JKT', 14).length, 0, 'N027 must retract N007');
  assert.deepEqual([at14.hubEventsAt('BKK', 14)[0].from, at14.hubEventsAt('BKK', 14)[0].to], [7, 25]);
  assert.deepEqual([at14.hubEventsAt('DAC', 14)[0].from, at14.hubEventsAt('DAC', 14)[0].to], [6, 15]);
  assert.ok(at14.activeEventsAt(14.4).some((event) => event.type === 'hub' && event.hub === 'BKK'), 'Hub status must persist between snapshots');
  assert.ok(at14.activeEventsAt(14.4).some((event) => event.type === 'cancel'), 'Cancelled lanes must persist between snapshots');
  assert.equal(at14.hubEventsAt('JKT', 14.4).length, 0, 'Retraction must persist during playback');
  assert.ok(at22.laneEventsAt({ origin: 'CEB', dest: 'TPE', mode: 'air' }, 22).some((event) => event.source === 'N012'));
  const root = createRoot(document.getElementById('root'));
  React.act(() => root.render(React.createElement(LiveApp)));
  await React.act(async () => { await wait(3000); });
  assert.match(document.body.textContent, /connected service/i);
  const downloads = [];
  const makeObjectUrl = URL.createObjectURL;
  URL.createObjectURL = (blob) => { downloads.push({ blob }); return 'blob:control-tower-test'; };
  URL.revokeObjectURL = () => {};
  const anchorClick = dom.window.HTMLAnchorElement.prototype.click;
  dom.window.HTMLAnchorElement.prototype.click = function () {
    if (this.download) downloads.at(-1).filename = this.download;
    else anchorClick.call(this);
  };
  const exportButton = document.querySelector('.export-button');
  React.act(() => exportButton.click());
  await React.act(async () => { await wait(1500); });
  assert.equal(downloads[0]?.filename, 'control-tower-export.zip', 'Export must trigger a ZIP download');
  assert.ok(downloads[0].blob.size > 0, 'Downloaded ZIP must contain data');
  URL.createObjectURL = makeObjectUrl;
  const release = await fetch(`${base}/releases`).then((response) => response.json());
  if (release.applied) {
    assert.match(document.querySelector('.release-status')?.textContent || '', /PUM-4.*hour 5/s,
      'Connected release source and effective hour must be visible');
    assert.match(document.querySelector('.release-status')?.textContent || '', /cancelled.*rejected/s,
      'Shipment update outcomes must be visible');
    assert.ok(document.querySelector('input[aria-label="Import release ZIP"]'), 'Release upload must be available');
  }
  const labels = ['Live inbox', 'How it was processed', 'Network & impact', 'Actions', 'Ask the Tower'];
  for (const label of labels) {
    const button = [...document.querySelectorAll('nav button')].find((item) => item.textContent === label);
    assert.ok(button, `Missing tab ${label}`);
    React.act(() => button.click());
    await React.act(async () => { await wait(300); });
    assert.ok(document.querySelector('main.page-content h1'), `Missing heading on ${label}`);
    if (label !== 'Ask the Tower') assert.ok(document.querySelector('button[aria-label="Open Ask the Tower"] img'), `Missing chat icon on ${label}`);
    else assert.ok(document.querySelector('h1.icon-heading img'), 'Missing Ask the Tower icon');
    if (label === 'Network & impact') {
      const bkk = document.querySelector('[aria-label="Select Bangkok hub"]');
      assert.ok(bkk);
      React.act(() => bkk.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })));
      assert.match(document.querySelector('.geo-detail-card').textContent, /h7.*h25/, 'BKK window must use absolute hours');
      const play = document.querySelector('button[aria-label="Play network timeline"]');
      React.act(() => play.click());
      for (let sample = 0; sample < 5; sample += 1) {
        await React.act(async () => { await wait(500); });
        assert.ok(Number(document.querySelectorAll('.geo-summary strong')[2].textContent) > 0, `Reduced hubs vanished during Play sample ${sample}`);
        assert.ok(Number(document.querySelectorAll('.geo-summary strong')[3].textContent) > 0, `Cancelled lanes vanished during Play sample ${sample}`);
      }
      assert.match(document.querySelector('.geo-impact-card').textContent, /Total plan cost at hour 1[5-7]/, 'Planner snapshot should refresh while playing');
      React.act(() => document.querySelector('button[aria-label="Pause network timeline"]').click());
      const hub = document.querySelector('[aria-label="Select Jakarta Halim hub"]');
      assert.ok(hub);
      React.act(() => hub.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })));
      assert.match(document.querySelector('.geo-detail-card').textContent, /Jakarta Halim/);
      const allRoutes = [...document.querySelectorAll('button')].find((item) => item.textContent === 'All routes');
      React.act(() => allRoutes.click());
      assert.ok(document.querySelectorAll('.geo-lane').length > 0);
      const hour22 = [...document.querySelectorAll('button')].find((item) => item.getAttribute('aria-label') === 'Jump to hour 22');
      React.act(() => hour22.click());
      await React.act(async () => { await wait(500); });
      assert.match(document.querySelector('.geo-time-value').textContent, /Hour 22/);
    }
    console.log(`${label}: rendered`);
  }
  React.act(() => root.unmount());
} finally { await vite.close(); dom.window.close(); }
