import { guides } from './catalog.js'

const clean = s => s.replace(/[#>*\x60_]/g, '').replace(/\s+/g, ' ').trim()
const normalize = s => s.normalize('NFKC').toLowerCase().replace(/ci\s*\/?\s*cd/g,'cicd')
  .replace(/[\s，。？?！!、:：]/g, '')

export function buildIndex(read) {
  return guides.map(guide => {
    const source = read(guide.id).trim()
    const [intro, ...parts] = source.split(/^## /m)
    const sections = parts.map((part, i) => {
      const [title, ...rest] = part.split('\n')
      const body = rest.join('\n').trim()
      return { title, anchor: 'step-' + (i + 1), body, text: clean(body) }
    })
    return { ...guide, summary: clean(intro), sections }
  })
}

// Local, bounded queries. Prefer section headings, then exact matches, then Chinese bigrams.
export function search(index, input) {
  const raw = input.slice(0,120).normalize('NFKC').toLowerCase()
    .replace(/请问|应该|怎么样|怎么用|怎么|如何|怎样|在哪里|在哪|什么是|可以|使用方法|的|了/g,' ')
    .replace(/ci\s*\/?\s*cd/g,'cicd')
  const key = normalize(raw)
  const words = raw.match(/[a-z0-9]+|[\u3400-\u9fff]+/g) || []
  if (!words.length) return []
  const parts = words.flatMap(t => /^[\u3400-\u9fff]{3,}$/.test(t)
    ? Array.from({ length:t.length - 1 }, (_,i) => t.slice(i, i + 2)) : [t])
  const terms = [...new Set(parts)]
  const scores = str => {
    const text = normalize(str)
    if (text.includes(key)) return 1
    return terms.filter(t => text.includes(t)).length / terms.length * .8
  }
  return index.map(doc => {
    const title = scores(doc.title), alias = scores(doc.keywords)
    const matches = doc.sections.map(section => {
      const heading = scores(section.title), body = scores(section.text)
      return { section, score: 7 * heading + 3 * body, coverage: Math.max(heading, body) }
    }).sort((a,b) => b.score - a.score)
    const best = matches[0]
    const summary = scores(doc.summary)
    const score = 10 * title + 6 * alias + best.score + summary
    const section = best.coverage >= .4 && (title < 1 || best.score >= 7) ? best.section : null
    return { doc, score, section, coverage: Math.max(title,alias,summary,best.coverage) }
  }).filter(result => result.coverage >= .4).sort((a,b) => b.score - a.score)
}
