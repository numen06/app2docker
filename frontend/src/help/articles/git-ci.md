在 App2Docker 配置流水线，再把 Git 仓库的推送事件接入 Webhook。先用测试分支单独验证构建，确认制品和发布权限后，再决定是否接入测试环境部署。

## GitHub 仓库
1. 在「数据源」填写不带令牌的 HTTPS 克隆地址。私有仓库单独配置读取凭据，确认能列出目标分支。
2. 创建流水线，选择镜像构建或 GitHub Actions 核心语法。后者指定 `.github/workflows/build.yml`，在仓库中写好 push 分支和手动入口。
3. 保存流水线，设置独立 Webhook 密钥并复制回调地址。在仓库 Settings → Webhooks 新增回调，选择 JSON、填写相同的 Secret，订阅 Push。
4. 推送一条测试提交。在投递记录确认请求成功，再回到历史构建比对提交 SHA。GitHub 检测连接的 ping 不会生成构建。

如果仓库本身也启用了 GitHub Actions，同一个文件可能被两个平台分别执行。切换前先检查发布步骤，确保只有一处负责部署。参考 [GitHub 的投递校验说明](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)。

## Gitee 码云仓库
1. 新增 Gitee HTTPS 数据源并测试仓库访问，在 App2Docker 保存目标分支和流水线配置。
2. 在 Gitee 仓库「管理 → WebHooks」添加流水线回调地址，选择 Push，使用 HTTPS 和独立的 WebHook 密码模式。按服务端配置填写同一密钥。
3. 文件流水线要求 X-Gitee-Token 与密钥匹配，并使用包含 ref 和 after 的 Push 事件。Gitee 的密码与签名密钥模式不同，不能互换。使用工作流时在仓库中维护 App2Docker 可解析的 YAML。
4. 用真实测试提交检查构建结果。已有的 Gitee Go 配置需单独评估并转换，平台不会自动导入。

参考 [Gitee 的 WebHook 配置说明](https://help.gitee.com/webhook/how-to-add-webhook/)。

## GitLab
在仓库的 Webhooks 设置添加 HTTPS 回调，配置 Secret token，选择 Push 事件。核对 GitLab 投递状态、流水线过滤条件以及运行历史，不要将仓库拉取密码当作回调密钥。

## 云效 Codeup
连接仓库并选择目标分支，在仓库配置推送事件和回调密钥。用投递标识或提交 SHA 对照历史记录。若原 Flow 仍在运行，先对比制品和版本号，约定切换窗口后再变更原触发器。

## 从持续集成到持续交付
- **CI** 检出指定提交，执行测试、编译、镜像构建或文件归档。在历史记录中检查提交与结果。
- **CD** 镜像流水线可推送到仓库，再通过已配置的构建后回调触发测试部署。先单独验证部署配置，使用明确版本并保留上个可用版本。
- **检查结果** 构建成功、推送成功、部署成功分别核对。文件工作流只归档制品。应用商店、设备 OTA 和生产发布需要另行配置和授权。
