import { demoApi } from './demo.mjs'
import { refreshOutbox, uploadRelease, watchJob } from './workflow.mjs'

const el = id => document.getElementById(id)
const demo = (await (await fetch('/mode')).json()).demo
el('mode').textContent = demo ? 'Demo · simulated backend' : 'Live backend'
const api = demo ? demoApi() : async (path, { method = 'GET', json, body } = {}) => {
  const res = await fetch('/api' + path, { method, headers: json ? { 'content-type': 'application/json' } : {},
    body: json ? JSON.stringify(json) : body })
  const data = await res.json()
  if (!res.ok) throw Object.assign(Error(data.error?.message || ('HTTP ' + res.status)), { status: res.status })
  return data
}
let items = []
let lastSnapshot = ''
function node(tag, text) {
  const element = document.createElement(tag)
  element.textContent = text
  return element
}
function render() {
  const area = el('drafts')
  area.replaceChildren()
  for (const item of items.filter(x => !el('recipient').value || x.target?.name === el('recipient').value)) {
    const card = node('article', '')
    const refs = (item.citations || []).map(c => c.email_id || [c.doc_id, c.section].filter(Boolean).join(' '))
    card.append(node('small', [item.target.name, item.target.role, item.target.ext && 'ext. ' + item.target.ext].filter(Boolean).join(' · ')),
      node('h3', item.subject), node('p', item.draft_message),
      node('small', [item.routing_id, 'Handed over', ...refs].join(' · ')))
    area.append(card)
  }
  if (!area.children.length) area.append(node('p', 'No drafts in this outbox yet.'))
}
async function refresh() {
  try {
    const outbox = await refreshOutbox(api)
    el('warn').textContent = outbox.errors.join('\n')
    const snapshot = JSON.stringify(outbox.items)
    if (snapshot !== lastSnapshot) {
      lastSnapshot = snapshot
      items = outbox.items
      const chosen = el('recipient').value
      const names = [...new Set(items.map(i => i.target.name))].sort()
      el('recipient').replaceChildren(new Option('All recipients', ''), ...names.map(n => new Option(n, n)))
      if (names.includes(chosen)) el('recipient').value = chosen
      render()
    }
  } catch (error) { el('warn').textContent = 'Outbox update failed. Retrying. ' + error.message }
  finally { setTimeout(refresh, 2000) }
}
el('recipient').addEventListener('change', render)
const storageKey = 'tower-hour8-job'
async function track(id) {
  el('bar').hidden = false
  const job = await watchJob(api, id, update => {
    el('status').textContent = [id, update.state, update.detail].filter(Boolean).join(' · ')
    if (Number.isFinite(update.progress)) el('bar').value = update.progress
    el('steps').textContent = (update.steps || []).map(s => [s.name, s.state, s.detail].filter(Boolean).join(' · ')).join('\n')
  })
  if (job.error) el('status').textContent += ' · ' + (job.error.message || String(job.error))
  if (job.result) {
    el('result').textContent = JSON.stringify(job.result, null, 2)
    el('details').hidden = false
  }
}
async function runJob(start) {
  el('submit').disabled = true
  try {
    const id = await start()
    if (!demo) sessionStorage.setItem(storageKey, id)
    await track(id)
  } catch (error) { el('status').textContent = error.message }
  finally {
    if (!demo) sessionStorage.removeItem(storageKey)
    el('submit').disabled = false
  }
}
el('upload').addEventListener('submit', event => {
  event.preventDefault()
  if (el('submit').disabled) return
  el('details').hidden = true
  el('bar').hidden = true
  el('steps').textContent = ''
  el('status').textContent = 'Uploading release…'
  void runJob(() => uploadRelease(api, el('zip').files[0]))
})
const existing = !demo && sessionStorage.getItem(storageKey)
if (existing) void runJob(() => existing)
else el('submit').disabled = false
void refresh()
