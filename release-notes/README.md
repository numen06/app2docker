# 发行说明（Release Notes）

本目录存放各版本的**人工维护**说明文档，用于：

- 发布 **Gitee Release** 时复制正文或摘要到发行版描述
- 团队内查阅升级步骤、破坏性变更与注意事项

## Gitee 发行版

| 版本 | 升级内容 |
| --- | --- |
| [v3.3.3](https://gitee.com/numen06/app2docker/releases/tag/v3.3.3) | [修复 Gitee 限流导致的版本检查失败](3.3.3.md) |
| [v3.3.2](https://gitee.com/numen06/app2docker/releases/tag/v3.3.2) | [提交前检查凭证，缩小镜像构建范围](3.3.2.md) |
| [v3.3.1](https://gitee.com/numen06/app2docker/releases/tag/v3.3.1) | [优化 DeepSeek、豆包等模型的 CLI 接入指引](3.3.1.md) |
| [v3.3.0](https://gitee.com/numen06/app2docker/releases/tag/v3.3.0) | [一键接入 AI 助手、Flow 追踪与多平台制品](3.3.0.md) |
| [v3.2.1](https://gitee.com/numen06/app2docker/releases/tag/v3.2.1) | [部署健康检查、Rust Agent 代理与任务追踪](3.2.1.md) |
| [v2.0.1](https://gitee.com/numen06/app2docker/releases/tag/v2.0.1) | [跨仓库迁移镜像、复制流水线与团队管理](2.0.1.md) |
| [1.0.2](https://gitee.com/numen06/app2docker/releases/tag/1.0.2) | [改进 Portainer Stack 更新与 SSH 部署](1.0.2.md) |
| [1.0.1](https://gitee.com/numen06/app2docker/releases/tag/1.0.1) | [减少重复构建，修复并发任务排队](1.0.1.md) |
| [1.0.1-rc](https://gitee.com/numen06/app2docker/releases/tag/1.0.1-rc) | [编译与打包模板分离，改进定时触发](1.0.1-rc.md) |
| [v1.0.0-rc](https://gitee.com/numen06/app2docker/releases/tag/v1.0.0-rc) | [镜像构建、流水线触发与批量导出](1.0.0.md) |

## 约定

- 文件名与版本号对应：`1.0.0.md`、`1.0.1.md`（与 `backend/VERSION` 及 Gitee 标签一致，可带或不带 `v` 前缀，以仓库习惯为准）
- 应用对外展示的当前版本以仓库内 [`backend/VERSION`](../backend/VERSION) 为唯一来源
- 线上「检查更新」通过 Gitee Open API 读取 **Releases**，与本文档无自动关联，发版时请同步更新 Release 正文

## 编写发行说明

标题写明版本号和最重要的变化。首段说明从上一版升级后，用户可以做什么。正文按实际变化选择以下内容，提交记录链接可作补充。

1. 本版亮点 / 功能变更
2. 问题修复
3. 升级说明（Docker / 源码部署）
4. 破坏性变更与注意事项
