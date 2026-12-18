import { fileModes, isFileCI } from './fileCI.js'
import { groups, stages } from './pipelineFlow.js'

const strategies = { select_branches: '分支白名单', filter_match: '匹配配置分支', use_push: '推送分支', use_configured: '配置分支', all: '全部分支' }
const labels = {
  manual: '手动', cli: 'CLI', webhook: 'Webhook', cron: '定时', scheduled: '定时', retry: '重试',
  completed: '成功', success: '成功', failed: '失败', running: '运行中', pending: '等待中', stopped: '已停止',
  skipped: '跳过', notified: '已接受', ignored: '未命中', disabled: '已禁用', started: '已创建',
  restricted: '受限', unknown: '未记录', healthy: '健康', unverified: '未确认', preview: '仅预演',
}
export const label = key => labels[key] || key || '未记录'
export function tone(status) {
  if (['success', 'healthy', 'completed'].includes(status)) return 'text-emerald-700 dark:text-emerald-400'
  if (status === 'failed') return 'text-destructive'
  if (['pending', 'running', 'started'].includes(status)) return 'text-blue-600 dark:text-blue-400'
  if (['preview', 'unverified'].includes(status)) return 'text-amber-700 dark:text-amber-400'
  return 'text-muted-foreground'
}

export function outputsOf(form) {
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
  const workflow = run ? plan.workflow : form.workflow_path
  const dockerfile = !files && (run ? plan.dockerfile : form.dockerfile_name)
  const build = fileModes[project] || project || '历史配置未记录'
  add('build', ['trigger'], 'build', '编译构建', build, workflow || dockerfile || run?.builder || '项目构建配置',
    [['构建主机', run?.builder], ['Profile', run ? plan.profile : form.profile], ['任务', run?.task_id]],
    { status: run?.status, link: run && '/app/tasks/' + run.task_id, action: '构建详情' })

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
  add('outputs', ['build'], 'artifact', '产物', files ? '文件归档' : project ? '镜像' : '构建输出', summary, fields)

  if (!run && channel) {
    add('channel', ['outputs'], 'publish', '已有发布规则', options.publish[channel.ref]?.name,
      channel.condition, [['签名执行器', channel.configured ? '已配置，按原策略校验' : '未启用，仅归档']],
      { status: channel.configured ? undefined : 'disabled' })
  }
  for (const [i, pub] of (run?.publications || []).entries()) {
    add('release-' + i, ['outputs'], 'publish', '签名发布', pub.name,
      pub.status === 'success' ? '发布成功，清单回读一致' : '发布与回读 · ' + label(pub.status), [], { status: pub.status })
  }

  function targets(parent, items, preview = false) {
    for (const [i, target] of (items || []).entries()) {
      const health = target.health && '健康检查 · ' + label(target.health)
      add(parent + '-target-' + i, [parent], 'host', target.type || '部署目标', target.name || '目标 ' + (i + 1),
        health || '部署目标', [], { status: preview ? 'preview' : target.status })
    }
  }
  for (const kind of groups) {
    for (const [index, node] of (config?.[kind] || []).entries()) {
      const target = options[kind]?.[node.ref]
      const artifacts = node.artifacts ? Object.values(node.artifacts) : [node.artifact]
      const mapping = Object.entries(node.artifacts || {}).map(([service, output]) => [service, output])
      const duplicate = !run && kind === 'deploy' && hooks.some(h => h.ref && h.ref === node.ref)
      const link = kind === 'deploy' ? '/app/deploy/' + node.ref : kind === 'downstream' ? '/app/pipeline/' + node.ref + '?tab=flow' : null
      const id = add(kind + '-' + index, ['outputs'], kind, stages[kind], target?.name || '目标不可用',
        (node.mode === 'auto' ? '自动' : '手动') + ' · ' + artifacts.join('、'),
        [...mapping, ['提醒', duplicate && '已存在同目标回调，请避免重复触发'],
          ...(run ? [...new Set(artifacts)].map(alias => [alias, run.bindings?.[alias] || '本次没有唯一可核验的产物']) : [])],
        { status: 'preview', link: target && link })
      if (kind === 'deploy') targets(id, run ? plan.targets?.[node.ref] : target?.targets, true)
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
    const deploy = add('deployment-' + i, [id], 'deploy', run ? '部署任务' : '部署配置', dest.name,
      run ? '部署版本未核实' : dest.type || '关联部署配置', [['任务', hook.deploy_task_id]],
      { status: hook.deployment_status, link: run ? '/app/tasks/deploy/' + hook.deploy_task_id : '/app/deploy/' + hook.ref,
        action: run ? '部署详情' : '查看部署配置' })
    targets(deploy, run ? hook.results : dest.targets)
  }
  return { nodes, edges }
}

// Import metadata supplies stage order, not individual job dependencies.
export function importedGraph(flow) {
  const { nodes, edges, add } = graph()
  let previous = add('source', [], 'trigger', '云效来源', flow.upstream ? '上游 Flow #' + flow.upstream : 'Git',
    flow.branch, [['提交', flow.commit]])
  const stages = new Map()
  for (const job of flow.jobs) {
    if (!stages.has(job.stage)) stages.set(job.stage, [])
    stages.get(job.stage).push(job)
  }
  for (const [stage, jobs] of stages) {
    previous = add('stage-' + nodes.length, [previous], 'build', stage || '原流水线阶段',
      jobs.map(j => j.name).join('、'), jobs.length + ' 个作业',
      jobs.map(j => [j.name, j.steps.map(s => s.name).join(' → ')]))
  }
  return { nodes, edges }
}
