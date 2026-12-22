「接口说明」只列常用构建接口，按流水线、直接构建、任务与日志、制品分类。展开接口可查看当前版本的请求参数和响应状态码。

## 从触发到下载
1. 用 `GET /api/pipelines` 查找团队流水线，确认分支、推送和回调设置。
2. 用 `POST /api/pipelines/{pipeline_id}/run` 触发构建，保存返回的 `task_id`。多任务构建可按 `task_ids` 逐个跟踪。
3. 用 `GET /api/build-tasks/{task_id}` 查询状态，在同一路径末尾加 `/logs` 获取日志。可用 `after_id` 增量读取。
4. 用 `GET /api/pipelines/{pipeline_id}/artifacts` 查找本次构建的制品。按制品 ID 校验并下载文件。

## 安装 CLI
在 App2Docker 源码根目录的 Python 3.9 或更高版本虚拟环境里执行以下命令。为 CLI 生成独立的本地密钥，已有同名文件时请另选名称。

```sh
python -m pip install -e ./cli
app2docker --help
ssh-keygen -t ed25519 -f ~/.ssh/app2docker_cli
```

## 配置连接
在「账户菜单 → CLI 认证」上传 .pub 公钥，复制返回的凭证 ID。替换以下示例域名、团队 ID 和凭证 ID。私钥始终保留在本机。

```sh
app2docker config set --server https://app.example.com \
  --credential-id CREDENTIAL_ID \
  --private-key ~/.ssh/app2docker_cli --team-id TEAM_ID
app2docker doctor
app2docker pipeline list
```

## 一键连接 AI Agent

**使用 DeepSeek 或豆包时怎么选目录？** 在支持该模型的编程助手中配置模型，确认助手可以调用本地终端，再按助手选择 Skill 目录。接入页的 API Key 由 App2Docker 签发，只用于访问 App2Docker。请勿在接入页填写模型密钥，也不要把接入指令发到普通聊天窗口。

1. 使用 HTTPS 打开首页「连接 AI Agent」，或进入「账户菜单 → CLI 认证」。确认当前团队，选择证书或 API Key、助手目录、凭证名称和有效期。
2. 点「生成并复制接入指令」，在 5 分钟内交给可信的 AI 编码助手在 macOS 或 Linux 终端执行。需要 Python 3.9+。证书模式只上传公钥，如缺少依赖会使用 venv 从阿里云 PyPI 镜像安装 cryptography。API Key 自动保存到目标机。
3. 安装器会校验安装包，安装专用 CLI 和 app2docker-build Skill，运行验连和流水线列表查询。通义千问 Qwen Code、Kimi Code CLI、Qoder 和 Codex 选择共享目录 `~/.agents/skills`。Claude Code 使用 `~/.claude/skills`。重新加载助手后，确认能找到 `app2docker-build`。

在 TRAE 或腾讯 CodeBuddy 的终端中，可用安装器输出的专用 CLI 路径运行 `doctor` 或 `pipeline list`。使用共享目录的助手会共用同一个 Skill 链接，重新接入后都会切换到新配置。

指令包含一次性接入码，切勿公开。接入前可作废指令，接入后在凭证列表禁用或删除。选择的团队只是默认团队，凭证继承当前账号权限。重新接入后请撤销旧凭证。不要向助手发送私钥、密码或长期 Key。

可以先让助手列出团队可用的流水线。执行 `app2docker pipeline list --json` 只查询列表。要验证构建，可在已有构建配置的项目中这样提问。

> 构建当前已推送的提交，不要推送镜像或部署。跟踪到结束，返回任务 ID 和结果。如果失败，指出失败步骤和相关日志。

下面的命令实际提交任务。请先确认工作区干净、当前提交和上游分支一致，并检查项目构建配置。

```sh
app2docker build --source git --no-push --json
```

CLI 跟踪时将实时日志写入标准错误，最终结果以 JSON 写入标准输出。只想获取任务 ID 时可加 `--detach`。现有流水线会沿用自己的推送和回调配置，触发前请单独核对。

## 跟踪任务
使用 `app2docker task status TASK_ID` 查询状态，使用 `app2docker task logs TASK_ID --follow` 跟踪日志。执行 `app2docker pipeline trigger PIPELINE_ID --branch dev --detach` 会真实提交任务，先确认目标分支、推送选项和回调。通过 API 调用时按「接口说明」选择认证方式，并带上对应团队参数。

## 单次跳过缓存
手动触发流水线时，向 `POST /api/pipelines/{pipeline_id}/run` 传入 `{"cache_off":true}`。手动 Git 构建可在 `build_steps` 中传入 `cache_off` 或 `cache`。例如 `{"build_steps":{"cache":{"mode":"auto"}}}`。跳过优先于其他配置，不改变后续触发规则。
