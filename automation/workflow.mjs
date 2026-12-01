// Backend contract v0.1. Both the browser and the offline checks use this module.
export async function readQueue(api, state) {
  const drafts = new Map()
  for (let offset = 0; ; offset += 100) {
    const page = await api('/routing/queue?state=' + state + '&limit=100&offset=' + offset)
    const previousSize = drafts.size
    for (const item of page.items) drafts.set(item.routing_id, item)
    if (page.items.length < 100 || drafts.size === previousSize || offset + page.items.length >= page.total) break
  }
  return [...drafts.values()].filter(item => item.state === state)
}

export async function refreshOutbox(api) {
  const errors = []
  // Fetch the pending snapshot before acknowledging anything, since ACKs change paging.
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
  if (!response.job_id) throw Error('Release response has no job ID.')
  return response.job_id
}

export async function watchJob(api, id, onUpdate, wait = ms => new Promise(r => setTimeout(r, ms))) {
  while (true) {
    let job
    try {
      job = await api('/jobs/' + encodeURIComponent(id))
    } catch (error) {
      if (error.status && error.status < 500 && error.status !== 429) throw error
      onUpdate({ state: 'reconnecting', detail: error.message })
      await wait(1500)
      continue
    }
    onUpdate(job)
    if (job.state === 'done' || job.state === 'failed') return job
    await wait(500)
  }
}
