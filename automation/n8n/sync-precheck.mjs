import { readFileSync, writeFileSync } from 'node:fs'

const source = readFileSync(new URL('intake-precheck.mjs', import.meta.url), 'utf8')
  .replace(/\r\n?/g, '\n')
const classifier = source.replace(/\nexport \{ classifyEmail \}\s*$/, '').trimEnd()
const adapter = [
  'const items = $input.all();',
  'const result = [];',
  'for (const [index, item] of items.entries()) {',
  '  const [property] = Object.keys(item.binary ?? {});',
  '  const raw = property',
  "    ? (await this.helpers.getBinaryDataBuffer(index, property)).toString('utf8')",
  '    : item.json.raw;',
  '  result.push({',
  '    json: { raw, intake: classifyEmail(raw) },',
  '    pairedItem: { item: index },',
  '  });',
  '}',
  'return result;',
].join('\n')

const jsCode = classifier + '\n\n' + adapter
for (const filename of ['DHL_Email_Intake.json', 'DHL_Gmail_Intake.json']) {
  const file = new URL(filename, import.meta.url)
  const workflow = JSON.parse(readFileSync(file, 'utf8'))
  const check = workflow.nodes.find(node => node.name === 'Check sender and content')
  check.parameters.jsCode = jsCode
  writeFileSync(file, JSON.stringify(workflow, null, 2) + '\n')
}
