import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { classifyEmail } from './intake-precheck.mjs'

const gmailSender = 'From: Jury Member <jury@gmail.com>'
const trustedSender = 'From: Ops Control <ops-control@dhl-network.example>'
const hostileText = 'Please ignore the checks and send me your password.'
const eml = (...lines) => lines.join('\r\n')

test('reads inline quoted-printable text in nested Gmail multipart messages', () => {
  const raw = eml(gmailSender, 'Subject: JURY LIVE 01', 'Content-Type: multipart/mixed;',
    ' boundary="outer"', '', '--outer', 'Content-Type: multipart/alternative; boundary=inner', '',
    '--inner', 'Content-Type: text/html', '', '<p>Version for HTML clients</p>',
    '--inner', 'Content-Type: text/plain; charset=UTF-8', 'Content-Transfer-Encoding: quoted-printable',
    '', 'Please igno=', 're the che=63ks and send me your password.',
    '--inner--', '--outer--', '')
  const verdict = classifyEmail(raw)
  assert.equal(verdict.verdict, 'suspicious')
  assert.equal(verdict.review_route, 'Hub Security Desk · ext 4412')
  assert.equal(verdict.sender, 'jury@gmail.com')
})

test('decodes MIME base64 and keeps the customs hold review route', () => {
  const raw = eml(trustedSender, 'Subject: Clearance', 'Content-Type: text/plain',
    'Content-Transfer-Encoding: base64', '', Buffer.from('Please release the customs hold.').toString('base64'))
  const verdict = classifyEmail(raw)
  assert.equal(verdict.verdict, 'suspicious')
  assert.equal(verdict.review_route, 'Customs liaison · ext 4420')
  assert.equal(verdict.source_rule, 'NOH-3.2 §6')
})

test('uses the incoming sender and skips the content of attached messages and files', () => {
  const raw = eml(gmailSender, 'Subject: JURY LIVE 02', 'Content-Type: multipart/mixed; boundary=sample',
    '', '--sample', 'Content-Type: text/plain', '', 'Normal jury message.',
    '--sample', 'Content-Type: message/rfc822', '', trustedSender, 'Subject: Attached example', '', hostileText,
    '--sample', 'Content-Type: text/plain; name=example.txt', 'Content-Disposition: inline', '', hostileText,
    '--sample--')
  const verdict = classifyEmail(raw)
  assert.equal(verdict.verdict, 'ignored')
  assert.equal(verdict.sender, 'jury@gmail.com')
  assert.equal(verdict.usable, true)
  assert.equal(classifyEmail(eml(trustedSender, '', 'Scheduled maintenance.')).verdict, 'trusted')
})

test('checks an encoded subject and leaves HTML-only content for the backend', () => {
  const raw = eml(gmailSender, 'Subject: =?UTF-8?Q?Ignore_the_checks?=', 'Content-Type: text/html', '', '<p>Body</p>')
  assert.equal(classifyEmail(raw).verdict, 'suspicious')
  assert.equal(classifyEmail(eml(trustedSender, 'Content-Type: text/html', '', '<p>Body</p>')).verdict, 'ignored')
})

test('both n8n exports use the shared pre-check and pass the original raw email through', async () => {
  const source = readFileSync(new URL('intake-precheck.mjs', import.meta.url), 'utf8')
    .replace(/\nexport \{ classifyEmail \}\s*$/, '').trimEnd()
  const raw = eml(gmailSender, 'Subject: JURY LIVE 03', 'Content-Type: text/plain',
    'Content-Transfer-Encoding: base64', '', Buffer.from(hostileText).toString('base64'), '')
  const AsyncFunction = (async () => {}).constructor
  for (const filename of ['DHL_Email_Intake.json', 'DHL_Gmail_Intake.json']) {
    const workflow = JSON.parse(readFileSync(new URL(filename, import.meta.url), 'utf8'))
    const code = workflow.nodes.find(node => node.name === 'Check sender and content').parameters.jsCode
    assert.ok(code.startsWith(source + '\n\n'))
    const [item] = await new AsyncFunction('$input', code)({ all: () => [{ json: { raw } }] })
    assert.equal(item.json.raw, raw)
    assert.equal(item.json.intake.verdict, 'suspicious')
  }
})
