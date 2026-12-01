import http from 'node:http'
import { readFile } from 'node:fs/promises'
import { Readable } from 'node:stream'
import { pipeline } from 'node:stream/promises'

const port = Number(process.env.AUTOMATION_PORT || 8010)
const demo = process.argv.includes('--demo')
const files = new Set(['index.html', 'screen.mjs', 'workflow.mjs', 'demo.mjs'])
const backend = 'http://127.0.0.1:8000/api/v1'
const allowed = {
  GET: /^\/(routing\/queue|jobs\/[\w-]+)$/,
  POST: /^\/(routing\/[\w-]+\/ack|releases)$/
}

const server = http.createServer(async (req, res) => {
  try {
    if (!['localhost:' + port, '127.0.0.1:' + port].includes(req.headers.host)) {
      res.writeHead(403).end()
      return
    }
    const origin = 'http://' + req.headers.host
    const url = new URL(req.url, origin)
    if (url.origin !== origin || (req.method === 'POST' && req.headers.origin && req.headers.origin !== origin)) {
      res.writeHead(403).end()
      return
    }
    const filename = url.pathname.slice(1) || 'index.html'
    if (req.method === 'GET' && files.has(filename)) {
      const bytes = await readFile(new URL(filename, import.meta.url))
      res.writeHead(200, { 'content-type': filename.endsWith('.html') ? 'text/html; charset=utf-8' : 'text/javascript; charset=utf-8',
        'cache-control': 'no-store', 'x-content-type-options': 'nosniff' }).end(bytes)
      return
    }
    if (req.method === 'GET' && url.pathname === '/mode') {
      res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' }).end(JSON.stringify({ demo }))
      return
    }
    const path = url.pathname.slice('/api'.length)
    if (demo || !url.pathname.startsWith('/api/') || !allowed[req.method]?.test(path)) {
      res.writeHead(404).end()
      return
    }
    const options = { method: req.method, redirect: 'error', signal: AbortSignal.timeout(path === '/releases' ? 120000 : 15000) }
    if (req.method === 'POST') {
      options.headers = { 'content-type': req.headers['content-type'] || 'application/octet-stream' }
      options.body = req
      options.duplex = 'half'
    }
    const reply = await fetch(backend + path + url.search, options)
    res.writeHead(reply.status, { 'content-type': reply.headers.get('content-type') || 'application/json', 'cache-control': 'no-store' })
    if (reply.body) await pipeline(Readable.fromWeb(reply.body), res)
    else res.end()
  } catch (error) {
    if (res.headersSent) { res.destroy(); return }
    res.writeHead(502, { 'content-type': 'application/json' }).end(JSON.stringify({ error: { message: 'Automation request failed: ' + error.message } }))
  }
})
server.listen(port, '127.0.0.1', () => {
  console.log('Open http://127.0.0.1:' + port + (demo ? ' (demo)' : ' (live backend)'))
})
