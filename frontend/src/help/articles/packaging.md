按最终需要的文件选择构建方式。容器服务可以用内置模板或项目 Dockerfile。独立文件可以在工作流的 run 步骤生成，复制进 out 目录，再用 upload-artifact 归档。下列命令是项目示例，请按实际入口和工具链调整。

## Vue 静态站点
在具备 Node.js 和锁文件所需依赖的环境中构建。确认项目定义了 build 脚本，静态资源路径与部署目录一致。以下命令适用于已有完整 npm 缓存的离线环境。

```sh
npm ci --offline
npm run build
test -s dist/index.html
mkdir -p out
cp -R dist/. out/
```

交付静态文件时归档 out。需要网站镜像时，将 dist **内的文件**打包上传，选择静态网站模板。Node.js 服务端渲染项目需要运行时，改选 Node.js 模板或自带 Dockerfile。

## Java 可运行 JAR
确认应用使用的 JDK 主版本和入口类。先在有依赖缓存的执行器运行 Maven 或 Gradle 测试与打包。以下示例假设 Maven 已安装、依赖已缓存且输出名为 app.jar。

```sh
mvn -o package
mkdir -p out
cp target/app.jar out/
```

如果只需要镜像，可以选择 Java 上传模板并上传可运行 JAR。检查容器启动日志和应用监听端口，避免误选 sources、测试包或未包含依赖的普通 JAR。

## Python 服务与脚本
部署 Web 服务时，仓库根目录准备 requirements.txt，选择匹配解释器版本的 Python 模板，核对启动命令、工作目录和监听端口。涉及系统库时使用项目 Dockerfile。

分发脚本时，把入口放在 `app/__main__.py`，在已准备依赖的执行器运行测试并用标准库 zipapp 打包。

```sh
python -m unittest discover
mkdir -p out
python -m zipapp app -o out/tool.pyz
```

接收端需要兼容的 Python 解释器。zipapp 不会自动收集外部依赖，含原生扩展的项目优先使用镜像。

## Go 服务与网关
确保 go.mod 所需模块已经缓存。目标主机是 Linux x86_64 时可以这样构建纯 Go 程序。主包不在仓库根目录时，把最后的点改为实际路径。

```sh
go test ./...
mkdir -p out
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -o out/server .
```

使用 CGO 的程序还需匹配目标架构的 C 工具链和动态库。需要多平台产物时，在同一个构建脚本里分别设置 GOOS、GOARCH 与输出路径，再用 `build.outputs` 声明每个平台的文件。详见「流水线与触发器」中的「一次构建生成多份产物」。

## Rust 原生程序
使用预装 Cargo、对应 target、链接器以及依赖源缓存的执行器。提交 Cargo.lock，并将下方的工具名替换成 Cargo.toml 中的二进制目标名。

```sh
cargo test --locked --offline
cargo build --release --locked --offline
mkdir -p out
cp target/release/tool out/
```

需要容器镜像时用仓库 Dockerfile 分阶段编译。跨平台运行前核对 CPU 架构、libc 和动态链接依赖。

## Android 验证包
匹配 Android QA 预设的仓库使用专用构建镜像。手动执行后到历史构建核对版本号、包名、ABI、签名指纹和 APK 摘要。临时签名仅用于验证，不能直接替换正式签名的应用。查看「Android 与 Linux ARM 打包」了解如何区分构建和发布。

## ESP32 嵌入式固件
以 ESP-IDF 和 esp32 目标为例，先准备对应的板级配置与离线组件。通用 ESP-IDF 工程可以把以下脚本保存为 `ci/firmware.sh`，通过 `bash ci/firmware.sh` 运行，镜像须提前准备 SDK、Python 环境和编译器。

```bash
set -e
source "$IDF_PATH/export.sh"
idf.py -DIDF_TARGET=esp32 build
mkdir -p out
cp build/*.bin out/
(cd out && sha256sum *.bin > SHA256SUMS)
```

定制工程需使用各自版本化的编译入口，按项目定义选择应用 BIN。归档时记录板型、芯片、分区布局与版本。更换为 ESP32-S3 等型号时要重新核对目标和依赖。此步骤不烧录设备，不调用 OTA 服务。

## BIN 二进制制品
BIN 是文件格式。先由编译工具生成产物，明确应用固件、引导程序、分区表或合并镜像，再按用途收集文件。以下示例仅收集应用固件。

```sh
mkdir -p out
cp build/app.bin out/
test -s out/app.bin
(cd out && sha256sum app.bin > SHA256SUMS)
```

在工作流中把 `out` 作为上传目录。下载、解开制品包后，进入包含 BIN 的目录运行 `sha256sum -c SHA256SUMS`。摘要通过只说明内容与归档一致。设备升级还要检查硬件批次、版本策略和发布签名。

## ZIP 上传与下载
在「镜像构建」用文件上传导入站点 ZIP 时，将 index.html 和资源目录直接放在压缩包根目录。源码项目还需确认 Dockerfile 的构建上下文与解压后的层级一致。

要把结果交付为 ZIP，可在装有 Python 的文件工作流中准备 dist 目录，执行以下命令。out 放在 dist 外，避免将压缩包打包进自身。

```sh
mkdir -p out
python -m zipfile -c out/site.zip dist
python -m zipfile -t out/site.zip
python -m zipfile -l out/site.zip
```

使用 upload-artifact 上传 out 目录。历史构建下载的工作流制品有外层 tar，解开后可取得 site.zip。交付前解压到空目录并核对 dist/index.html。不要将 .env、私钥或缓存加入交付包。
