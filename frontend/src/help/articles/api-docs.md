「接口说明」只列常用构建接口，按流水线、直接构建、任务与日志、制品分类。展开接口可查看当前版本的请求参数和响应状态码。

## 从触发到下载
1. 用 `GET /api/pipelines` 查找团队流水线，确认分支、推送和回调设置。
2. 用 `POST /api/pipelines/{pipeline_id}/run` 触发构建，保存返回的 `task_id`。多任务构建可按 `task_ids` 逐个跟踪。
3. 用 `GET /api/build-tasks/{task_id}` 查询状态，在同一路径末尾加 `/logs` 获取日志。可用 `after_id` 增量读取。
4. 用 `GET /api/pipelines/{pipeline_id}/artifacts` 查找本次构建的制品。按制品 ID 校验并下载文件。

## 安装 CLI
在项目源码根目录的 Python 虚拟环境里执行以下命令。为 CLI 生成独立的本地密钥，已有同名文件时请另选名称。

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

## 跟踪任务
使用 `app2docker task status TASK_ID` 查询状态，使用 `app2docker task logs TASK_ID --follow` 跟踪日志。执行 `app2docker pipeline trigger PIPELINE_ID --branch dev --detach` 会真实提交任务，先确认目标分支、推送选项和回调。通过 API 调用时按「接口说明」选择认证方式，并带上对应团队参数。
