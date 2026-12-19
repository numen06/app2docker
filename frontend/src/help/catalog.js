// Only guides written for the public site belong here. Internal runbooks stay outside the bundle.
export const groups = [
  ['快速上手', [
    ['install', '部署 App2Docker', '安装 自建 docker run 升级 数据卷 初始化 端口 运维 回滚'],
    ['delivery', '第一次交付应用', '从零开始 快速开始 怎么部署应用 发布流程 部署项目 交付流程'],
    ['dashboard', '首页与工作台', '概览 仪表盘 切换团队 工作台首页'],
    ['team', '我的团队与账号', '消息中心 用户中心 注册 登录 加入团队 创建团队 成员 邀请 修改密码 邀请码'],
  ]],
  ['构建与交付', [
    ['packaging','多语言与固件打包','Vue Java Python Go Rust Android ESP ESP32 ESP-IDF BIN ZIP 压缩包 二进制 嵌入式 固件 打包方式 Node.js Cargo JAR'],
    ['step-build','镜像构建','打包 Dockerfile 上传 JAR Node.js Python Go 前端项目'],
    ['pipeline','流水线与触发器','新建 CI/CD CICD 自动构建 webhook 定时 cron 标签 GitHub GitLab Codeup 云效'],
    ['git-ci','GitHub 与 Gitee 接入 CI/CD','github gitee 码云 gitlab 云效 codeup webhook 自动触发 推送 自动部署 持续集成 持续交付'],
    ['workflow','GitHub Actions 工作流','yaml yml runs-on 编排 jobs steps 文件流水线 执行器'],
    ['credentials','流水线凭证管理','证书 密钥 secrets 密文 token p12 AccessKey 密码 签名'],
    ['android','Android 与 Linux ARM 打包','安卓 APK 安装包 推送 更新中心 QA 签名 网关 ARM 打包 发布'],
  ]],
  ['制品与任务', [
    ['validation','打包验证记录','验证范围 兼容性 支持列表 试跑结果 测试矩阵'],
    ['artifacts','产物管理与制品下载','产物 制品管理 下载 文件 校验 追踪 构建记录 打包跟踪'],
    ['tasks','任务管理','排队 运行状态 日志 取消 重试'],
    ['export','导出镜像','离线 tar gzip 导入'],
    ['image-migration','镜像迁移','同步 跨仓库 复制 定时'],
    ['team-requests','团队申请','审批 同意申请 拒绝 覆盖标签'],
  ]],
  ['资源与模板', [
    ['datasource','数据源','Git 仓库 代码源 分支 私有仓库 认证 拉取'],
    ['registry','镜像仓库','阿里云 ACR Registry 登录 推送镜像'],
    ['template','模板管理','自定义 Dockerfile 参数 变量 预览'],
    ['resource-package','资源包','挂载 文件 依赖 资源包管理'],
  ]],
  ['运行与部署', [
    ['host','主机管理与 Rust Agent','内网代理 分担构建 接入主机 主机接入 添加主机 客户端 agent Rust 入网 SSH Portainer 离线'],
    ['deploy','部署管理','怎么部署应用 发布服务 部署容器 部署项目 docker run compose yaml stack 回滚'],
    ['docker','Docker 管理','容器管理 运行 停止 重启 清理 容器日志'],
  ]],
  ['系统与安全', [
    ['users','用户管理','系统管理员 用户账号'],
    ['teams','团队管理','全局管理 团队列表'],
    ['roles','角色管理与资源授权','角色权限 菜单权限 无权限 成员 403'],
    ['logs','操作日志','审计 认证日志 登录记录'],
    ['api-docs','接口说明与 CLI','DeepSeek 深度求索 豆包 Doubao 通义千问 Qwen Code Kimi Code CLI Qoder TRAE 腾讯 CodeBuddy Codex Claude Code AI Agent 一键连接 API Key AI CLI AI 编码助手 app2docker-build Skill 构建接口 API 触发 日志 制品 命令行 公钥 CLI认证 终端'],
    ['troubleshooting','常见问题与排查','失败 报错 故障 排错 401 403 没有权限 触发失败 支持'],
  ]],
]
export const guides = groups.flatMap(([group, rows]) =>
  rows.map(([id, title, keywords]) => ({ id, title, keywords, group })))

export function helpPath(tab, name, query) {
  if (name === 'request-info' || (tab === 'team' && query.tab === 'requests')) return '/support/team-requests'
  if (tab === 'messages' || tab === 'user-center') return '/support/team'
  if (name === 'credential-history') return '/support/credentials'
  if (name === 'run-evidence' || name === 'pipeline-history') return '/support/artifacts'
  if (tab === 'pipeline' && query.tab === 'credentials') return '/support/credentials'
  return guides.some(g => g.id === tab) ? '/support/' + tab : '/support'
}
