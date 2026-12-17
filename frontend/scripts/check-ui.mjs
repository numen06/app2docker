import { readFileSync, readdirSync } from 'node:fs'
import { resolve, relative } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
import { filePayload, isFileCI } from '../src/utils/fileCI.js'

import { matchTargetHost, targetAlias, targetHost } from '../src/utils/deployTarget.js'

const inventory = [
  { name: 'shared', host_type: 'portainer', host_id: 'one' },
  { name: 'shared', host_type: 'agent', host_id: 'two' },
  { name: 'worker', host_id: 'three' },
]
const target = { name: 'shared', host_type: 'agent', host_name: '本地主机' }
assert.equal(targetHost(target), '本地主机')
assert.equal(targetAlias(target), 'shared')
assert.equal(matchTargetHost(target, inventory), null)
assert.equal(matchTargetHost({ ...target, host_name: 'shared' }, inventory), inventory[1])
assert.equal(matchTargetHost({ ...target, host_id: 'one' }, inventory), null)
assert.equal(matchTargetHost({ name: 'shared' }, inventory), null)
assert.equal(matchTargetHost({ name: 'worker-deploy' }, inventory), inventory[2])
assert.equal(matchTargetHost({ mode: 'ssh', host: 'worker' }, inventory), inventory[2])
assert.equal(targetAlias({ host_name: 'worker', name: 'worker-deploy' }), '')
assert.equal(targetHost({ mode: 'agent', agent: { name: 'old' } }), 'old')

const root = fileURLToPath(new URL('../src/', import.meta.url))
const controls = readFileSync(resolve(root, 'components/ui/controls.js'), 'utf8')
const native = new Set('button input select textarea label table thead tbody th td tr dialog'.split(' '))
let pages = 0

for (const entry of readdirSync(root, { recursive: true })) {
  if (!entry.endsWith('.vue')) continue
  const path = resolve(root, entry)
  const file = relative(root, path).replaceAll('\\', '/')
  const source = readFileSync(path, 'utf8')
  const { descriptor, errors } = parse(source, { filename: file })
  assert.equal(errors.length, 0, file + ' ' + errors.join(', '))
  if (file.startsWith('components/ui/')) continue
  pages++
  function visit(node) {
    if (node.type === 1) {
      const location = file + ':' + node.loc.start.line
      assert(!native.has(node.tag), location + ' 请使用 components/ui 下的共用控件')
      if (/^Ui[A-Z]/.test(node.tag)) assert(controls.includes('import ' + node.tag + ' '), location + ' 未注册 ' + node.tag)
      for (const prop of node.props) {
        if (prop.name === 'class') {
          assert.doesNotMatch(prop.value?.content || '', /\bfixed inset-0\b|\babsolute (?:right-0 )?z-50\b|\bborder-b-2\b/, location + ' 请使用 Dialog、DropdownMenu 或 Tabs')
        }
      }
    }
    for (const child of node.children || []) visit(child)
  }
  if (descriptor.template) visit(descriptor.template.ast)
}

for (const project_type of ['feige-android', 'feige-gateway', 'github_actions']) {
  const payload = filePayload({ project_type, branch: 'feature', push: true, post_build_webhooks: ['test'], workflow_path: ' ci.yml ' })
  assert.equal(payload.push, false)
  assert.deepEqual(payload.post_build_webhooks, [])
  assert.equal(payload.branch, project_type === 'github_actions' ? 'feature' : 'dev')
  assert.equal(payload.workflow_path, project_type === 'github_actions' ? 'ci.yml' : null)
  assert.equal(payload.cron_expression, null)
}
assert(!isFileCI({project_type:'jar'}))
assert.deepEqual(filePayload({project_type:'jar'}), {})
console.log('UI checks passed · ' + pages + ' Vue files · 4 build modes')
