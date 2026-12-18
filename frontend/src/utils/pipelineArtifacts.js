// Entries share the original immutable bundle. Expanding a graph never creates new artifacts.
export function fileSize(value) {
  if (!Number.isFinite(value)) return ''
  if (value < 1024) return value + ' B'
  if (value < 1024 ** 2) return (value / 1024).toFixed(1) + ' KiB'
  return (value / 1024 ** 2).toFixed(1) + ' MiB'
}

export function platformLabel(platform) {
  const [os, arch, ...rest] = platform.split('-')
  const system = {linux:'Linux', windows:'Windows', darwin:'macOS'}[os]
  return system && arch && !rest.length ? system + ' ' + arch.toUpperCase() : platform
}

// Old single-platform manifests have no matrix. Only group them when the
// manifest itself identifies the primary file, never by repository name.
export function targetsOf(bundle) {
  if (bundle.outputs?.length) return bundle.outputs
  if (bundle.matrix?.length) return bundle.matrix
  if (bundle.platform && Object.hasOwn(bundle.files, bundle.platform)) {
    return [{platform:bundle.platform, file:bundle.platform, companions:Object.keys(bundle.files)
      .filter(name => ![bundle.platform,'SHA256SUMS','build.txt'].includes(name))}]
  }
  return []
}

export function fileGroups(bundle) {
  const remaining = new Set(Object.keys(bundle.files))
  const groups = targetsOf(bundle).map(row => {
    const names = [row.file, ...(row.companions || [])].filter(name => remaining.delete(name))
    return {title:platformLabel(row.platform), names}
  })
  if (remaining.size) groups.push({title:groups.length ? '构建与校验' : '', names:[...remaining]})
  return groups
}

function fileType(name) {
  if (name.endsWith('.apk')) return '安装包'
  if (name.endsWith('.symbols')) return '调试符号'
  return '归档文件'
}

export function outputBranches(run) {
  const branches = (run?.images || []).map(image => ({
    title: image.name, summary: image.tag ? '镜像 · ' + image.tag : '镜像',
    fields: [['仓库', image.repository], ['摘要', image.digest]],
  }))
  for (const bundle of run?.artifacts || []) {
    if (targetsOf(bundle).length) continue
    const auxiliary = []
    const files = []
    for (const [name, meta] of Object.entries(bundle.files)) {
      if (['build.txt', 'SHA256SUMS', 'apk-metadata.txt', 'signing-certificate.txt'].includes(name)) {
        auxiliary.push([name, meta.sha256])
        continue
      }
      const summary = [fileType(name), fileSize(meta.size)].filter(Boolean).join(' · ')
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
