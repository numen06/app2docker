# 维护公开技术支持

首页和 /support 使用 Vue Router、shadcn 组件和单独加载的 Markdown 文档。只将适合匿名访问的内容放入 frontend/src/help/articles。构建把这个目录下所有 Markdown 打入静态资源。内部操作记录、真实工程名、团队信息、业务仓库地址、凭证与截图均不得放入该目录。

1. 在 frontend/src/help/articles 新建英文短文件名的 Markdown。首段为摘要，二级标题划分章节，命令使用带语言标识的围栏代码块。标题、摘要、关键词和正文用于浏览器内搜索。
2. 在 frontend/src/help/catalog.js 填写短文件名、标题和检索同义词。工作台菜单 ID 与文件名相同时，模块帮助自动指向这篇文章。特殊页面通过 helpPath 明确指定。
3. 首页打包卡片和代码平台入口使用章节序号，例如 /support/packaging#step-1。调整顺序要同步核对链接和 frontend/scripts/check-help.mjs。
4. 进入 frontend 执行 npm test 和 npm run build。匿名访问首页、目录、搜索和直接链接。只有实际完成的验证才写入公开记录，区分样例、项目、归档、外部发布和设备测试。

回归首页导航时，分别从登录、注册、技术支持、工作台侧栏和首页页脚点击品牌图标。登录前后都应回到 / 顶部，登录后刷新首页仍能通过“工作台”进入控制台。检查桌面折叠侧栏和移动端菜单。
