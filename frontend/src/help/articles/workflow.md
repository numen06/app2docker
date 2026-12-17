在 Git 仓库内维护 YAML，以 GitHub Actions 核心语法描述构建任务。适合需要下载文件、固件或自定义编译步骤的项目。

## 先准备执行环境
管理员先确定构建节点的 Docker ID，配置 `A2D_NUC_ID`。在 `A2D_CI_IMAGES` 中把执行器标签映射到本机已有的 sha256 镜像 ID，在 `A2D_CI_REPOSITORIES` 中按团队授权 HTTPS 仓库和构建类型。以下是两项配置各自的结构示例，请替换占位符。

```json
{"ubuntu-latest":"sha256:<镜像的64位十六进制ID>"}
```

```json
{"<团队ID>":{"https://git.example.com/demo/site.git":"github_actions"}}
```

工作流脚本在断网容器中运行。镜像要预装 sh、tar、timeout、编译工具和所需依赖。不能把远程执行器标签直接当作可用镜像。

## 写入最小示例
将文件保存到 `.github/workflows/build.yml` 并提交。以下示例用检出的 README 生成一个可下载目录，要求仓库中存在 `README.md`。

```yaml
name: package
on:
  push:
    branches: [main]
  workflow_dispatch:
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: mkdir -p out && cp README.md out/
      - uses: actions/upload-artifact@v4
        with:
          name: demo
          path: out
```

## 绑定流水线
在「流水线」选择「GitHub Actions · 核心语法」，选择已授权的数据源，填写 `main` 分支和上述文件路径。保存后先预览，再手动构建。在历史中核对提交、build 步骤和 demo 制品。

## 支持范围
使用 `needs` 编排作业，用 `run` 执行命令。内置动作覆盖 checkout、upload-artifact 和 download-artifact 的 v4 版本。用 `env` 引用授权凭证。复杂表达式、任意第三方 Action 和完整托管运行器环境均不在支持范围内，保存前应以工作流预览结果为准。
