import { matrixGraph } from './matrixGraph.js'
import { outputBranches } from './pipelineArtifacts.js'
import { declaredOutputs, fileModes, isFileCI } from './fileCI.js'
import { groups, stages } from './pipelineFlow.js'

const strategies = { select_branches: '分支白名单', filter_match: '匹配配置分支', use_push: '推送分支', use_configured: '配置分支', all: '全部分支' }
const labels = {
  archived: '已归档', unarchived: '未归档', manual: '手动', cli: 'CLI', webhook: 'Webhook', cron: '定时', scheduled: '定时', retry: '重试',
  completed: '成功', success: '成功', failed: '失败', failure: '失败', cancelled: '已取消', running: '运行中', pending: '等待中', stopped: '已停止',
  skipped: '跳过', notified: '已接受', ignored: '未命中', disabled: '已禁用', started: '已创建',
  restricted: '受限', unknown: '未记录', healthy: '健康', unverified: '未确认', preview: '仅预演',
}
export const label = key => labels[key] || key || '未记录'
export function tone(status) {
  if (['success', 'healthy', 'completed', 'archived'].includes(status)) return 'text-emerald-700 dark:text-emerald-400'
  if (['failed', 'failure'].includes(status)) return 'text-destructive'
  if (['pending', 'running', 'started'].includes(status)) return 'text-blue-600 dark:text-blue-400'
  if (['preview', 'unverified'].includes(status)) return 'text-amber-700 dark:text-amber-400'
  return 'text-muted-foreground'
}

export function elapsed(ms) {
  if (!Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return ms + ' ms'
  if (ms < 60000) return +(ms / 1000).toFixed(1) + ' 秒'
  const seconds = Math.floor(ms / 1000)
  return Math.floor(seconds / 60) + ' 分 ' + seconds % 60 + ' 秒'
}

export function outputsOf(form) {
  const matrix = declaredOutputs(form.flow?.build)
  if (matrix) return matrix.map(row => row.platform)
  if (form.project_type === 'matrix') return []
  if (form.project_type === 'feige-android') return ['apk', 'symbols']
  if (form.project_type === 'feige-gateway') return ['linux-arm']
  if (form.project_type === 'github_actions') return []
  return form.selected_services?.length ? form.selected_services : ['image']
}

function graph() {
  const nodes = [], edges = []
  function add(id, parents, kind, section, title, summary, fields = [], options = {}) {
    const data = { kind, section, title, summary, fields: fields.filter(([, value]) => value), ...options }
    nodes.push({ id, data })
    for (const source of new Set(parents)) {
      edges.push({ id: source + '-' + id, source, target: id, preview: data.status === 'preview' })
    }
    return id
  }
  return { nodes, edges, add }
}

export function pipelineGraph(form, info) {
  const { nodes, edges, add } = graph()
  const { run, hooks = [], channel, options } = info
  const plan = run?.plan || {}
  const log = run?.task_id && '/app/tasks/' + run.task_id
  const jobs = run?.jobs || []
  const buildJobs = jobs.filter(job => !run.publications?.some(pub => pub.name === job.name))
  const execution = buildJobs.filter(job => job.name !== '制品归档')
  const buildJob = execution.length === 1 ? execution[0] : null
  const archiveJob = buildJobs.find(job => job.name === '制品归档')
  const archive = archiveJob || buildJob?.steps?.find(step => step.name === '校验与归档')
  const buildStatus = buildJob?.status || run?.status
  const config = run ? run.repository || plan.flow : form.flow.source === 'repository' ? info.repository?.flow : form.flow
  const project = run ? plan.project || run.project : form.project_type
  const files = isFileCI({ project_type: project })
  const branch = run ? run.branch : form.branch
  const triggers = ['手动']
  if (form.webhook_token) triggers.push('Webhook')
  if (form.trigger_schedule) triggers.push('定时')
  const mapping = form.branch_tag_mapping?.map(r => [r.branch, r.tag].filter(Boolean).join(' → ')).filter(Boolean).join('、')
  add('trigger', [], 'trigger', '触发', run ? label(run.trigger) : triggers.join(' · '), branch || '未固定分支',
    run ? [['提交', run.commit], ['运行批次', run.attempt]] : [
      ['流水线', form.enabled ? '已启用' : '已禁用'],
      ['推送规则', form.webhook_token && strategies[form.webhook_branch_strategy]],
      ['分支映射', mapping || form.webhook_allowed_branches?.join('、')],
      ['定时', form.trigger_schedule && form.cron_expression],
    ])
  const grouped = matrixGraph(add, form, run, { execution, buildJob, buildStatus, archive, log })
  if (!grouped) {
    const workflow = run ? plan.workflow : form.workflow_path
    const dockerfile = !files && (run ? plan.dockerfile : form.dockerfile_name)
    const stepCount = execution.flatMap(job => job.steps || []).length
    const build = fileModes[project] || project || '历史配置未记录'
    add('build', ['trigger'], 'build', '编译构建', build, workflow || dockerfile || (stepCount ? stepCount + ' 个步骤' : '项目构建配置'),
      [['构建主机', run?.builder], ['Profile', run ? plan.profile : form.profile], ['任务', run?.task_id]],
      { status: buildStatus, link: log, action: '查看构建日志', jobs: execution,
        duration: buildJob?.duration_ms ?? (!archive && !run?.publications?.length ? run?.duration_ms : undefined) })

    const images = run?.images || [], bundles = run?.artifacts || []
    const outputs = run ? [...images.map(i => i.name), ...bundles.flatMap(b => Object.keys(b.files))] : outputsOf(form)
    const tag = run ? run.tag : form.tag
    const image = run ? run.image : form.image_name
    const fields = [
      ['镜像', !files && image && [image, tag].filter(Boolean).join(':')],
      ['仓库', !files && !run && (form.push ? '构建后推送' : '仅构建')],
      ...images.map(i => [i.name, i.repository + '@' + i.digest]),
      ...bundles.flatMap(b => [['归档', b.id], ...Object.entries(b.files).map(([name, meta]) => [name, meta.sha256])]),
      ...(run?.received || []).map(f => ['已接收', f.name + ' · ' + f.sha256]),
      ['归档', run?.artifacts_unavailable && '索引不可用'],
    ]
    const summary = outputs.join(' · ') || (run ? '没有产物摘要' : '由工作流声明')
    const imageCount = run ? images.length : files ? 0 : outputs.length
    const fileCount = run ? outputs.length - images.length : 0
    const count = [imageCount && imageCount + ' 个镜像', fileCount && fileCount + ' 个文件']
      .filter(Boolean).join(' · ')
    add('outputs', ['build'], 'artifact', '产物', files ? '文件归档' : project ? '镜像' : '构建输出', summary, fields,
      { caption: count || summary, jobs: archiveJob ? [archiveJob] : [], duration: archive?.duration_ms, status: archive?.status,
        link: log, action: '查看构建日志' })

  }

  if (!run && channel) {
    add('channel', ['outputs'], 'publish', '已有发布规则', options.publish[channel.ref]?.name,
      channel.condition, [['签名执行器', channel.configured ? '已配置，按原策略校验' : '未启用，仅归档']],
      { status: channel.configured ? undefined : 'disabled' })
  }
  for (const [i, pub] of (run?.publications || []).entries()) {
    const job = jobs.find(j => j.name === pub.name)
    add('release-' + i, ['outputs'], 'publish', '签名发布', pub.name,
      pub.status === 'success' ? '发布成功，清单回读一致' : '发布与回读 · ' + label(pub.status), [], { status: pub.status,
        jobs: job ? [job] : [], duration: job?.duration_ms, link: log, action: '查看发布日志' })
  }

  function targets(parent, items, preview = false, link) {
    for (const [i, target] of (items || []).entries()) {
      const health = target.health && '健康检查 · ' + label(target.health)
      add(parent + '-target-' + i, [parent], 'host', target.type || '部署目标', target.name || '目标 ' + (i + 1),
        health || '部署目标', [['目标序号', i + 1]], { status: preview ? 'preview' : target.status,
          duration: target.duration_ms, link, action: '查看部署日志' })
    }
  }
  for (const kind of groups) {
    for (const [index, node] of (config?.[kind] || []).entries()) {
      const target = options[kind]?.[node.ref]
      const artifacts = node.artifacts ? Object.values(node.artifacts) : [node.artifact]
      const mapping = Object.entries(node.artifacts || {}).map(([service, output]) => [service, output])
      const duplicate = !run && kind === 'deploy' && hooks.some(h => h.ref && h.ref === node.ref)
      const link = kind === 'deploy' ? '/app/deploy/' + node.ref : kind === 'downstream' ? '/app/pipeline/' + node.ref + '?tab=flow' : null
      const hosts = kind === 'deploy' && (run ? plan.targets?.[node.ref] : target?.targets)
      const split = grouped && grouped.size > 0
      const parents = split ? artifacts.map(alias => grouped.get(alias)).filter(Boolean) : ['outputs']
      const unknown = split && parents.length !== artifacts.length
      const id = add(kind + '-' + index, parents.length ? parents : ['build'], kind, stages[kind], target?.name || '目标不可用',
        (node.mode === 'auto' ? '自动' : '手动') + ' · ' + artifacts.join('、') + (hosts?.length ? ' · ' + hosts.length + ' 台主机' : ''),
        [...mapping, ['未匹配', unknown && '请核对平台标识或文件路径'], ['提醒', duplicate && '已存在同目标回调，请避免重复触发'],
          ...(run ? [...new Set(artifacts)].filter(a => run.archive_bindings?.[a]).map(a => [a + ' 归档',run.archive_bindings[a]]) : []),
          ...(run ? [...new Set(artifacts)].map(alias => [alias, run.bindings?.[alias] || '本次没有唯一可核验的产物']) : [])],
        { status: 'preview', link: target && link })
      if (hosts) targets(id, hosts, true)
    }
  }

  // Existing callbacks depend on build completion. They don't transfer a pinned image.
  for (const [i, hook] of hooks.entries()) {
    const dest = options.deploy?.[hook.ref]
    const rule = [strategies[hook.strategy], hook.branches?.join('、')].filter(Boolean).join(' · ')
    const id = add('hook-' + i, ['build'], 'hook', '构建后回调',
      dest ? '部署 Webhook' : hook.status === 'restricted' ? '受限目标' : '外部 Webhook',
      rule || 'Webhook', [['HTTP', hook.code]], {status: run ? hook.status : hook.enabled ? undefined : 'disabled'})
    if (!dest || (run && !hook.deploy_task_id)) continue
    const items = run ? hook.results : dest.targets
    const deployLog = run && '/app/tasks/deploy/' + hook.deploy_task_id
    const summary = items?.length ? items.length + ' 台主机' + (run ?
      ' · ' + items.filter(t => ['success', 'completed'].includes(t.status)).length + ' 台成功' : '') : ''
    const deploy = add('deployment-' + i, [id], 'deploy', run ? '部署任务' : '部署配置', dest.name,
      summary || (run ? '未记录目标' : dest.type || '关联部署配置'),
      [['任务', hook.deploy_task_id], ['版本', run && '部署版本未核实'], ['部署方式', !run && dest.type]],
      { status: hook.deployment_status, duration: hook.duration_ms, link: deployLog || '/app/deploy/' + hook.ref,
        action: run ? '查看部署日志' : '查看部署配置' })
    targets(deploy, items, false, deployLog)
  }
  // Worker spans use a monotonic clock. Don't mix them with server wall time or count nested steps twice.
  const timed = jobs.length > 0 && jobs.every(job => Number.isFinite(job.duration_ms))
  return { nodes, edges, outputs: grouped ? [] : outputBranches(run),
    duration: timed ? jobs.reduce((total, job) => total + job.duration_ms, 0) : run?.duration_ms,
    durationLabel: timed ? '作业累计' : '构建任务' }
}

// These are display categories only. Imported metadata has stage order but no job dependencies.
function stepPhase(step) {
  if (/deploy/i.test(step.kind)) return ['deploy', '部署']
  if (/email/i.test(step.kind)) return ['notify', '通知']
  if (/ArtifactUpload|oss_upload/i.test(step.kind)) return ['artifact', '产物']
  if (/download/i.test(step.kind)) return ['artifact', '下载']
  if (/^签名/.test(step.name)) return ['sign', '签名验签']
  if (/^(登记.*OTA|发布)/i.test(step.name)) return ['publish', '发布']
  if (/docker/i.test(step.kind)) return ['build', '镜像构建']
  return ['build', '编译构建']
}

export function importedGraph(flow) {
  const { nodes, edges, add } = graph()
  let previous = [add('source', [], 'trigger', '云效来源', flow.upstream ? '上游 Flow #' + flow.upstream : 'Git',
    flow.branch, [['提交', flow.commit]])]
  const stages = new Map()
  for (const job of flow.jobs) {
    if (!stages.has(job.stage)) stages.set(job.stage, [])
    stages.get(job.stage).push(job)
  }
  for (const [stage, jobs] of stages) {
    // Expand short single-job workflows. Keep long, multi-service jobs readable in the inspector.
    const single = jobs.length === 1 && jobs[0]
    if (single && single.steps.length && single.steps.length <= 5) {
      for (const step of single.steps) {
        const [kind, section] = stepPhase(step)
        previous = [add('step-' + nodes.length, previous, kind, section, step.name, single.name,
          [['原阶段', stage], ['步骤类型', step.kind], ['制品路径', step.artifact], ['主机组', step.group],
            ['镜像', step.image], ['构建文件', step.dockerfile]], { caption: step.kind })]
      }
      continue
    }
    if (previous.length > 1 && jobs.length > 1) {
      previous = [add('join-' + nodes.length, previous, 'downstream', '阶段衔接', '进入下一阶段', stage)]
    }
    // Show a distinct service suffix when long parallel job names share a prefix.
    const suffixes = jobs.map(job => job.name.split('-').slice(-2).join('-'))
    const distinct = new Set(suffixes).size === jobs.length
    previous = jobs.map((job, index) => {
      const main = job.steps.find(s => /deploy|docker|build/i.test(s.kind)) || job.steps[0]
      const [kind] = main ? stepPhase(main) : ['build']
      const uploads = job.steps.filter(s => /ArtifactUpload|oss_upload/i.test(s.kind)).length
      const summary = job.steps.length + ' 个步骤' + (uploads ? ' · ' + uploads + ' 项上传' : '')
      return add('job-' + nodes.length, previous, kind, stage || '原流水线阶段', job.name, summary,
        job.steps.map((s, i) => [String(i + 1).padStart(2, '0') + ' · ' + s.kind, s.name]),
        { parallel: jobs.length > 1, shortTitle: distinct && job.name.length > 20 ? suffixes[index] : job.name })
    })
  }
  return { nodes, edges, imported: true }
}
