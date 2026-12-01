// A contract-shaped, in-memory backend for a single browser session. No messages leave it.
export function demoApi() {
  const item = { routing_id: 'RT-DEMO-1', action_id: 'ACT-DEMO-1', action_type: 'approval_request',
    accepted_by: 'Demo operator', state: 'pending', target: { name: 'Aisha Rahman', role: 'Duty manager', ext: '4401' },
    subject: 'Review a thinly loaded departure', draft_message: 'Please review the proposed departure and record your decision in the Control Tower.',
    citations: [{ doc_id: 'NOH-3.2', section: '§8' }] }
  const seen = new Set()
  const jobs = new Map()
  let rev = 1
  function fail(message, status) { throw Object.assign(Error(message), {status}) }
  return async (path, options = {}) => {
    if (path.startsWith('/routing/queue?')) {
      const match = path.match(/[?&]state=([^&]+)/)
      const items = match?.[1] === item.state ? [{ ...item }] : []
      return { rev, items }
    }
    if (path === '/routing/RT-DEMO-1/ack' && options.method === 'POST') {
      if (item.state === 'handed_over') fail('Draft already handed over.', 409)
      if (options.json?.state !== 'handed_over' || options.json?.channel !== 'local_outbox') fail('Unexpected handover.', 422)
      item.state = 'handed_over'
      rev += 1
      return { ...item }
    }
    if (path === '/releases' && options.method === 'POST') {
      const file = options.body.get('file')
      const bytes = await file.arrayBuffer()
      const header = bytes.byteLength >= 4 && new DataView(bytes).getUint32(0, true)
      if (![0x04034b50, 0x06054b50].includes(header)) fail('Missing ZIP signature.', 422)
      const key = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))).join('-')
      if (seen.has(key)) fail('This ZIP has already been submitted.', 409)
      seen.add(key)
      const id = 'JOB-DEMO-' + (jobs.size + 1)
      jobs.set(id, 0)
      return { job_id: id }
    }
    const id = path.startsWith('/jobs/') && path.slice(6)
    if (jobs.has(id)) {
      const polls = jobs.get(id) + 1
      jobs.set(id, polls)
      return { state: polls >= 3 ? 'done' : 'running', progress: Math.min(1, polls / 3),
        result: polls >= 3 ? { demo: 'Upload received. Shipment and policy processing are simulated.' } : null }
    }
    fail('Unknown demo endpoint.', 404)
  }
}
