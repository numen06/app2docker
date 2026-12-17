# 隔离验证文件打包

使用 scripts/verify_packaging.py 可重复验证单种文件打包。执行脚本需要 App2Docker 运行环境、可访问的 Docker 引擎和预先准备的工具链镜像。不要在业务进程内导入并运行脚本。脚本只接受内置示例和本机已有镜像，临时源码、归档和工作目录在结束后清理。

## 运行一项

在专用的 Linux 构建节点，进入包含脚本的仓库根目录。以下命令使用本地 App2Docker 镜像作为测试环境。先将镜像名替换成实际的本机标识。无需挂载生产数据卷或签名卷。

```sh
docker run --rm -i --network none \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -e PYTHONPATH=/app --entrypoint python \
  local/app2docker:current - python --image local/app2docker:current \
  < scripts/verify_packaging.py
```

Docker 套接字仅提供给运行脚本的受信任测试容器。工作流作业在单独的断网容器中执行，不挂载套接字。相同标签可能对应不同镜像，脚本会先解析本地镜像 ID。工具镜像要能在 /work 写入，并提供 sh、tar、timeout 和 sleep。

| 第一个位置参数 | 额外要求 | 检查 |
| --- | --- | --- |
| vue | Node.js，额外挂载前端安装的 vue.global.prod.js 并传入 --vue-runtime 的容器内路径 | 编译 Vue 模板，收集运行时和 HTML |
| java | JDK，含 jar、javac | 编译、JAR 打包、运行 |
| python | Python 3 | zipapp 打包、运行 |
| go | Go 1.22 或更高版本 | 编译、运行 |
| rust | Rust、Cargo、C 链接器 | 离线构建 release 程序、运行 |
| esp32 | 预装 ESP-IDF、Python 环境和 ESP32 工具链，提供 IDF_PATH 和官方 hello_world 示例 | 交叉编译、固件头、摘要 |
| bin | sha256sum | 生成样本、传输后字节比对 |
| zip | Python 3、cmp | 压缩、解压、比对内容 |

脚本调用实际的工作流解析、执行、上传与制品归档逻辑。输出 VERIFIED 表示制品已回读、元数据符合预期且文件非空。样例不调用 Git 平台，不执行真实业务发布，不写入线上历史，也不操作设备。同架构的样例验证不代替应用项目的依赖解析、硬件验收或生产授权。

## 3.2.1 验证记录

8 个独立样例均已使用隔离执行器完成编译或打包、上传与归档回读。ESP-IDF 5.5.4 的 ESP32 示例交叉编译得到 136,528 字节的应用镜像。另有现成固件的签名、摘要和回读比对记录。两项均不涉及真机烧录和设备发布。Android 的验证来自专用构建流水线，不在本脚本中重复触发。
