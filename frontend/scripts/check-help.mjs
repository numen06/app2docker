import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import MarkdownIt from 'markdown-it'
import { buildIndex, search } from '../src/help/search.js'
import { helpPath } from '../src/help/catalog.js'

const folder = new URL('../src/help/articles/', import.meta.url)
const md = new MarkdownIt({ html: false })
const index = buildIndex(id => readFileSync(new URL(id + '.md', folder), 'utf8'))
assert.deepEqual(index.map(d => d.id + '.md').sort(), readdirSync(folder).filter(n => n.endsWith('.md')).sort())
for (const doc of index) {
  assert.ok(doc.summary && doc.sections.length > 1, doc.id)
  for (const section of doc.sections) {
    const source = section.body
    assert.ok(section.title && source, doc.id)
    assert.equal((source.match(/^\x60{3}/gm) || []).length % 2, 0, doc.id)
    assert.doesNotMatch(source, /(?:192\.168\.|10\.\d+\.\d+\.|BEGIN [\w ]*PRIVATE KEY|ghp_[\w]{24}|\/Users\/|\/api\/webhook\/|[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12})/i, doc.id)
    assert.doesNotMatch(md.render(source), /<script|<iframe|<img /i, doc.id)
  }
}
for (const [text, expected] of Object.entries({
  'DeepSeek':'api-docs', '深度求索':'api-docs', '豆包':'api-docs', 'Doubao':'api-docs',
  '通义千问':'api-docs', 'Qwen Code':'api-docs', 'Kimi':'api-docs', 'Qoder':'api-docs', 'TRAE':'api-docs', 'CodeBuddy':'api-docs',
  'AI Agent':'api-docs', 'AI CLI':'api-docs', 'AI 编码助手':'api-docs', 'Rust Agent':'host', '内网代理':'host',
  '怎么部署': 'deploy', '部署 App2Docker': 'install', '接入主机':'host',
  '如何部署应用': 'deploy', 'GitHub CI CD':'git-ci', 'Gitee':'git-ci',
  'GitHub Actions':'workflow', '密钥':'credentials', '403':'troubleshooting',
})) assert.equal(search(index, text)[0]?.doc.id, expected, text)

for (const [i, text] of ['Vue', 'Java', 'Python', 'Go', 'Rust', 'Android', 'ESP32', 'BIN', 'ZIP'].entries()) {
  const guide = index.find(g => g.id === 'packaging')
  assert.ok(guide.sections[i].title.includes(text), text)
  const result = search(index, text)[0]
  if (result.doc.id === 'packaging') assert.equal(result.section?.anchor, 'step-' + (i + 1), text)
}
assert.equal(search(index, 'ESP-IDF')[0]?.section.anchor, 'step-7')
assert.equal(search(index, 'xxxxnomatchxxx').length, 0)
assert.equal(helpPath('pipeline', 'admin', {tab:'credentials'}), '/support/credentials')
assert.equal(helpPath('pipeline', 'pipeline-history', {}), '/support/artifacts')
const layout = readFileSync(new URL('../src/layouts/WorkspaceLayout.vue',import.meta.url),'utf8')
for (const match of layout.matchAll(/id:\s*"([\w-]+)",\s*perm:/g)) {
  assert.ok(index.find(g => g.id === match[1]), 'missing menu article ' + match[1])
}
console.log('Public support checks passed · ' + index.length + ' guides')
