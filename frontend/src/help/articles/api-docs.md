「接口说明」从当前服务的 OpenAPI 文档读取 HTTP 接口，另列 Agent WebSocket。可搜索路径或按模块和方法筛选，展开查看参数及响应状态码。命令行使用独立的个人认证，适合接入脚本、查询状态与跟踪构建。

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
