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

## 一次编译，多份产物

同一个 job 可以在一次 run 后多次收集产物。示例假设项目已有 scripts/build.sh，编译器和依赖已在执行镜像内准备好。

```yaml
on:
  push:
    branches: [dev]
  workflow_dispatch:
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: sh scripts/build.sh
      - uses: actions/upload-artifact@v4
        with: {name: linux-arm64, path: dist/linux-arm64}
      - uses: actions/upload-artifact@v4
        with: {name: windows-amd64, path: dist/windows-amd64.exe}
  verify:
    needs: build
    runs-on: ubuntu-latest
    steps:
      - uses: actions/download-artifact@v4
        with: {name: linux-arm64, path: check}
      - run: test -s check/linux-arm64
```

在「构建与制品」点击「预检」，展开「执行计划」查看作业、依赖和步骤。upload-artifact 在 App2Docker 内收集文件，每个名称独立保存，download-artifact 按名称读取。每次上传指定一个相对路径，可指向文件或目录。构建产物不会自动对外发布。

## 同一个作业需要执行多次时

可在 job 下使用 strategy.matrix.include 列出变量组合，或用多个数组生成笛卡尔积。两种形式分开使用，最多 16 种组合，整个工作流展开后最多 32 个作业。工作流按依赖顺序串行执行。下游的 needs 引用原作业名，等待所有变体结束。为每个变体指定不同的制品名。

```yaml
strategy:
  matrix:
    include:
      - target: linux-arm64
      - target: windows-amd64
steps:
  - uses: actions/checkout@v4
  - run: sh scripts/build.sh "${{ matrix.target }}"
  - uses: actions/upload-artifact@v4
    with:
      name: app-${{ matrix.target }}
      path: dist/${{ matrix.target }}
```

矩阵变量支持简单的文本替换。暂不支持 exclude、动态矩阵、并发参数和任意外部 Action。
