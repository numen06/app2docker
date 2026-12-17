const state = (text, variant = 'default') => ({ text, variant })
const inactive = state('不参与')
const blocked = reason => state(reason, 'warning')

export function hostCapabilities(host) {
  const info = host.host_info || {}
  const docker = host.docker_info || {}
  const online = host.status === 'online'
  const build = host.purpose === 'build'
  if (host.builtin) {
    const available = host.local_builder && online && docker.connected === true
    return {
      build: available ? state('本机执行', 'success') : blocked('未就绪'),
      deploy: host.deploy_enabled === false ? blocked('发布关闭') : state('只读'),
      note: host.managed ? '支持发现本机 Portainer，也可代理 SSH 和 Portainer 主机。' : '内置客户端不作为团队部署目标。',
    }
  }
  if (host.relayOffline) {
    return {
      build: inactive, deploy: blocked('代理离线'),
      note: '等待代理 Agent 恢复连接，不会自动改为服务端直连。',
    }
  }
  if (host.host_type === 'ssh') {
    const test = host.probe
    const credential = host.has_private_key || host.has_password
    const deploy = !credential ? blocked('缺少凭证')
      : !test ? blocked('待验证')
      : !test.success ? state('连接失败', 'danger')
      : test.docker_available ? state('检测通过', 'success') : blocked('Docker 不可用')
    return { build: inactive, deploy, note: test ? '显示本次连接测试结果。' : '点击测试连接，确认 SSH 和 Docker 可用。' }
  }
  if (build) {
    const connected = online && host.worker_state !== 'offline'
    const status = !connected ? blocked('离线')
      : host.worker_state === 'busy' ? state('构建中', 'info')
      : docker.connected === false ? blocked('Docker 不可用')
      : host.worker_state === 'ready' && docker.connected === true ? state('可接单', 'success')
      : blocked('待就绪')
    return { build: status, deploy: inactive, note: '单架构 Docker 镜像 · 每次 1 项 · 镜像回传服务端' }
  }
  const portainer = host.host_type === 'portainer'
  const dockerDown = docker.connected === false
  let deploy
  if (!online) deploy = blocked(host.status === 'connecting' ? '连接中' : '离线')
  else if (portainer) deploy = dockerDown ? blocked('Docker 不可用') : state('端点在线', 'info')
  else if (info.deploy_enabled === false) deploy = blocked('发布关闭')
  else if (dockerDown) deploy = blocked('Docker 不可用')
  else if (info.deploy_enabled === true && docker.connected === true) deploy = state('可部署', 'success')
  else deploy = blocked('待验证')
  const note = portainer ? '通过 Portainer 部署，操作权限取决于接口凭证。'
    : info.deploy_enabled === false ? 'Agent 未开启业务发布。'
    : !online ? '等待 Agent 重新连接。'
    : '通过 Agent 执行部署，不接收构建任务。'
  return { build: inactive, deploy, note }
}
