// Backend interface contract: ../docs/INTERFACE_CONTRACT.md
export async function requestBackend(path, { method = 'GET', json, body, signal } = {}) {
  const response = await fetch('/api' + path, {
    method, signal, headers: json === undefined ? {} : { 'content-type': 'application/json' },
    body: json === undefined ? body : JSON.stringify(json)
  })
  const raw = (await response.text()).trim()
  const fail = message => Object.assign(Error('HTTP ' + response.status + (message ? ' · ' + message : '')), {
    status: response.status
  })
  if (!raw) {
    if (!response.ok) throw fail()
    return null
  }
  let data
  try {
    data = JSON.parse(raw)
  } catch {
    throw fail(response.ok ? 'Invalid JSON from the backend.' : raw)
  }
  if (!response.ok) throw fail(data?.error?.message || data?.detail || raw)
  return data
}

export async function readQueue(api, state) {
  const { items } = await api('/routing/queue?state=' + encodeURIComponent(state))
  return items.filter(item => item.state === state)
}

export async function refreshOutbox(api) {
  const errors = []
  for (const item of await readQueue(api, 'pending')) {
    if (!item.accepted_by || !item.target?.name || !item.routing_id || !item.draft_message) {
      errors.push('Incomplete routing item: ' + (item.routing_id || 'unknown'))
      continue
    }
    try {
      await api('/routing/' + encodeURIComponent(item.routing_id) + '/ack', {
        method: 'POST', json: { state: 'handed_over', channel: 'local_outbox',
          note: 'Draft available in the local outbox for ' + item.target.name + '.' }
      })
    } catch (error) {
      // Another open view may already have acknowledged the same draft.
      if (error.status !== 409) errors.push(item.routing_id + ': ' + error.message)
    }
  }
  // This view uses the backend's handover record as its storage.
  return { items: await readQueue(api, 'handed_over'), errors }
}

export async function uploadRelease(api, file) {
  if (!file || !file.name.toLowerCase().endsWith('.zip')) throw Error('Choose a ZIP file.')
  const body = new FormData()
  body.append('file', file)
  const response = await api('/releases', { method: 'POST', body })
  if (!response?.job_id) throw Error('Release response has no job ID.')
  return response.job_id
}

export async function watchJob(api, id, onUpdate, timeoutMs = 10 * 60 * 1000) {
  const controller = new AbortController()
  const { signal } = controller
  let timer
  let pollTimer
  const wait = ms => new Promise(resolve => { pollTimer = setTimeout(resolve, ms) })
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const error = Error(id + ' · Job polling timed out. Check the job in Control Tower before uploading again.')
      reject(error)
      controller.abort(error)
    }, timeoutMs)
  })
  async function poll() {
    while (true) {
      signal.throwIfAborted()
      let job
      try {
        job = await api('/jobs/' + encodeURIComponent(id), { signal })
      } catch (error) {
        signal.throwIfAborted()
        if (error.status && error.status < 500 && error.status !== 429) throw error
        onUpdate({ state: 'reconnecting', detail: error.message })
        await wait(1500)
        continue
      }
      signal.throwIfAborted()
      onUpdate(job)
      if (job.state === 'done' || job.state === 'failed') return job
      await wait(500)
    }
  }
  try {
    return await Promise.race([poll(), deadline])
  } finally {
    clearTimeout(timer)
    clearTimeout(pollTimer)
  }
}
