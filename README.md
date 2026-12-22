<p align="center">
  <img src="frontend/public/landing/app2docker.svg" width="80" height="80" alt="App2Docker">
</p>

<h1 align="center">App2Docker</h1>

<p align="center"><strong>自托管 CI/CD 平台 · 用 AI 编程助手发起构建、追踪日志，用 Rust Agent 接入主机。</strong></p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#ai-与-cli">AI 与 CLI</a> ·
  <a href="#rust-agent">Rust Agent</a> ·
  <a href="#第一个工作流">工作流示例</a> ·
  <a href="#使用指南">使用指南</a> ·
  <a href="release-notes/3.3.3.md">v3.3.3 发行说明</a> ·
  <a href="LICENSE">MIT License</a>
</p>

<img src="docs/delivery.svg" width="100%" alt="从 Git 或 AI 助手调用 CLI 发起构建。镜像可推送仓库，通过 Rust Agent 部署并检查健康状态。各平台的文件独立归档和校验。">

App2Docker 运行在自己的 Docker 主机上。团队可以在网页配置流水线，在终端或 AI 编码助手里发起构建，再从 Flow 查看每一步的日志、耗时和制品。构建、推送和部署分别受配置与权限控制。

## AI 与 CLI

### 一键连接 AI Agent

「上次构建在哪一步失败了？帮我找出相关日志。」接入后，你可以这样问通义千问 Qwen Code、Kimi Code CLI 或 Qoder。TRAE 和腾讯 CodeBuddy 用户也可以在终端中直接调用 App2Docker CLI。

如果你使用 **DeepSeek、豆包** 等模型，请在支持该模型的编程助手中配置模型，并授予助手本地终端执行权限。App2Docker 通过 CLI 连接助手，无需填写模型 API Key。

1. 打开 App2Docker 首页的 **连接 AI Agent**，或进入工作台的 **账户菜单 → CLI 认证**。
2. 选择证书或 API Key，设置有效期。Qwen Code、Kimi Code CLI 和 Qoder 选 `.agents` 共享目录。点击 **生成并复制接入指令**，在 5 分钟内粘贴给可信的助手。
3. 助手在本机安装专用 [CLI](docs/cli-guide.md) 和 [Skill](skills/app2docker-build/SKILL.md)，验证连接并列出默认团队的流水线。安装不会触发构建、推送或部署。

需要 HTTPS 和带 Python 3.9+ 的 macOS 或 Linux。证书模式只上传公钥，API Key 模式自动把新密钥写入本机。**指令内的一次性接入码在兑换前相当于授权，凭证继承当前账号权限。** 建议使用最小权限账号，可在 CLI 认证页随时撤销。详见[接入、重连和撤销](docs/cli-guide.md#一键连接-ai-agent)。

重新加载助手后，可以这样交代任务。

> 构建当前已推送的提交，不要推送镜像或部署。跟踪到结束，给我任务 ID 和结果。如果失败，指出出错的步骤和相关日志。

### 手动使用 CLI

在仓库根目录的 Python 虚拟环境中执行 `python -m pip install -e ./cli`。按[连接指南](docs/cli-guide.md#配置连接)配置服务地址、团队和认证。用公钥认证时，私钥留在本机。切换到已配置构建规则的项目，确保工作区干净，当前分支已推送并与上游同步。

```sh
app2docker doctor
app2docker pipeline list --json
app2docker build --source git --no-push --json
```

最后一条命令会实际提交构建。跟踪时实时日志写入标准错误，最终 JSON 写入标准输出，方便脚本和 AI 助手读取。要接着看已有任务的日志，用 `app2docker task logs TASK_ID --follow`，将 `TASK_ID` 换成实际任务 ID。

## Rust Agent

主程序内置 Rust Agent。要接入另一台 Linux 主机，在 **主机管理 → 一键接入 → Agent** 选择用途，在目标机执行页面生成的命令。独立 Agent 空闲时，团队管理员可以在主机卡片上切换构建或部署用途，保留主机身份和代理关系。

| 用途 | 可以做什么 |
| --- | --- |
| 分担构建 | 空闲节点接收同团队的单架构 Docker 镜像构建任务，完成后回传镜像。文件流水线和多架构推送仍使用原执行器 |
| 执行部署 | 新主机默认用于部署，业务发布默认关闭。授权后可执行 Docker 或 Compose 部署，查看日志和健康检查结果 |
| 内网代理 | 内置和独立 Agent 都可发现本机 Portainer，代理多台已登记的 SSH 或 Portainer 主机。验证凭证后，每个目标都有独立的主机卡片 |

[主机接入与用途切换](frontend/src/help/articles/host.md) · [独立安装、离线镜像与代理配置](docs/rust-agent.md)

## 选择交付方式

| 你想交付什么 | 从哪里开始 | 如何验收 |
| --- | --- | --- |
| 容器服务 | 在「镜像构建」选择内置模板或项目 Dockerfile | 查看构建日志与镜像标签。开启推送后，在目标仓库核对版本 |
| Vue 静态站点、Java JAR、Python 程序包、Go 或 Rust 二进制 | 在「流水线」配置文件工作流，用项目工具链编译 | 在历史构建中下载制品，核对提交 SHA 和文件摘要 |
| Android APK、ESP32 固件、BIN 或 ZIP | 使用对应预设或预装工具链的执行器，指定归档路径 | 核验签名或文件完整性。应用分发和设备 OTA 另行配置 |
| 已构建的镜像 | 在「部署管理」选择目标主机、镜像和运行方式 | 在部署任务详情核对执行配置、容器状态和健康检查 |

同一次编译可生成多个目标文件。用 [build.outputs 声明各平台的主文件和配套文件](docs/examples/go-outputs.yaml)，Flow 会按平台展示独立归档，每个包都能单独下载和校验 SHA-256。

只需一次构建时，可以直接上传文件。需要重复构建时，将 Git 数据源、分支和构建参数保存为流水线，再接入 Webhook。镜像流水线也支持 Cron 定时触发。

## 快速开始

准备一台装有 Git 和 Docker 的 Linux 主机。下面的示例从发行版 `v3.3.3` 构建，首次启动只监听本机端口。

> **主机权限**　挂载 Docker 套接字会让 App2Docker 获得控制宿主机容器的权限。请使用受信任的专用主机，限制管理入口，不要把套接字交给仓库脚本。

### 1. 构建并启动

也可以直接下载发行版源码，解压后在项目根目录从 `docker build` 开始。Docker 会下载依赖、生成字体并编译前端和 Rust Agent，无需另外下载或上传静态资源包。

```sh
git clone --branch v3.3.3 --depth 1 https://gitee.com/numen06/app2docker.git
cd app2docker
docker build -t local/app2docker:3.3.3 .

docker volume create app2docker-data
docker run -d --name app2docker --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  -v app2docker-data:/app/data \
  -v /var/run/docker.sock:/var/run/docker.sock \
  local/app2docker:3.3.3
```

### 2. 检查服务

```sh
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/api/public/version
```

健康状态应为 `healthy`，版本应为 `3.3.3`。打开 [本机工作台](http://127.0.0.1:8000/)，全新数据卷的初始账号和密码均为 `admin`。**首次登录后立即修改密码**，再配置 HTTPS 和团队访问。已有数据卷沿用原账号。

### 3. 跑通第一次构建

1. 在「数据源」添加测试仓库，确认能列出目标分支。
2. 进入「镜像构建」，选择仓库和 Dockerfile，填写镜像名与标签。首次验证保持推送关闭。
3. 在「任务管理」打开构建详情，检查日志和输出。需要自动化时，再[创建流水线](frontend/src/help/articles/pipeline.md)。

已有实例升级前，请保留数据卷及匹配的 `secret_key.txt`。先用独立数据副本验证，避免两个版本同时写入同一数据卷。详见[安装、升级与回滚](frontend/src/help/articles/install.md)。

## 第一个工作流

下面的示例把仓库中的 `README.md` 归档为可下载的 `docs` 制品。它不需要语言工具链，也不会推送镜像或部署服务。

先按[执行环境配置](frontend/src/help/articles/workflow.md)授权测试仓库，并将 `ubuntu-latest` 映射到本地执行器镜像。文件工作流在断网容器中执行，请预装编译工具和依赖。将以下内容保存到测试仓库的 `.github/workflows/build.yml`。

```yaml
name: package-docs
on:
  workflow_dispatch:
  push:
    branches: [main]

jobs:
  package:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Prepare documentation
        run: mkdir -p out && cp README.md out/
      - uses: actions/upload-artifact@v4
        with:
          name: docs
          path: out
```

在「流水线」选择 **GitHub Actions · 核心语法**，指定 `main` 分支和工作流路径。预览后手动运行，在「历史构建」打开本次记录，核对提交 SHA，找到 `docs` 并点击「校验完整性」。

### 兼容范围

- **GitHub Actions** 支持 `push`、`workflow_dispatch`、`jobs`、`needs`、`steps`、`run`、`env` 和部分条件表达式。内置动作包括 `checkout@v4`、`upload-artifact@v4`、`download-artifact@v4`。不执行任意第三方 Action。
- **GitHub、Gitee、GitLab、云效 Codeup** 可通过 [Git 事件与 Webhook](frontend/src/help/articles/git-ci.md) 接入。若原平台也在运行同一份工作流，切换前先确认由哪一端负责发布。
- **云效 Flow** 支持只读导入和核对原有作业、步骤与上游依赖。导入记录保持禁用。需要执行时，先转换构建步骤、授权凭证并独立验证制品。

## 使用指南

部署后访问 [技术支持](http://127.0.0.1:8000/support)，可按模块或关键词搜索帮助。也可以直接阅读仓库中的指南。

| 主题 | 文档 |
| --- | --- |
| 构建与打包 | [模板](frontend/src/help/articles/template.md) · [各语言打包示例](frontend/src/help/articles/packaging.md) · [已验证范围](frontend/src/help/articles/validation.md) |
| 自动化 | [工作流语法](frontend/src/help/articles/workflow.md) · [流水线凭证](frontend/src/help/articles/credentials.md) · [CLI 与 AI 助手](docs/cli-guide.md) |
| 制品与镜像 | [校验和下载](frontend/src/help/articles/artifacts.md) · [镜像仓库](frontend/src/help/articles/registry.md) · [批量导出](frontend/src/help/articles/export.md) · [跨仓库迁移](frontend/src/help/articles/image-migration.md) |
| 主机与部署 | [Rust Agent、SSH 与 Portainer](frontend/src/help/articles/host.md) · [独立 Agent 安装](docs/rust-agent.md) · [容器与 Compose 部署](frontend/src/help/articles/deploy.md) |
| 团队与运维 | [团队权限](docs/team-permissions.md) · [操作日志](frontend/src/help/articles/logs.md) · [故障排查](frontend/src/help/articles/troubleshooting.md) |

## 参与贡献

欢迎通过 [Issues](https://gitee.com/numen06/app2docker/issues) 报告问题或提交改进建议。请附上 App2Docker 版本、Docker 环境、最小复现步骤和脱敏日志。提交代码时，请说明验证方式。修改工作台功能时，也请更新[对应的帮助文章](docs/public-support.md)。

公开仓库只收录通用脚本。请把业务脚本、签名材料和运行配置保存在私有环境中。测试账号由脚本随机生成密码，测试数据文件仅供本地使用。

首次克隆后，可运行 `git config --local core.hooksPath .githooks` 启用提交检查。检查使用 Python 3 读取暂存区，拦截本地文件与常见明文凭证。已安装 Gitleaks 8.30 时还会扫描暂存的改动。

App2Docker 使用 [MIT 许可证](LICENSE)。
