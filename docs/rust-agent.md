# Rust 主机客户端

从 3.1.0 开始，内置客户端和独立镜像使用同一个 `app2docker-agent`。代码在 `agent/src`，依赖版本在 `agent/Cargo.lock`。服务端仍为 FastAPI，负责登记主机、管理权限和接收消息。服务端只负责拉起与回收本地子进程，独立客户端不依赖 Python。

## 使用方式

在能访问 Docker 的 Linux 构建机上执行。默认依赖源优先使用阿里云，失败后按锁文件回退。

```sh
docker build -f agent.Dockerfile -t local/app2docker-agent:3.1.0 .
docker run --rm --network none local/app2docker-agent:3.1.0 --version
```

主 Dockerfile 中的 `app2docker-agent` 目标也可单独构建。未推送仓库时，其他主机需要使用同架构的离线镜像或在目标机上构建。原生二进制可在对应操作系统和架构上用 `cargo build --manifest-path agent/Cargo.toml --locked --release` 生成。客户端以 Linux 为目标，依赖 Docker CLI，Compose 操作需要 Compose 插件。主程序默认从 PATH 寻找二进制，也可以设置 `A2D_AGENT_BIN`。设置 `A2D_LOCAL_AGENT_ENABLED=0` 可禁用内置客户端。

| 变量 | 用途 |
|---|---|
| SERVER_URL | 服务根地址。支持 http、https、ws、wss，跨主机使用 HTTPS 或 WSS。 |
| AGENT_SECRET_KEY | 新主机入网密钥。在主机管理中审批。 |
| AGENT_TOKEN | 配合密钥复用原标识。未设置时取 Docker ID 或 machine-id 的 SHA256 前 32 位。单独设置时使用已知主机令牌。 |
| AGENT_AUTH_HEADERS | 3.1.0 服务端设置为 1，使用请求头传递凭据，避免 URL 记录凭据。旧服务兼容模式走原查询参数。 |
| AGENT_ALLOW_DEPLOY | 独立客户端默认 0。仅在明确开放业务部署后设置为 1。内置客户端由服务端 A2D_LOCAL_AGENT_ALLOW_DEPLOY 控制，默认 0。 |

凭据文件仅允许运行用户读取。Docker socket 具有主机管理权限，应限定客户端和服务端的访问范围。不要将入网密钥、令牌或仓库凭据提交到版本库。

## 离线镜像安装

交付包适用于 Linux x86_64。在目标主机的交付目录执行摘要校验和镜像导入。可直接使用离线镜像，无需再次编译。首次接入请在主机管理页获取入网密钥，使用原有身份迁移时请先阅读下方回滚步骤。

```sh
sha256sum -c SHA256SUMS
docker load --input agent-3.1.0-linux-amd64.tar.gz
docker run --rm --network none local/app2docker-agent:3.1.0 --version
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
  local/app2docker-agent:3.1.0
```

新主机审批后会自动重连。主机管理应显示 Rust 版本和业务发布关闭，约 30 秒后心跳时间应更新。内置客户端由主程序启动，同一主机身份无需再运行上述独立容器。

## 升级和回滚

1. 检查目标主机没有正在执行的操作，保留现有镜像和配置。确认服务器地址、主机标识、架构与现有 Docker 目标。
2. 先停止这个身份对应的旧客户端，使用原身份启动新客户端。不要让两个连接使用同一个令牌。内置客户端在替换主程序时自动复用本地主机记录。
3. 核对主机 ID、Rust 版本、在线状态、心跳时间和发布开关。仅检查状态，不发业务部署。若身份不一致或无法连接，停止新客户端后再恢复原实例。
4. 独立外部主机须逐台迁移。升级服务端不会改写其他主机上的容器。

## 能力边界

每 30 秒心跳，连接中断后自动重连。Docker 统计使用汇总接口，采样在后台更新。支持主机信息、审批、Docker 容器、Compose 项目和 Stack 只读状态检查。部署开关关闭时拒绝部署并返回明确失败结果。开启后仅接收结构化 Docker 操作及单条 docker run 参数，支持通过标准输入传入 Compose 内容、私有仓库登录与多步骤顺序执行。任意 shell 复合脚本、强制删除式重建和未映射的旧策略需要另行适配。上线前应在隔离环境验收每个业务配置。
