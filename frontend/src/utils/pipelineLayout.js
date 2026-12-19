import { graphlib, layout } from '@dagrejs/dagre'

const phases = {
  platform: '产物', trigger: '触发', build: '编译构建', artifact: '产物', entry: '产物明细', hook: '回调',
  deploy: '部署', host: '目标主机', publish: '发布', downstream: '下游',
}

// Keep a single layout for the graph and its stage headings. A fan-in node is
// positioned once, even when nine sibling jobs share the same successor.
export function pipelineLayout({nodes, edges, imported}, mobile) {
  const width = mobile ? 238 : 200
  const g = new graphlib.Graph()
  g.setGraph({ rankdir: 'LR', ranksep: 46, nodesep: 14 })
  for (const {id, data} of nodes) {
    g.setNode(id, {width, height: data.parallel ? 54 : data.compact ? 82 : mobile ? 84 : 108})
  }
  for (const e of [...edges].reverse()) g.setEdge(e.source, e.target, {})
  layout(g)

  const columns = new Map()
  for (const node of nodes) {
    const x = g.node(node.id).x - width / 2
    if (!columns.has(x)) columns.set(x, [])
    columns.get(x).push(node)
  }
  const headers = [], steps = []
  const split = id => g.outEdges(id).length > 1
  const join = id => g.inEdges(id).length > 1
  let top = 0
  for (const [x, column] of [...columns].sort(([a],[b]) => a - b)) {
    const names = new Set(column.map(({data}) => imported || data.kind === 'platform' || (data.kind === 'artifact' && data.section === '版本归档') ? data.section : phases[data.kind]))
    const title = [...names].join(' / ')
    if (!mobile) headers.push({ id: 'lane-' + x, type: 'lane', position: {x, y:0},
      data: { title, count: column.length, index: headers.length + 1, width, height:g.graph().height + 56 } })
    for (const {id, data} of column.sort((a,b) => g.node(a.id).y - g.node(b.id).y)) {
      const {height, y} = g.node(id)
      const parent = g.predecessors(id)[0], child = g.successors(id)[0]
      const input = parent && (!mobile ? 'left' : join(id) ? 'right' : split(parent) ? 'left' : 'top')
      const output = child && (!mobile ? 'right' : split(id) ? 'left' : join(child) ? 'right' : 'bottom')
      const position = mobile ? {x:0, y:top} : {x, y:y - height / 2 + 44}
      steps.push({ id, type:'stage', position, data: {...data, input, output, width, height} })
      top += height + 22
    }
  }
  return { nodes: [...headers,...steps], height: mobile ? top - 22 : g.graph().height + 56,
    width: mobile ? width : g.graph().width }
}
