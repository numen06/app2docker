# backend/app.py
import os
import sys

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from typing import Dict, Any

from backend.pipeline_credentials import router as pipeline_credentials_router
from backend.artifact_library import router as artifact_library_router
from backend.route_definitions import router
from backend.routes.teams import router as teams_router
from backend.routes.admin_teams import router as admin_teams_router
from backend.routes.resource_permissions import router as resource_permissions_router
from backend.ai_connect import router as ai_connect_router
from backend.host_join import router as host_join_router
from backend.build_workers import worker_socket
from backend.host_operations import router as host_operations_router
from backend.utils import ensure_dirs
from backend.version import get_version as _get_app_version
from backend.cli_credential_manager import RequestBodyHashMiddleware

# 创建 FastAPI 应用
app = FastAPI(
    title="App2Docker API",
    description="一键将应用打包成 Docker 镜像的可视化平台 - 支持 Java、Node.js、静态网站等多种应用类型",
    version=_get_app_version(),
)

# CORS 配置（允许前端访问）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 允许所有来源（开发环境）
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestBodyHashMiddleware)

# 注册路由（添加 /api 前缀）
app.include_router(ai_connect_router, prefix="/api")
app.include_router(host_join_router, prefix="/api")
app.include_router(host_operations_router, prefix="/api")
app.add_api_websocket_route("/api/ws/build-worker", worker_socket)
app.include_router(router, prefix="/api")
app.include_router(pipeline_credentials_router, prefix="/api")
app.include_router(artifact_library_router, prefix="/api")
app.include_router(teams_router, prefix="/api")
app.include_router(admin_teams_router, prefix="/api")
app.include_router(resource_permissions_router, prefix="/api")

# 静态文件服务（前端构建产物）
if os.path.exists("dist/assets"):
    app.mount("/assets", StaticFiles(directory="dist/assets"), name="assets")

# public/ 目录构建产物（首页截图等，Vite 会复制到 dist/landing/）
if os.path.isdir("dist/landing"):
    app.mount("/landing", StaticFiles(directory="dist/landing"), name="landing")

# 字体等静态资源（Vite 构建到 dist/fonts）
if os.path.isdir("dist/fonts"):
    app.mount("/fonts", StaticFiles(directory="dist/fonts"), name="fonts")

INDEX_FILE = "dist/index.html"
# 不走 SPA 回退的路径前缀（API、静态资源、健康检查等）
_SPA_SKIP_PREFIXES = ("api/", "assets/", "landing/", "fonts/")


def _serve_spa_index():
    if os.path.exists(INDEX_FILE):
        return FileResponse(INDEX_FILE)
    return HTMLResponse(
        content="<h1>前端未构建</h1><p>请先运行前端开发服务器或构建前端</p>",
        status_code=404,
    )


# 前端页面路由
@app.get("/", response_class=HTMLResponse)
async def serve_index():
    """提供前端页面"""
    return _serve_spa_index()


@app.get("/favicon.ico")
async def serve_favicon():
    """提供 favicon（优先使用前端构建产物中的 favicon）"""
    # 优先使用前端构建产物中的 favicon
    dist_favicon = "dist/favicon.ico"
    if os.path.exists(dist_favicon):
        return FileResponse(dist_favicon, media_type="image/x-icon")

    # 回退到 public 目录的 favicon（开发模式）
    public_favicon = "frontend/public/favicon.ico"
    if os.path.exists(public_favicon):
        return FileResponse(public_favicon, media_type="image/x-icon")

    # 回退到根目录的 favicon
    root_favicon = "favicon.ico"
    if os.path.exists(root_favicon):
        return FileResponse(root_favicon, media_type="image/x-icon")

    # 最后使用 vite 默认图标
    vite_svg = "frontend/public/vite.svg"
    if os.path.exists(vite_svg):
        return FileResponse(vite_svg, media_type="image/svg+xml")

    # 如果都不存在，返回 404
    from fastapi import HTTPException

    raise HTTPException(status_code=404, detail="Favicon not found")


# 健康检查端点（在 /api 之外）
@app.get("/health")
async def health_check_root():
    """健康检查（根路径）"""
    return {"status": "healthy", "service": "app2docker"}


# 也在 /api/health 提供
@app.get("/api/health")
async def health_check_api():
    """健康检查（API 路径）"""
    return {"status": "healthy", "service": "app2docker"}


@app.get("/{full_path:path}", response_class=HTMLResponse, include_in_schema=False)
async def serve_spa(full_path: str):
    """Vue Router history 模式：/onboarding、/login、/app/* 等回退到 index.html"""
    if full_path.startswith(_SPA_SKIP_PREFIXES):
        raise HTTPException(status_code=404, detail="Not Found")
    return _serve_spa_index()


_local_agent_task = None


# 启动事件
@app.on_event("startup")
async def startup_event():
    """应用启动时执行"""
    import asyncio
    from backend.config import ensure_config_exists, load_config
    from backend.scheduler import start_scheduler
    from backend.agent_host_manager import AgentHostManager
    from backend import local_agent

    # 确保配置文件存在
    ensure_config_exists()

    # 确保必要的目录存在
    ensure_dirs()

    # 初始化数据库（包括迁移）
    from backend.database import init_db

    init_db()
    from backend.pipeline_signing import initialize as initialize_pipeline_credentials
    await asyncio.to_thread(initialize_pipeline_credentials)

    # 启动操作日志自动清理（默认保留 90 天）
    from backend.handlers import OperationLogger

    OperationLogger()

    # 导出 + 构建类任务恢复（不依赖 Agent WebSocket），在调度器启动前执行
    from backend.handlers import (
        recover_non_deploy_tasks_after_restart,
        recover_deploy_tasks_after_restart,
    )

    await recover_non_deploy_tasks_after_restart()

    # 启动流水线调度器
    start_scheduler()

    global _local_agent_task
    server = load_config().get("server", {})
    _local_agent_task = local_agent.start(AgentHostManager(), os.getenv("APP_PORT", server.get("port", 8000)))

    # 无论本地 Agent 是否连接成功，都在后台执行部署任务恢复
    asyncio.create_task(_background_recover_deploy_tasks())

    print("\n" + "=" * 60)
    print("🚀 App2Docker 服务已启动")
    print("=" * 60)
    print("📍 后端 API: http://localhost:8000")
    print("📍 API 文档: http://localhost:8000/docs")
    print("📍 前端开发: http://localhost:3000 (需单独启动)")
    print("")
    print("📁 目录结构:")
    print("  ├── 上传: data/uploads/")
    print("  ├── 构建: data/docker_build/")
    print("  ├── 导出: data/exports/")
    print("  ├── 内置模板: templates/jar, templates/nodejs (只读)")
    print("  └── 用户模板: data/templates/jar, data/templates/nodejs (可读写)")
    print("")
    print("⚙️  配置文件: data/config.yml")
    print("⏰ 流水线调度器: 已启动")
    print("=" * 60)


async def _background_recover_deploy_tasks() -> None:
    """后台执行部署任务恢复，不阻塞主程序启动。

    先等待本地 Agent WebSocket 连接建立（最多 30 秒），
    再执行部署任务恢复检查。
    """
    import asyncio
    from backend.handlers import recover_deploy_tasks_after_restart
    from backend.websocket_handler import active_connections

    # 等待本地 Agent WebSocket 连接建立（最多 30 秒）
    max_wait = 30
    interval = 2
    waited = 0
    while waited < max_wait and not active_connections:
        print(f"⏳ 等待 Agent WebSocket 连接建立… ({waited}s/{max_wait}s)")
        await asyncio.sleep(interval)
        waited += interval

    if active_connections:
        print(f"✅ Agent WebSocket 已就绪（{len(active_connections)} 个连接），开始部署任务恢复")
    else:
        print(f"⚠️ 等待 {max_wait}s 后 Agent WebSocket 仍未连接，仍然尝试恢复部署任务")

    try:
        await recover_deploy_tasks_after_restart()
    except Exception as recover_err:
        print(f"⚠️ 部署任务重启恢复失败: {recover_err}")
        import traceback
        traceback.print_exc()


# 关闭事件
@app.on_event("shutdown")
async def shutdown_event():
    """应用关闭时执行"""
    import asyncio
    from contextlib import suppress
    from backend.scheduler import stop_scheduler

    if _local_agent_task:
        _local_agent_task.cancel()
        with suppress(asyncio.CancelledError):
            await _local_agent_task

    # 停止流水线调度器
    stop_scheduler()

    print("\n👋 服务已停止")


# 命令行启动入口
if __name__ == "__main__":
    import uvicorn
    from backend.config import load_config

    # 从配置文件或环境变量读取端口
    config = load_config()
    server_config = config.get("server", {})
    host = os.getenv("APP_HOST", server_config.get("host", "0.0.0.0"))
    port = int(os.getenv("APP_PORT", server_config.get("port", 8000)))

    print(f"🌐 服务监听: {host}:{port}")

    uvicorn.run(
        "backend.app:app",
        host=host,
        port=port,
        reload=False,
        log_level="info",
    )
