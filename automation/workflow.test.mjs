import test from 'node:test'
import assert from 'node:assert/strict'
import { demoApi } from './demo.mjs'
import { refreshOutbox, requestBackend, uploadRelease, watchJob } from './workflow.mjs'

test('an accepted draft reaches the named outbox only once, including concurrent views', async () => {
  const api = demoApi()
  const results = await Promise.all([refreshOutbox(api), refreshOutbox(api)])
  for (const { items, errors } of [...results, await refreshOutbox(api)]) {
    assert.equal(items.length, 1)
    assert.equal(items[0].target.name, 'Aisha Rahman')
    assert.equal(items[0].state, 'handed_over')
    assert.equal(errors.length, 0)
  }
})

test('unaccepted drafts are skipped; an unavailable acknowledgement is retried on a later refresh', async () => {
  const demo = demoApi()
  let attempts = 0
  const api = async (path, opts) => {
    if (path.includes('/ack') && ++attempts === 1) throw Error('Offline')
    const result = await demo(path, opts)
    if (path.includes('state=pending')) result.items.push({ state: 'pending', routing_id: 'RT-incomplete' })
    return result
  }
  const first = await refreshOutbox(api)
  assert.equal(first.items.length, 0)
  assert.equal(first.errors.length, 2)
  assert.equal((await refreshOutbox(api)).items.length, 1)
  assert.equal(attempts, 2)
})

test('fetches one queue snapshot per state, including when there are more than 100 records', async () => {
  const records = Array.from({ length: 103 }, (_, n) => ({ routing_id: 'RT-' + n, state: 'pending',
    target: { name: 'Duty manager' }, accepted_by: 'Operator', draft_message: 'Review' }))
  const reads = []
  const api = async (path, opts) => {
    if (opts?.method === 'POST') {
      const index = Number(path.match(/RT-(\d+)/)[1])
      records[index].state = 'handed_over'
      return records[index]
    }
    reads.push(path)
    const state = path.split('=')[1]
    return { rev: reads.length, items: records.filter(r => r.state === state) }
  }
  assert.equal((await refreshOutbox(api)).items.length, 103)
  assert.deepEqual(reads, ['/routing/queue?state=pending', '/routing/queue?state=handed_over'])
})

test('uploads a ZIP in field file, tracks completion and surfaces duplicate and invalid files', async () => {
  const api = demoApi()
  const zip = new File([new Uint8Array([80,75,5,6,...new Array(18).fill(0)])], 'example.zip')
  const id = await uploadRelease(api, zip)
  const states = []
  const job = await watchJob(api, id, update => states.push(update.state))
  assert.equal(job.state, 'done')
  assert.equal(states.join(','), 'running,running,done')
  await assert.rejects(() => uploadRelease(api, zip), /already been submitted/)
  await assert.rejects(() => uploadRelease(api, new File(['text'], 'wrong.zip')), /ZIP signature/)
  await assert.rejects(() => uploadRelease(api, new File(['text'], 'wrong.txt')), /Choose a ZIP/)
})

test('retries a temporary status failure on the same job and reports a terminal failure', async () => {
  let count = 0
  const states = []
  const api = async path => {
    assert.equal(path, '/jobs/JOB-5')
    if (++count === 1) throw Object.assign(Error('Offline'), { status: 503 })
    return { state: 'failed', error: { message: 'Invalid shipment update' } }
  }
  const job = await watchJob(api, 'JOB-5', update => states.push(update.state))
  assert.equal(states.join(','), 'reconnecting,failed')
  assert.equal(job.error.message, 'Invalid shipment update')
})

test('preserves HTTP status for empty, plain-text and JSON error responses', async t => {
  const cases = [
    [403, null, 'HTTP 403'],
    [404, null, 'HTTP 404'],
    [500, 'Internal Server Error', 'HTTP 500 · Internal Server Error'],
    [409, '{"error":{"message":"Already handed over"}}', 'HTTP 409 · Already handed over']
  ]
  const responses = cases.map(([status, body]) => new Response(body, { status }))
  responses.push(new Response('not JSON', { status: 200 }))
  const fetch = t.mock.method(globalThis, 'fetch', async () => responses.shift())
  for (const [status, , message] of cases) {
    await assert.rejects(() => requestBackend('/jobs/JOB-1'), { status, message })
  }
  await assert.rejects(() => requestBackend('/jobs/JOB-1'), {
    status: 200, message: 'HTTP 200 · Invalid JSON from the backend.'
  })
  assert.equal(fetch.mock.calls[0].arguments[0], '/api/jobs/JOB-1')
})

test('stops on a 404 and bounds retries and stalled requests', async () => {
  const states = []
  const update = job => states.push(job.state)
  await assert.rejects(watchJob(async () => {
    throw Object.assign(Error('HTTP 404'), { status: 404 })
  }, 'JOB-404', update), { status: 404 })
  assert.deepEqual(states, [])
  await assert.rejects(watchJob(async () => {
    throw Object.assign(Error('HTTP 500'), { status: 500 })
  }, 'JOB-500', update, 20), /JOB-500.*timed out/)
  assert.deepEqual(states, ['reconnecting'])
  let signal
  await assert.rejects(watchJob((path, options) => {
    signal = options.signal
    return new Promise(() => {})
  }, 'JOB-stalled', update, 20), /JOB-stalled.*timed out/)
  assert.equal(signal.aborted, true)
  assert.deepEqual(states, ['reconnecting'])
})

test('customs hold draft is handed over unchanged and the only write is the routing acknowledgement', async () => {
  const draft = {
    routing_id: 'RT-CUSTOMS-1',
    action_id: 'ACT-CUSTOMS-1',
    action_type: 'customer_message',
    accepted_by: 'Duty desk operator',
    state: 'pending',
    target: { name: 'Shipment contact', role: 'Customer' },
    subject: 'Customs hold update for S0425',
    draft_message: 'Shipment S0425 remains on customs hold. The customs liaison will review the clearance request.',
    citations: [{ doc_id: 'NOH-3.2', section: '§6' }]
  }
  const original = structuredClone(draft)
  const calls = []
  let handedOver = false
  const api = async (path, options = {}) => {
    const { method = 'GET', json } = options
    calls.push({ method, path, ...(json ? { json: structuredClone(json) } : {}) })

    if (method === 'GET' && path === '/routing/queue?state=pending') {
      return { rev: 1, items: [draft] }
    }
    if (method === 'POST' && path === '/routing/RT-CUSTOMS-1/ack') {
      handedOver = true
      return { state: 'handed_over' }
    }
    assert.equal(method, 'GET')
    assert.equal(path, '/routing/queue?state=handed_over')
    return { rev: handedOver ? 2 : 1, items: handedOver ? [{ ...draft, state: 'handed_over' }] : [] }
  }

  const outbox = await refreshOutbox(api)

  assert.deepEqual(outbox, { items: [{ ...original, state: 'handed_over' }], errors: [] })
  assert.deepEqual(draft, original)
  assert.deepEqual(calls, [
    { method: 'GET', path: '/routing/queue?state=pending' },
    {
      method: 'POST',
      path: '/routing/RT-CUSTOMS-1/ack',
      json: {
        state: 'handed_over',
        channel: 'local_outbox',
        note: 'Draft available in the local outbox for Shipment contact.'
      }
    },
    { method: 'GET', path: '/routing/queue?state=handed_over' }
  ])
})
