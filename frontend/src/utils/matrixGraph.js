import { declaredOutputs } from './fileCI.js'
import { fileSize, platformLabel, targetsOf } from './pipelineArtifacts.js'

// Only a committed manifest proves that a file was archived.
function outputStatus(run, main, step, upload, packing) {
  if (main) return 'archived'
  if (!run) return
  const failed = [step, upload, packing].find(s => ['failed', 'failure'].includes(s?.status))
  if (failed) return failed.status
  if (step?.status === 'skipped') return 'skipped'
  if (['running', 'pending', 'queued', 'building'].includes(run.status)) {
    return (packing || upload || step)?.status === 'running' ? 'running' : 'pending'
  }
  return run.artifacts_unavailable ? 'unknown' : 'unarchived'
}

// The run's immutable declarations and manifests take precedence over today's form.
export function matrixGraph(add, form, run, { execution, buildJob, buildStatus, archive, log }) {
  const build = form.flow?.build
  const artifacts = run?.artifacts || []
  const bundle = artifacts.find(b => targetsOf(b).length)
  const single = run ? run.outputs || bundle?.outputs : build?.outputs
  const matrix = run ? run.matrix || bundle?.matrix : !single && declaredOutputs(build)
  const named = artifacts.filter(b => b.name && b.files[b.name + '.tar'])
  const uploads = named.map(b => ({platform:b.name, file:b.name + '.tar', bundle:b}))
  const separate = run ? run.archive_mode === 'platform' || !!(bundle?.platform && (bundle.outputs || bundle.matrix))
    : !!build
  const rows = (run ? run.outputs || run.matrix : declaredOutputs(build)) ||
    (separate ? artifacts.flatMap(targetsOf) : bundle && targetsOf(bundle)) || uploads
  if (!rows?.length) return false
  const parents = new Map()
  const steps = buildJob?.steps || []
  const link = {link:log, action:'查看构建日志'}
  const archiveStatus = archive?.status || (bundle || named.length ? 'success' : !run ? undefined :
    ['running','pending'].includes(run.status) ? 'pending' :
    ['failed','failure','stopped'].includes(run.status) ? 'skipped' : 'unknown')
  const prepare = run ? run.prepare || [] : (build.prepare || []).map(s=>s.name)
  const compile = single && steps.find(step => step.kind === 'build')
  const name = run ? run.build_name : build?.name
  const before = add('build', ['trigger'], 'build', '编译构建',
    name || (single ? '文件构建' : matrix ? '矩阵构建' : named.length ? 'GitHub Actions' : '历史构建'),
    single ? '一次构建' : matrix ? rows.length + ' 项编译' : named.length ? execution.length + ' 个作业' : run?.commit?.slice(0,12),
    [['准备步骤', steps.length ? '' : prepare.join(' → ')], ['构建主机',run?.builder], ['任务',run?.task_id]],
    {...link, status:buildStatus || compile?.status, jobs:execution,
      duration:compile?.duration_ms ?? buildJob?.duration_ms})
  const files = bundle?.files || {}
  const targets = rows.map((row, i) => {
    const source = row.bundle || (separate ? artifacts.find(b => b.platform === row.platform &&
      targetsOf(b).some(r => r.file === row.file)) : bundle)
    const packing = separate && archive?.steps?.find(s => s.platform === row.platform)
    const main = source?.files[row.file], extra = row.companions || []
    const summary = [fileSize(main?.size), extra.length && ('配套 ' + extra.length + ' 项')].filter(Boolean).join(' · ')
    const step = matrix && steps.find(s => s.platform === row.platform)
    const upload = steps.find(s => s.uses === 'actions/upload-artifact@v4' && s.artifact === row.platform)
    const id = add('platform-' + i,[before],'platform',separate ? '平台归档' : '产物',
      platformLabel(row.platform),summary || row.file,
      [['主文件',row.file],['格式',row.format],['SHA-256',main?.sha256],['归档',source?.id],
        ['版本',separate && source?.version],['归档耗时',packing?.duration_ms != null && packing.duration_ms + ' ms'],
        ['校验清单',separate && source?.files.SHA256SUMS?.sha256]],
      {...link, status:outputStatus(run, main, step, upload, packing), duration:step?.duration_ms,
        companions:extra.map(name=>({name,...source?.files[name]})), compact:true,
        archive:separate && main ? source : null})
    if (separate) {
      for (const alias of new Set([row.platform, row.file, ...extra])) {
        parents.set(alias, parents.has(alias) ? null : id)
      }
    }
    return id
  })
  // Each platform is already an independently downloadable archive. Only
  // historical combined bundles need a shared version node.
  if (separate) return parents
  const summary = named.length ? named.length + ' 份产物' : bundle ? rows.length + ' 份产物 · ' + Object.keys(files).length + ' 个文件'
    : run ? (run.artifacts_unavailable ? '索引不可用' : '尚无归档') : rows.length + ' 份产物'
  add('outputs',targets,'artifact','版本归档',bundle?.version || (named.length ? '工作流归档' : '统一归档'),summary,
    [['归档',bundle?.id],['构建主机',run?.builder],['任务',run?.task_id],
      ...['build.txt','SHA256SUMS'].map(name=>[name,files[name]?.sha256])],
    {...link, status:archiveStatus,
      duration:archive?.duration_ms,jobs:archive?.steps ? [archive] : []})
  return parents
}
