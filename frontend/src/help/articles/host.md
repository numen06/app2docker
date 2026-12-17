主机是部署目标。先选择连接方式，确认主机在线、Docker 可用，再授权部署。独立的主机客户端使用 Rust。

## 核对部署目标
在「部署管理」按目标主机名称和类型对应「主机管理」中的卡片。目标别名用于区分部署目标，同一台主机可对应多个别名。系统管理员可在「全部」和「Agent」中查看内置的「本地主机」状态。它未分配给团队，不能直接在团队主机列表中选用。在线表示客户端已连接，业务发布权限请单独核对。

## 一键接入主机
团队所有者或管理员通过 HTTPS 打开「主机管理 → 一键接入」。选择类型，生成并复制命令，在可信目标主机的终端运行。目标机需要 curl，能访问工作台的 HTTPS 地址。每条命令仅供一台机器使用，10 分钟后失效，可主动撤销。重新生成会替换自己在该团队同一类型的旧命令。请勿把命令粘贴到聊天或日志中。

- Agent 需要 Linux 和本机 Docker 权限。服务端应预先准备独立的 Rust Agent 镜像，默认使用 `local/app2docker-agent:3.1.4`，可通过服务端环境变量 `A2D_JOIN_IMAGE` 指定。安装程序会核对架构，缺少镜像时从当前服务下载。容器能访问 Docker 套接字，仅在信任的平台接入。现有同名容器不会被替换。默认使用机器名，重名可先设置 `APP2DOCKER_HOST_NAME`。启动后检查在线状态和发布开关。
- SSH 需要已运行的 SSH 服务。在终端确认可达地址、端口和账号，输入密码。使用 SSH 私钥时选择「添加主机」手动配置。
- Portainer 在终端输入服务端可访问的 HTTPS 地址、环境 Endpoint ID 和 API Key。使用账号密码时选择手动配置。

命令由团队管理员预先授权，登记成功后刷新「主机列表」。SSH 和 Portainer 仅登记连接信息，需要点击测试连接确认可用。两种服务的凭证通过 HTTPS 传给工作台。该流程不会修改目标机的 SSH 授权或执行应用部署。

## 手动接入 Rust Agent
1. 在「主机管理 → 添加主机」选择「Agent 主机」，按页面提示获取入网信息。准备能访问服务地址的 Linux Docker 主机。
2. 在源码根目录构建下方客户端镜像，或导入管理员提供的同架构镜像。
3. 单独创建仅运行用户可读的 agent.env 文件，填写服务根地址 `SERVER_URL`、入网密钥 `AGENT_SECRET_KEY`、`AGENT_AUTH_HEADERS=1` 和 `AGENT_ALLOW_DEPLOY=0`。远程连接使用 HTTPS，密钥不要提交到 Git。
4. 在目标主机启动客户端，回到主机列表核对身份，在需要时完成审批。

```sh
docker build -f agent.Dockerfile -t local/app2docker-agent:current .
chmod 600 agent.env
docker run -d --name app2docker-agent --restart unless-stopped \
  --env-file agent.env \
  -v /var/run/docker.sock:/var/run/docker.sock \
  local/app2docker-agent:current
```

仅在信任的主机挂载 Docker 套接字。独立客户端默认不允许部署。经授权后，才将对应部署开关改为 1 并使用新配置重建客户端。内置客户端使用服务端的 `A2D_LOCAL_AGENT_ALLOW_DEPLOY` 设置。

## SSH 与 Portainer
在「添加主机」选择对应类型。SSH 填写地址、端口及专用账号的认证信息，检查是否具备所需 Docker 权限。Portainer 填写实例地址和认证信息，核对目标环境。测试连通后再关联部署配置。

## 离线排查
核对服务地址、TLS 信任、代理的 WebSocket 转发和客户端日志。重装前确认是否需要保留原主机身份。不要让两个客户端同时使用同一身份连接。
