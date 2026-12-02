import { useCallback, useEffect, useRef, useState } from 'react';
import { apiAdapter } from './services/apiAdapter.js';

const initial = { mode: 'connecting', error: '', clock: null, meta: null, release: null, emails: [], events: [], actions: [], budget: null, network: null, impact: null, impactHour: null, networkLoading: false, rev: 0 };

export default function useLiveTower(networkHour) {
  const [state, setState] = useState(initial);
  const stateRef = useRef(state);
  stateRef.current = state;
  const networkHourRef = useRef(networkHour);
  networkHourRef.current = networkHour;
  const revRef = useRef(0);
  const busyRef = useRef(false);

  const refresh = useCallback(async (clockOverride) => {
    if (busyRef.current) return;
    busyRef.current = true;
    try {
      const clock = clockOverride || await apiAdapter.clock();
      const [emails, events, actions, budget, meta, release] = await Promise.all([
        apiAdapter.emails(clock.hour), apiAdapter.events(), apiAdapter.actions(), apiAdapter.budget(), apiAdapter.meta(), apiAdapter.releaseStatus(),
      ]);
      revRef.current = Math.max(revRef.current, clock.rev);
      setState((current) => ({ ...current, mode: 'live', error: '', clock, emails: emails.items, events: events.items, actions: actions.items, budget, meta, release, rev: revRef.current }));
    } catch (error) {
      setState((current) => ({ ...current, error: error.message || 'Could not refresh live data.' }));
      throw error;
    } finally { busyRef.current = false; }
  }, []);

  useEffect(() => {
    if (new URLSearchParams(window.location.search).get('mode') === 'scenario') { setState((current) => ({ ...current, mode: 'offline' })); return undefined; }
    let alive = true;
    const connect = async () => {
      try {
        const health = await apiAdapter.health();
        if (!alive || health.status !== 'ok' || !health.data_loaded) throw new Error('Backend unavailable');
        revRef.current = health.rev;
        await refresh();
      } catch (error) {
        if (alive) setState((current) => ({ ...current, mode: 'error', error: error.message || 'Backend unavailable' }));
      }
    };
    connect();
    return () => { alive = false; };
  }, [refresh]);

  useEffect(() => {
    if (state.mode !== 'live') return undefined;
    let stopped = false;
    const poll = async () => {
      if (stopped || busyRef.current) return;
      try {
        const [clock, feed] = await Promise.all([apiAdapter.clock(), apiAdapter.changes(revRef.current)]);
        if (stopped) return;
        const changed = feed.full_reload || feed.changes.length > 0;
        revRef.current = Math.max(revRef.current, feed.rev, clock.rev);
        if (changed || Math.floor(clock.hour * 20) !== Math.floor((stateRef.current.clock?.hour || 0) * 20)) await refresh(clock);
        else setState((current) => ({ ...current, clock, rev: revRef.current, error: '' }));
      } catch (error) { if (!stopped) setState((current) => ({ ...current, error: error.message || 'Live update failed.' })); }
    };
    const timer = setInterval(poll, 1000);
    return () => { stopped = true; clearInterval(timer); };
  }, [state.mode, refresh]);

  useEffect(() => {
    if (state.mode !== 'live') return undefined;
    let stopped = false;
    let busy = false;
    let controller;
    const loadNetwork = async () => {
      if (busy || stopped) return;
      busy = true;
      controller = new AbortController();
      const hour = networkHourRef.current;
      setState((current) => ({ ...current, networkLoading: true }));
      try {
        const [network, impact] = await Promise.all([apiAdapter.network(hour, controller.signal), apiAdapter.impact(hour, controller.signal)]);
        if (!stopped) setState((current) => ({ ...current, network, impact, impactHour: hour, networkLoading: false, error: '' }));
      } catch (error) {
        if (!stopped) setState((current) => ({ ...current, networkLoading: false, error: error.message || 'Network data unavailable.' }));
      } finally { busy = false; }
    };
    loadNetwork();
    const timer = setInterval(loadNetwork, 1000);
    return () => { stopped = true; clearInterval(timer); controller?.abort(); };
  }, [state.mode]);

  const setClock = async (update) => { const clock = await apiAdapter.setClock(update); await refresh(clock); return clock; };
  return { ...state, refresh, setClock, api: apiAdapter };
}
