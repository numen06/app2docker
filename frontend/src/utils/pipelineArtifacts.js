// Entries share the original immutable bundle. Expanding a graph never creates new artifacts.
function fileSize(value) {
  if (!Number.isFinite(value)) return ''
  if (value < 1024) return value + ' B'
  if (value < 1024 ** 2) return (value / 1024).toFixed(1) + ' KiB'
  return (value / 1024 ** 2).toFixed(1) + ' MiB'
}

function fileType(name, project) {
  if (project === 'feige-gateway') {
    if (name === 'linux-arm') return '网关主程序'
    if (name === 'rescue/linux-arm/feige-supervisor') return '救援守护进程'
    if (name.startsWith('rescue/')) return '救援工具'
  }
  if (name.endsWith('.apk')) return '安装包'
  if (name.endsWith('.symbols')) return '调试符号'
  return '归档文件'
}

export function outputBranches(run, project) {
  const branches = (run?.images || []).map(image => ({
    title: image.name, summary: image.tag ? '镜像 · ' + image.tag : '镜像',
    fields: [['仓库', image.repository], ['摘要', image.digest]],
  }))
  for (const bundle of run?.artifacts || []) {
    const auxiliary = []
    const files = []
    for (const [name, meta] of Object.entries(bundle.files)) {
      if (['build.txt', 'SHA256SUMS', 'apk-metadata.txt', 'signing-certificate.txt'].includes(name)) {
        auxiliary.push([name, meta.sha256])
        continue
      }
      const summary = [fileType(name, project), fileSize(meta.size)].filter(Boolean).join(' · ')
      files.push({ title: name, shortTitle: name.split('/').at(-1), summary,
        fields: [['归档', bundle.id], ['SHA-256', meta.sha256]] })
    }
    branches.push(...files)
    if (auxiliary.length) branches.push({
      title: bundle.name ? bundle.name + ' · 构建与校验' : '构建与校验',
      summary: auxiliary.length + ' 个辅助文件', fields: [['归档', bundle.id], ...auxiliary],
    })
  }
  return branches
}

export function expandOutputs(graph) {
  const nodes = [...graph.nodes], edges = [...graph.edges]
  for (const [index, branch] of graph.outputs.entries()) {
    const id = 'output-item-' + index
    nodes.push({ id, data: {kind:'entry', section:'产物明细', parallel:true, shortTitle:branch.title, ...branch} })
    edges.push({ id:'outputs-' + id, source:'outputs', target:id })
  }
  return {...graph, nodes, edges}
}
