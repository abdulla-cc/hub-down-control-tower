// HTTP boundary for INTERFACE_CONTRACT.md v0.8. No UI component calls fetch.
const browserHost = typeof window === 'undefined' ? 'localhost' : window.location.hostname || 'localhost';
// Served by the backend (one-command start, any port): same origin. Under the Vite dev server: the backend on 8000.
const devServer = typeof window !== 'undefined' && window.location.port === '5173';
export const API_BASE = import.meta.env.VITE_API_BASE_URL || (typeof window === 'undefined' || devServer
  ? `http://${browserHost}:8000/api/v1`
  : '/api/v1');

export class ApiError extends Error {
  constructor(message, status, code) { super(message); this.name = 'ApiError'; this.status = status; this.code = code; }
}

async function request(path, options = {}) {
  const { body, form, ...rest } = options;
  const response = await fetch(`${API_BASE}${path}`, {
    ...rest,
    headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...rest.headers },
    ...(form !== undefined ? { body: form } : body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  let payload;
  try { payload = await response.json(); } catch { payload = null; }
  if (!response.ok) throw new ApiError(payload?.error?.message || `API request failed (${response.status})`, response.status, payload?.error?.code);
  return payload;
}

const encode = (value) => encodeURIComponent(String(value));

export const apiAdapter = {
  health: () => request('/health'),
  releaseStatus: () => request('/releases'),
  release: (file) => { const form = new FormData(); form.append('file', file); return request('/releases', { method: 'POST', form }); },
  meta: () => request('/meta'),
  clock: () => request('/clock'),
  setClock: (update) => request('/clock', { method: 'POST', body: update }),
  emails: (hour) => request(`/emails?until_h=${encode(hour)}&limit=1000`),
  email: (id) => request(`/emails/${encode(id)}`),
  ingest: (raws) => request('/emails/ingest', { method: 'POST', body: { raws } }),
  job: (id) => request(`/jobs/${encode(id)}`),
  events: () => request('/events'),
  network: (hour, signal) => request(`/network?h=${encode(hour)}`, { signal }),
  impact: (hour, signal) => request(`/impact?h=${encode(hour)}`, { signal }),
  actions: () => request('/actions?limit=1000'),
  budget: () => request('/approvals/budget'),
  shipment: (id) => request(`/shipments/${encode(id)}`),
  chat: (question, history = [], context = {}) => request('/chat', { method: 'POST', body: { question, history, context } }),
  export: () => request('/export', { method: 'POST' }),
  downloadExport: async () => {
    const response = await fetch(`${API_BASE}/export/download`, { method: 'POST', headers: { Accept: 'application/zip' } });
    if (!response.ok) {
      let payload;
      try { payload = await response.json(); } catch { payload = null; }
      throw new ApiError(payload?.error?.message || `Export failed (${response.status})`, response.status, payload?.error?.code);
    }
    return { blob: await response.blob(), filename: 'control-tower-export.zip',
      planRev: response.headers.get('X-Plan-Revision') };
  },
  changes: (rev) => request(`/changes?since_rev=${encode(rev)}`),
  decide: (id, decision, by, reason) => request(`/actions/${encode(id)}/${decision === 'Accepted' ? 'accept' : 'reject'}`, {
    method: 'POST', body: decision === 'Accepted' ? { by } : { by, reason },
  }),
};
