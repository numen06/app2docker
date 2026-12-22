在一台能运行 Docker 的 Linux 主机上安装 App2Docker，保留应用数据，并完成首次登录与升级检查。已有账号、只想部署自己的服务时，直接阅读「第一次交付应用」。

## 准备主机和镜像
安装 Docker，下载发行版源码并解压，或用 Git 克隆项目。确认当前用户能连接目标 Docker 引擎，8000 端口未被占用。进入源码根目录执行以下命令，Docker 会联网下载依赖、生成字体并构建前端、服务端与 Rust 主机客户端，无需准备静态资源包。

```sh
docker version
docker build -t local/app2docker:current .
```

已有管理员提供的同版本镜像时，可以跳过构建并将下方示例中的镜像名替换为已核验的镜像名和固定标签。

## 启动服务
1. 创建独立数据卷。数据库、配置、加密凭证依赖的密钥和制品都要持久化。
2. 以下命令只监听主机本地端口。先在本机验证，再按团队网络策略配置带 HTTPS 的反向代理。

```sh
docker volume create app2docker-data
docker run -d --name app2docker --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  -v app2docker-data:/app/data \
  -v /var/run/docker.sock:/var/run/docker.sock \
  local/app2docker:current
```

> Docker 套接字允许服务控制宿主机。只在受信任的专用主机上挂载，限制管理入口和仓库访问，切勿把套接字交给仓库脚本。

## 检查并登录
```sh
docker ps --filter name=app2docker
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/api/public/version
docker logs --tail 60 app2docker
```

健康接口应返回 healthy，版本接口应显示目标版本。用浏览器打开 http://127.0.0.1:8000 。首次安装按该版本随附的 README 使用初始化账号，先在「账户菜单 → 修改密码」设置独立密码，再开放外部访问。已有数据卷时沿用原有账号。

## 第一次配置
创建团队，添加可读取的 Git 数据源和测试镜像仓库。在「镜像构建」先运行一次不推送的构建。异地主机需要另行接入。文件流水线还要求管理员配置构建节点、仓库授权和执行器镜像，详见「GitHub Actions 工作流」。

## 升级与回滚
1. 记录原镜像摘要、网络、端口、环境配置和挂载。检查任务队列，等待构建和部署完成。
2. 涉及数据库迁移时，提前验证可恢复的备份，尤其要保留匹配的 `secret_key.txt`。隔离签名卷单独保管。
3. 先在独立数据副本验证新镜像，关闭对外触发和发布。切换时停止旧实例，按原参数启动新版本，避免两个实例同时写入同一数据卷。
4. 检查健康、版本、登录、流水线历史、制品校验和主机在线状态。失败时先停止新实例，确认旧程序兼容数据结构，再恢复旧镜像。需要恢复数据时先核对切换后的新增记录。
