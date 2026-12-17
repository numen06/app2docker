# Rust 主机客户端

从 3.1.0 开始，内置客户端和独立镜像使用同一个 `app2docker-agent`。代码在 `agent/src`，依赖版本在 `agent/Cargo.lock`。服务端仍为 FastAPI，负责登记主机、管理权限和接收消息。服务端只负责拉起与回收本地子进程，独立客户端不依赖 Python。

## 主机用途

新主机默认用于部署，实际发布仍由 `AGENT_ALLOW_DEPLOY` 单独控制。要分担单架构 Docker 镜像构建，请在 HTTPS 工作台用「一键接入 → Agent → 分担构建」。签发时绑定团队与用途，安装脚本传入 `AGENT_PURPOSE=build`。构建节点需要 3.2.0 或更新的独立 Agent 镜像及 Docker Buildx，使用单独的 WebSocket 通道和独立令牌。它只接收本团队的构建上下文和参数，每次构建一个镜像，回传上限 8 GiB。只接入可信机器，使用 `.dockerignore` 排除敏感文件。

## 内置 Agent 代理

内置 Rust Agent 3.3.0 随主程序启动，保留本机身份。平台管理员在自己管理的团队中打开「主机管理 → 内置 Agent → 发现并接入」，可查看本机 Portainer 并验证凭证。接入的 SSH、Portainer 是当前团队的独立主机，可按代理筛选。内置 Agent 不参与用途切换，发现和代理无需开启业务发布。

如需添加其他内网地址，在主程序容器上设置 `A2D_LOCAL_AGENT_RELAY_TARGETS`，格式同下文的独立 Agent 地址列表，重建主程序容器后生效。Linux Docker 主机如需通过宿主机端口发现服务，请为主程序配置 `--add-host host.docker.internal:host-gateway`。Docker Desktop 可使用内置 DNS。发现清单不会自动保存凭证或创建主机。

## 切换用途与发现服务

一键接入的独立 Rust Agent 从 3.3.0 起支持在线切换。团队管理员在主机卡片点击「切换为构建」或「切换为部署」并确认即可。主机身份和代理关系保留，任务执行中无法切换。旧版独立客户端需先升级，内置客户端不参与切换。

1. 安装后等待约 20 秒。看到「发现本机 Portainer」时，点「发现并接入」。也可从主机列表上方选择在线 Agent。提示只代表发现服务，不会自动创建主机。
2. 确认地址后填写 Portainer API Key，有多个环境时再选一个。优先使用证书可信的 HTTPS，HTTP 仅限可信隔离网络。SSH 需填写账号和密码。一台 Agent 可以代理多台主机，每台都有独立卡片和「Agent 代理 · 主机名」标识。点 Agent 卡片上的代理数量可筛选这些主机。同一 Portainer 的多个环境可通过「接入其他环境」分别加入。
3. 已有 SSH 或 Portainer 主机可点「更改连接」。使用原凭证前先确认地址属于目标主机。代理离线时连接失败，不自动改为直连。

默认读取本机 Docker 中 Portainer 的 9000、9443 端口映射、共享网络内可达的 Portainer 容器端口，以及映射到容器 22 的 SSH 服务。其他内网目标需在执行接入命令前设置环境变量，例如 `export APP2DOCKER_RELAY_TARGETS='ssh://192.168.1.20:22,https://192.168.1.21:9443'`。仅支持内网 IPv4，不扫描网段。

一键接入会启用 `AGENT_RELAY_DISCOVERY=1`，添加 `host.docker.internal:host-gateway`，并将登记地址传入 `AGENT_RELAY_TARGETS`。更新已有独立 Agent 时保留原一键接入令牌及服务地址，重新创建容器后以服务端保存的用途为准。未使用独立接入令牌的旧主机需要单独登记。反向代理需支持 `/api/ws/agent-control` 和 `/api/ws/agent-service` 的 WebSocket 升级。代理仅允许本机清单中的目标，最多 64 个地址、16 条并发连接。

## 使用方式

在能访问 Docker 的 Linux 构建机上执行。默认依赖源优先使用阿里云，失败后按锁文件回退。

```sh
docker build -f agent.Dockerfile -t local/app2docker-agent:3.3.1 .
docker run --rm --network none local/app2docker-agent:3.3.1 --version
```

主 Dockerfile 中的 `app2docker-agent` 目标也可单独构建。未推送仓库时，其他主机需要使用同架构的离线镜像或在目标机上构建。原生二进制可在对应操作系统和架构上用 `cargo build --manifest-path agent/Cargo.toml --locked --release` 生成。客户端以 Linux 为目标，依赖 Docker CLI，Compose 操作需要 Compose 插件。主程序默认从 PATH 寻找二进制，也可以设置 `A2D_AGENT_BIN`。设置 `A2D_LOCAL_AGENT_ENABLED=0` 可禁用内置客户端。

| 变量 | 用途 |
|---|---|
| SERVER_URL | 服务根地址。支持 http、https、ws、wss，跨主机使用 HTTPS 或 WSS。 |
| AGENT_SECRET_KEY | 新主机入网密钥。在主机管理中审批。 |
| AGENT_TOKEN | 配合密钥复用原标识。未设置时取 Docker ID 或 machine-id 的 SHA256 前 32 位。单独设置时使用已知主机令牌。 |
| AGENT_AUTH_HEADERS | 3.1.1 服务端设置为 1，使用请求头传递凭据，避免 URL 记录凭据。旧服务兼容模式走原查询参数。 |
| AGENT_ALLOW_DEPLOY | 独立客户端默认 0。仅在明确开放业务部署后设置为 1。内置客户端由服务端 A2D_LOCAL_AGENT_ALLOW_DEPLOY 控制，默认 0。 |

凭据文件仅允许运行用户读取。Docker socket 具有主机管理权限，应限定客户端和服务端的访问范围。不要将入网密钥、令牌或仓库凭据提交到版本库。

## 离线镜像安装

交付包适用于 Linux x86_64。在目标主机的交付目录执行摘要校验和镜像导入。可直接使用离线镜像，无需再次编译。首次接入请在主机管理页获取入网密钥，使用原有身份迁移时请先阅读下方回滚步骤。

```sh
sha256sum -c SHA256SUMS
docker load --input agent-3.1.4-linux-amd64.tar.gz
docker run --rm --network none local/app2docker-agent:3.3.1 --version
```

用受限权限的 `/etc/app2docker/agent.env` 配置服务地址、认证和开关。以下示例中的地址和密钥需替换为实际值。保留旧主机身份时，按表格填写原来的 `AGENT_TOKEN`。

```dotenv
SERVER_URL=https://app2docker.example.com
AGENT_SECRET_KEY=REPLACE_WITH_ENROLLMENT_KEY
AGENT_AUTH_HEADERS=1
AGENT_ALLOW_DEPLOY=0
```

确认旧客户端已停止，且待运行的容器名未被占用。

```sh
chmod 600 /etc/app2docker/agent.env
docker run -d --name app2docker-agent-rust --restart=unless-stopped \
  --env-file /etc/app2docker/agent.env \
  -v /var/run/docker.sock:/var/run/docker.sock \
  local/app2docker-agent:3.3.1
```

新主机审批后会自动重连。主机管理应显示 Rust 版本和业务发布关闭，约 30 秒后心跳时间应更新。内置客户端由主程序启动，同一主机身份无需再运行上述独立容器。

## 升级和回滚

1. 检查目标主机没有正在执行的操作，保留现有镜像和配置。确认服务器地址、主机标识、架构与现有 Docker 目标。
2. 先停止这个身份对应的旧客户端，使用原身份启动新客户端。不要让两个连接使用同一个令牌。内置客户端在替换主程序时自动复用本地主机记录。
3. 核对主机 ID、Rust 版本、在线状态、心跳时间和发布开关。仅检查状态，不发业务部署。若身份不一致或无法连接，停止新客户端后再恢复原实例。
4. 独立外部主机须逐台迁移。升级服务端不会改写其他主机上的容器。

## 只读检查

3.1.1 支持通过标准输入按行读取 JSON，每行是一个包含 `deploy_config` 和可选 `context` 的 Agent 请求。检查只解析参数，不连接服务器、不读取 Docker、不拉取镜像、不输出原始参数。标准输出每行给出 `valid`，解析成功时还会返回步骤数 `steps`。有任何一条不支持或输入为空，退出码非零。

```sh
printf '%s\n' '{"deploy_config":{"deploy_mode":"docker_run","command":"-d --name demo example:v1"}}' | docker run --rm -i --network none local/app2docker-agent:3.3.1 --check-config
```

## 能力边界

每 30 秒心跳，连接中断后自动重连。Docker 统计使用汇总接口，采样在后台更新。支持主机信息、审批、容器、Compose 项目和 Stack 的只读状态检查。部署开关关闭时拒绝部署。

开启后支持结构化 Docker 配置、单条 `docker run` 或服务端去掉前缀后的选项、Compose 标准输入、私有仓库登录与多步骤顺序执行。Compose 项目名可以沿用应用名称。显式 `redeploy: true` 加 `remove_and_redeploy` 在 Compose 上使用 `up -d --force-recreate`，不执行 down 或删除卷。Docker Run 和 Stack 的强制删除重建会被拒绝。主机端不会通过 shell 解释复合命令。

参数检查不能确认镜像、容器内脚本、端口、挂载、运行权限或发布结果。授予 Docker socket 访问权的容器可控制主机，开放部署前需在隔离环境逐条复核。

## Docker Run 启动判定

3.1.2 起，独立客户端与内置客户端按本次后台启动返回的容器 ID 检查状态。启动观察至少 3 秒。有 Docker 健康检查时，客户端会等待健康状态变为 healthy，等待上限为 120 秒。容器退出、重启、状态不可读或健康检查失败都会使任务失败。前台一次性命令沿用进程退出码。没有健康检查的服务只能判定进程在运行，建议在镜像中定义能反映业务就绪状态的 HEALTHCHECK。

升级主程序会更新内置客户端。独立部署的主机需加载新版镜像并使用原主机身份重新启动客户端。部署授权继续使用原设置。

## Compose 与 Stack 启动判定

3.1.3 起，Agent 在执行 Compose 前用 `docker compose config --format json` 解析生效的服务和副本数。部署后按项目标签查找容器，排除一次性容器，逐个核对运行状态、重启次数和 Docker 健康状态。全部副本连续就绪至少 3 秒才成功，最多等待 120 秒。检查也覆盖多步骤中的每次 Compose 部署。复查部署状态时读取当前快照。

Docker Stack 从管理节点读取各服务的运行和期望副本数。3.1.4 起还会核对服务版本及更新状态。更新进行中继续等待，暂停或回滚会判定本次部署失败，即使旧版本已恢复全部副本。执行 Compose 或 Stack 时主机需安装支持 JSON 配置输出的 Compose 插件。没有配置健康探针时，进程存活无法证明业务接口可用。探针应覆盖服务自己的就绪条件。独立 Agent 使用 3.1.4 后才具备上述检查。
