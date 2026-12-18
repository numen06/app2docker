import { fileSize, platformLabel, targetsOf } from './pipelineArtifacts.js'

// The run's immutable declarations and manifests take precedence over today's form.
export function matrixGraph(add, form, run, job, log) {
  const build = form.flow?.build
  const bundle = run?.artifacts?.find(b => targetsOf(b).length)
  const single = run ? run.outputs || bundle?.outputs : build?.outputs
  const matrix = run ? run.matrix || bundle?.matrix : build?.strategy?.matrix?.include
  const named = (run?.artifacts || []).filter(b => b.name && b.files[b.name + '.tar'])
  const uploads = named.map(b => ({platform:b.name, file:b.name + '.tar', bundle:b}))
  const rows = single || matrix || (bundle && targetsOf(bundle)) || uploads
  if (!rows?.length) return false
  const steps = job?.steps || []
  const link = {link:log, action:'查看构建日志'}
  const status = step => step?.status || (!run ? undefined :
    ['running','pending'].includes(run.status) ? 'pending' :
    ['failed','failure','stopped'].includes(run.status) ? 'skipped' : 'unknown')
  const prepare = run ? run.prepare || [] : (build.prepare || []).map(s=>s.name)
  const compile = steps.find(step=>step.kind === 'build')
  const archive = run?.jobs?.find(j => j.name === '制品归档') ||
    (steps.at(-1)?.name === '校验与归档' ? steps.at(-1) : null)
  const execution = run?.jobs?.filter(j => j !== archive) || []
  const name = run ? run.build_name : build?.name
  const before = add('build', ['trigger'], 'build', '编译构建',
    name || (single ? '文件构建' : matrix ? '矩阵构建' : named.length ? 'GitHub Actions' : '历史构建'),
    single ? '一次构建' : matrix ? rows.length + ' 项编译' : named.length ? execution.length + ' 个作业' : run?.commit?.slice(0,12),
    [['准备步骤', prepare.join(' → ')], ['构建主机',run?.builder], ['任务',run?.task_id]],
    {...link, status:compile?.status || job?.status || run?.status, jobs:execution,
      duration:compile?.duration_ms ?? job?.duration_ms})
  const files = bundle?.files || {}
  const targets = rows.map((row, i) => {
    const source = row.bundle || bundle
    const main = source?.files[row.file], extra = row.companions || []
    const summary = [fileSize(main?.size), extra.length && ('配套 ' + extra.length + ' 项')].filter(Boolean).join(' · ')
    const step = matrix && steps.find(s => s.platform === row.platform)
    const state = main ? 'archived' : matrix ? status(step) : !run ? undefined :
      ['running','pending'].includes(run.status) ? 'pending' : 'unarchived'
    return add('platform-' + i,[before],'platform','产物',platformLabel(row.platform),summary || row.file,
      [['主文件',row.file],['格式',row.format],['SHA-256',main?.sha256],['归档',source?.id]],
      {...link, status:state, duration:step?.duration_ms,
        companions:extra.map(name=>({name,...files[name]})), compact:true})
  })
  const summary = named.length ? named.length + ' 份产物' : bundle ? rows.length + ' 份产物 · ' + Object.keys(files).length + ' 个文件'
    : run ? (run.artifacts_unavailable ? '索引不可用' : '尚无归档') : rows.length + ' 份产物'
  add('outputs',targets,'artifact','版本归档',bundle?.version || (named.length ? '工作流归档' : '统一归档'),summary,
    [['归档',bundle?.id],['构建主机',run?.builder],['任务',run?.task_id],
      ...['build.txt','SHA256SUMS'].map(name=>[name,files[name]?.sha256])],
    {...link, status:archive?.status || (bundle || named.length ? 'success' : status(archive)),
      duration:archive?.duration_ms,jobs:archive?.steps ? [archive] : []})
  return true
}
