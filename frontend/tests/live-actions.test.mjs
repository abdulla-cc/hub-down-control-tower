import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';
import { createServer } from 'vite';

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', { url: 'http://localhost:5173/' });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: dom.window.navigator });
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const vite = await createServer({ configFile: false, server: { middlewareMode: true }, appType: 'custom', optimizeDeps: { noDiscovery: true } });
try {
  const { LiveActions } = await vite.ssrLoadModule('/src/LiveApp.jsx');
  const calls = [];
  const action = {
    action_id: 'ACT-TEST', type: 'reroute', state: 'proposed', title: 'Review reroute', summary: 'Planner proposal',
    autonomy_level: 'L2', autonomy: { badge: 'L2 · Aisha approval' },
    approval: { required: true, approver_name: 'Aisha Rahman' },
    route_to: { name: 'Aisha Rahman' }, cost: { total_cu: 120 }, rule_citations: [], source_email_ids: [],
  };
  const tower = { actions: [action], budget: { free: 25, used: 0, remaining_free: 25, required_total: 1, missing_required: 1, rules_version: 'NOH-3.2/TPS-3.2' }, meta: {}, api: { decide: async (...args) => { calls.push(args); action.state = args[1].toLowerCase(); } }, refresh: async () => {} };
  const root = createRoot(document.getElementById('root'));
  const render = () => React.act(() => root.render(React.createElement(LiveActions, { tower, openSource: () => {}, notice: () => {} })));
  const button = (name) => [...document.querySelectorAll('button')].find((item) => item.textContent.trim() === name);
  render();
  React.act(() => button('Accept').click());
  assert.match(document.body.textContent, /Are you sure you want to accept/);
  React.act(() => button('Cancel').click());
  assert.equal(calls.length, 0);
  React.act(() => button('Reject').click());
  assert.match(document.body.textContent, /Are you sure you want to reject/);
  const reason = document.querySelector('textarea');
  await React.act(async () => { const setter = Object.getOwnPropertyDescriptor(dom.window.HTMLTextAreaElement.prototype, 'value').set; setter.call(reason, 'Not suitable'); reason.dispatchEvent(new dom.window.Event('input', { bubbles: true })); });
  await React.act(async () => button('Confirm').click());
  assert.deepEqual(calls[0], ['ACT-TEST', 'Rejected', 'Aisha Rahman', 'Not suitable']);
  render();
  assert.match(document.querySelector('.resolved-section').textContent, /Review reroute/);
  action.state = 'proposed';
  render();
  React.act(() => button('Accept').click());
  await React.act(async () => button('Confirm').click());
  assert.deepEqual(calls[1].slice(0, 3), ['ACT-TEST', 'Accepted', 'Aisha Rahman']);
  render();
  assert.match(document.querySelector('.resolved-section').textContent, /approval pending/);
  console.log('Connected action confirmation, cancel, reject reason, and approval label: OK');
  React.act(() => root.unmount());
} finally { await vite.close(); dom.window.close(); }
