# backend/route_definitions.py
"""FastAPI 路由定义"""
import os
import shutil
import tempfile
import asyncio
import base64
from collections import Counter
from datetime import date as CalendarDate, datetime as Timestamp, timedelta as Duration
from typing import Any, Dict, Optional, List
from fastapi import (
    APIRouter,
    File,
    UploadFile,
    Form,
    Query,
    HTTPException,
    Request,
    Response,
    Body,
    WebSocket,
)
from fastapi.responses import (
    JSONResponse,
    PlainTextResponse,
    FileResponse,
    StreamingResponse,
)
from pydantic import BaseModel

from backend.handlers import (
    BuildManager,
    BuildTaskManager,
    ExportTaskManager,
    OperationLogger,
    generate_image_name,
    get_all_templates,
    get_template_path,
    BUILTIN_TEMPLATES_DIR,
    USER_TEMPLATES_DIR,
    EXPORT_DIR,
    BUILD_DIR,
    PENDING_SOURCE_DIR,
    get_source_archive_path,
    cleanup_source_archive,
    natural_sort_key,
    docker_builder,
    DOCKER_AVAILABLE,
    parse_dockerfile_services,
    validate_and_clean_image_name,
)
from backend.stats_cache import StatsCacheManager
from backend import ci_runner, ci_routes, ci_trace, docker_inventory
from backend.dashboard_cache import dashboard_cache
from backend.resource_package_manager import ResourcePackageManager
from backend.host_manager import HostManager
from backend.agent_host_manager import AgentHostManager
from backend.websocket_handler import handle_agent_websocket, active_connections
from backend.agent_secret_manager import AgentSecretManager
from backend.deploy_task_manager import DeployTaskManager
from backend.project_types import get_project_types
from backend.version import check_gitee_update, get_version
from backend.config import (
    load_config,
    get_active_registry,
    get_registry_by_name,
    get_all_registries,
    get_git_config,
    save_git_config,
)
from backend.utils import get_safe_filename
from backend.webhook_trigger import (
    build_webhook_dedupe_key,
    get_webhook_event,
    get_branch_mapping_value,
    is_build_webhook_event,
    matches_any_branch_rule,
    resolve_branch_tags,
    resolve_pipeline_webhook_branch,
)
from backend.auth import (
    SECRET_KEY,
    TOKEN_EXPIRE_HOURS,
    authenticate,
    clear_auth_cookie,
    create_token,
    extract_jwt_token_from_request,
    hash_password,
    set_auth_cookie,
    verify_auth_from_request,
)
from backend.app_key_manager import (
    generate_app_key,
    validate_app_key,
    get_user_app_keys,
    delete_app_key,
    toggle_app_key,
)
from backend.team_permissions import (
    get_user_id_by_username,
    require_team_admin,
    require_team_member,
)
from backend.team_scope import (
    export_task_visible_to_user,
    get_effective_team_id_for_task,
    require_export_task_in_team,
    require_migration_task_in_team,
    require_host_in_team,
    require_resource_package_in_team,
    require_task_in_team,
    resolve_team_scope,
    resolve_team_scope_for_existing_resource,
    resolve_team_scope_from_request,
    resolve_team_scope_from_request_with_fallback,
    task_belongs_to_team,
    task_visible_to_user,
)
import jwt


def _usernames_by_id(user_ids):
    ids = [uid for uid in set(user_ids or []) if uid]
    if not ids:
        return {}
    from backend.database import get_db_session
    from backend.models import User

    db = get_db_session()
    try:
        return {
            row.user_id: row.username
            for row in db.query(User.user_id, User.username)
            .filter(User.user_id.in_(ids))
            .all()
        }
    finally:
        db.close()


def get_current_username(request: Request) -> str:
    """从请求中获取当前用户名（兼容旧代码，返回unknown而不是抛出异常）"""
    try:
        if request.headers.get("x-app2docker-credential-id"):
            from backend.cli_credential_manager import verify_signed_request

            return verify_signed_request(request)["username"]

        auth_header = request.headers.get("authorization", "") or ""
        if auth_header.lower().startswith("basic "):
            decoded = base64.b64decode(
                auth_header[6:].strip(), validate=True
            ).decode("utf-8")
            username, password = decoded.split(":", 1)
            result = authenticate(username, password)
            if result.get("success") and not result.get("require_password_change"):
                return result.get("username", "unknown")
            return "unknown"

        api_key = request.headers.get("x-api-key", "").strip()
        if api_key:
            api_key_result = validate_app_key(api_key)
            if api_key_result and api_key_result.get("username"):
                return api_key_result["username"]

        result = verify_auth_from_request(request)
        if result.get("valid"):
            username = result.get("username")
            if username:
                return username
            print(f"⚠️ Token 有效但用户名为空")
            return "unknown"

        error_msg = result.get("error", "unknown error")
        token_preview = extract_jwt_token_from_request(request)
        if token_preview:
            print(
                f"⚠️ Token 验证失败: {error_msg}, token 前10个字符: {token_preview[:10] if len(token_preview) > 10 else token_preview}"
            )
        return "unknown"
    except jwt.ExpiredSignatureError:
        # Token 已过期
        return "unknown"
    except jwt.InvalidTokenError:
        # Token 无效
        return "unknown"
    except Exception as e:
        # 其他异常，记录但不影响功能
        print(f"⚠️ 获取用户名异常: {type(e).__name__}: {e}")
        import traceback

        traceback.print_exc()

    return "unknown"


def require_auth(request: Request) -> str:
    """要求认证，获取当前用户名，token过期时抛出401异常"""
    try:
        from backend.cli_credential_manager import CURRENT_CLI_CREDENTIAL_ID

        CURRENT_CLI_CREDENTIAL_ID.set(None)
        if request.headers.get("x-app2docker-credential-id"):
            from backend.cli_credential_manager import verify_signed_request

            try:
                # A handler and its permission helper can require authentication
                # on the same request. Consume the nonce once per ASGI scope;
                # a new HTTP request still verifies and rejects replay normally.
                identity = request.scope.get('app2docker.cli_identity')
                if identity is None:
                    identity = verify_signed_request(request)
                    request.scope['app2docker.cli_identity'] = identity
                CURRENT_CLI_CREDENTIAL_ID.set(identity['credential_id'])
                return identity["username"]
            except ValueError as exc:
                raise HTTPException(status_code=401, detail=str(exc)) from exc

        auth_header = request.headers.get("authorization", "") or ""
        if auth_header.lower().startswith("basic "):
            try:
                decoded = base64.b64decode(
                    auth_header[6:].strip(), validate=True
                ).decode("utf-8")
                username, password = decoded.split(":", 1)
            except (ValueError, UnicodeDecodeError) as exc:
                raise HTTPException(status_code=401, detail="Basic 凭证格式无效") from exc
            result = authenticate(username, password)
            if result.get("success"):
                if result.get("require_password_change"):
                    raise HTTPException(status_code=403, detail="请先在平台修改初始密码")
                return result["username"]
            raise HTTPException(status_code=401, detail="用户名或密码错误")

        api_key = request.headers.get("x-api-key", "").strip()
        if api_key:
            api_key_result = validate_app_key(api_key)
            if api_key_result and api_key_result.get("username"):
                return api_key_result["username"]

        result = verify_auth_from_request(request)
        if result.get("valid"):
            username = result.get("username")
            if username:
                return username
            raise HTTPException(status_code=401, detail="Token无效")

        error_msg = result.get("error", "Token无效")
        if "过期" in error_msg or "expired" in error_msg.lower():
            raise HTTPException(status_code=401, detail="Token已过期，请重新登录")
        raise HTTPException(status_code=401, detail="Token无效，请重新登录")
    except HTTPException:
        raise
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token已过期，请重新登录")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token无效，请重新登录")
    except Exception as e:
        print(f"⚠️ 认证异常: {type(e).__name__}: {e}")
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=401, detail="认证失败，请重新登录")


from backend.template_parser import parse_template_variables
from backend.handlers import parse_dockerfile_services
from datetime import datetime, timedelta
import json

router = APIRouter()
BUILD_TASK_LOG_SHARE_TOKEN_TYPE = "build_task_log"
BUILD_TASK_LOG_SHARE_EXPIRE_DAYS = 7


# === Pydantic 模型 ===
class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    email: Optional[str] = None


class TemplateRequest(BaseModel):
    name: str
    content: str
    project_type: str = "jar"
    original_name: str = None  # 用于更新时的原始名称
    old_project_type: str = None  # 用于项目类型变更
    team_id: Optional[str] = None


class ParseComposeRequest(BaseModel):
    content: str


class DeleteTemplateRequest(BaseModel):
    name: str
    project_type: str = "jar"


class RegistryModel(BaseModel):
    name: str
    registry: str
    registry_prefix: str = ""
    username: str = ""
    password: str = ""
    active: bool = False


class SaveRegistriesRequest(BaseModel):
    registries: list[RegistryModel]


class RegistryCreateRequest(BaseModel):
    name: str
    registry: str
    registry_prefix: str = ""
    username: str = ""
    password: str = ""
    active: bool = False
    team_id: Optional[str] = None


class RegistryUpdateRequest(BaseModel):
    name: Optional[str] = None
    registry: Optional[str] = None
    registry_prefix: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    active: Optional[bool] = None


class MigrationTaskCreateRequest(BaseModel):
    task_name: str = ""
    source_registry: str = ""
    source_registry_name: str = ""
    source_username: str = ""
    source_password: str = ""
    source_image: str
    target_registry: str = ""
    target_registry_name: str = ""
    target_username: str = ""
    target_password: str = ""
    target_image: str
    schedule_cron: str = ""
    schedule_enabled: bool = False
    execute_now: bool = False
    team_id: Optional[str] = None


class MigrationTaskUpdateRequest(BaseModel):
    task_name: Optional[str] = None
    source_registry: Optional[str] = None
    source_registry_name: Optional[str] = None
    source_username: Optional[str] = None
    source_password: Optional[str] = None
    source_image: Optional[str] = None
    target_registry: Optional[str] = None
    target_registry_name: Optional[str] = None
    target_username: Optional[str] = None
    target_password: Optional[str] = None
    target_image: Optional[str] = None
    schedule_cron: Optional[str] = None
    schedule_enabled: Optional[bool] = None


class MigrationToggleScheduleRequest(BaseModel):
    enabled: Optional[bool] = None


class MigrationTestSourceImageRequest(BaseModel):
    source_registry_name: str
    source_image: str


class TeamApprovalCreateRequest(BaseModel):
    request_type: str
    payload: Dict[str, Any]
    title: str = ""
    team_id: Optional[str] = None


class TeamApprovalReviewRequest(BaseModel):
    review_note: str = ""


def _migration_schedule_requested(
    schedule_enabled: bool, schedule_cron: Optional[str]
) -> bool:
    return bool(schedule_enabled) or bool((schedule_cron or "").strip())


def _migration_schedule_payload_sets_timer(payload: dict) -> bool:
    return _migration_schedule_requested(
        payload.get("schedule_enabled") is True,
        payload.get("schedule_cron"),
    )


def _migration_schedule_payload_has_field(payload: dict) -> bool:
    return "schedule_enabled" in payload or "schedule_cron" in payload


def _registry_write_requires_approval(
    registry_name: str,
    team_id: str,
    user_id: str,
) -> bool:
    from backend.migration_manager import registry_write_requires_approval

    return registry_write_requires_approval(registry_name, team_id, user_id)


def _create_migration_approval_request(
    *,
    team_id: str,
    user_id: str,
    task_name: str,
    source_registry_name: str,
    source_image: str,
    target_registry_name: str,
    target_image: str,
    allow_overwrite: bool = False,
    existing_task_id: Optional[str] = None,
    schedule_cron: str = "",
    schedule_enabled: bool = False,
) -> dict:
    from backend.team_approval_manager import TeamApprovalManager

    manager = TeamApprovalManager()
    request_id = manager.create_request(
        team_id=team_id,
        request_type="image_migration",
        requested_by=user_id,
        title=task_name or f"镜像迁移：{source_image} -> {target_image}",
        payload={
            "source_registry_name": source_registry_name,
            "source_image": source_image,
            "target_registry_name": target_registry_name,
            "target_image": target_image,
            "allow_overwrite": allow_overwrite,
        },
    )
    approval_request = manager.get_request(request_id) or {"request_id": request_id}
    _bind_image_approval_task(
        approval_request,
        user_id=user_id,
        existing_task_id=existing_task_id,
        schedule_cron=schedule_cron,
        schedule_enabled=schedule_enabled,
    )
    return manager.get_request(request_id) or approval_request


def _bind_image_approval_task(
    approval_request: dict,
    *,
    user_id: str,
    existing_task_id: Optional[str] = None,
    schedule_cron: str = "",
    schedule_enabled: bool = False,
) -> Optional[str]:
    from backend.migration_manager import MigrationTaskManager, build_registry_image_ref
    from backend.team_approval_manager import TeamApprovalManager

    request_id = approval_request.get("request_id")
    payload = approval_request.get("payload") or {}
    if not request_id:
        return None
    source_image = build_registry_image_ref(
        payload["source_image"],
        payload["source_registry_name"],
        approval_request.get("team_id"),
        user_id,
    )
    target_image = build_registry_image_ref(
        payload["target_image"],
        payload["target_registry_name"],
        approval_request.get("team_id"),
        user_id,
    )
    manager = MigrationTaskManager()
    if existing_task_id:
        manager.bind_approval_request(existing_task_id, request_id)
        task_id = existing_task_id
    else:
        task_id = manager.create_task(
            task_name=approval_request.get("title") or payload.get("source_image") or "",
            source_image=source_image,
            target_image=target_image,
            source_registry_name=payload["source_registry_name"],
            target_registry_name=payload["target_registry_name"],
            schedule_cron=schedule_cron,
            schedule_enabled=schedule_enabled,
            team_id=approval_request.get("team_id"),
            created_by=user_id,
            approval_request_id=request_id,
            execute_now=False,
        )
    TeamApprovalManager().set_request_result(
        request_id,
        {
            "migration_task_id": task_id,
            "source_image": source_image,
            "target_image": target_image,
            "requested_source_image": payload.get("source_image"),
            "requested_target_image": payload.get("target_image"),
        },
    )
    return task_id


def _approval_required_response(approval_request: dict) -> JSONResponse:
    task = None
    task_id = (approval_request.get("result") or {}).get("migration_task_id")
    if task_id:
        try:
            from backend.migration_manager import MigrationTaskManager

            task = MigrationTaskManager().get_task(task_id)
        except Exception:
            task = None
    return JSONResponse(
        {
            "success": True,
            "approval_required": True,
            "message": "写入认证镜像仓库需要团队审核，已提交团队申请",
            "request": approval_request,
            "request_id": approval_request.get("request_id"),
            "task": task,
            "task_id": task_id,
        }
    )


@router.get("/public/version")
async def api_public_version():
    """当前应用版本（无需登录，供登录页等展示）。"""
    return JSONResponse({"success": True, "version": get_version()})


# === 认证相关 ===
@router.post("/login")
async def login(request: LoginRequest):
    """用户登录"""
    result = authenticate(request.username, request.password)
    if result.get("success"):
        # 记录登录日志
        OperationLogger.log(request.username, "login", {"ip": "unknown"})
        response = JSONResponse(result)
        set_auth_cookie(response, result["token"])
        return response
    raise HTTPException(status_code=401, detail=result.get("error", "用户名或密码错误"))


@router.post("/register")
async def register(request: RegisterRequest):
    """自助注册：写入数据库用户并发 JWT + Cookie。"""
    import uuid
    from backend.database import get_db_session
    from backend.models import User, UserRole, Role

    username = request.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail="用户名不能为空")
    if len(request.password) < 6:
        raise HTTPException(status_code=400, detail="密码长度至少6位")

    db = get_db_session()
    try:
        existing_user = db.query(User).filter(User.username == username).first()
        if existing_user:
            raise HTTPException(status_code=400, detail="用户名已存在")

        email_val = (request.email or "").strip() or None

        new_user = User(
            user_id=str(uuid.uuid4()),
            username=username,
            password_hash=hash_password(request.password),
            email=email_val,
            enabled=True,
        )
        db.add(new_user)
        db.commit()

        role = db.query(Role).filter(Role.name == "user").first()
        if role:
            db.add(UserRole(user_id=new_user.user_id, role_id=role.role_id))
            db.commit()

        token = create_token(new_user.username, user_id=new_user.user_id)
        payload = {
            "success": True,
            "token": token,
            "username": new_user.username,
            "expires_in": TOKEN_EXPIRE_HOURS * 3600,
            "require_password_change": False,
        }
        response = JSONResponse(payload)
        set_auth_cookie(response, token)
        return response
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"注册失败: {str(e)}")
    finally:
        db.close()


@router.post("/logout")
async def logout(request: Request):
    """用户登出（清除 Cookie；若请求带有效凭证则记日志）"""
    auth_info = verify_auth_from_request(request)
    if auth_info.get("valid") and auth_info.get("username"):
        OperationLogger.log(auth_info["username"], "logout", {})
    response = JSONResponse({"success": True, "message": "已登出"})
    clear_auth_cookie(response)
    return response


@router.get("/auth/me")
async def auth_me(request: Request):
    """当前登录用户（支持 Cookie 与 Bearer 双模式，供前端 fetchMe）。"""
    from backend.auth import check_role
    from backend.database import get_db_session
    from backend.models import User

    username = require_auth(request)
    db = get_db_session()
    try:
        if not db.query(User).filter(User.username == username).first():
            raise HTTPException(status_code=401, detail="用户不存在，请重新登录")
    finally:
        db.close()
    return JSONResponse(
        {
            "username": username,
            "is_global_admin": check_role(username, "admin"),
        }
    )


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class CreateAppKeyRequest(BaseModel):
    name: str
    expires_at: Optional[str] = None


class CreateCliCredentialRequest(BaseModel):
    name: str
    public_key: str
    expires_at: Optional[str] = None


@router.post("/change-password")
async def change_password(request: ChangePasswordRequest, http_request: Request):
    """修改密码"""
    try:
        from backend.auth import verify_password, hash_password, get_user_from_db
        from backend.database import get_db_session
        from backend.models import User

        # 获取当前用户
        username = require_auth(http_request)

        # 从数据库获取用户
        db = get_db_session()
        try:
            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=400, detail="用户不存在")

            # 验证旧密码
            if not verify_password(request.old_password, user.password_hash):
                raise HTTPException(status_code=400, detail="旧密码错误")

            # 验证新密码长度
            if len(request.new_password) < 6:
                raise HTTPException(status_code=400, detail="新密码长度至少6位")

            # 更新密码
            user.password_hash = hash_password(request.new_password)
            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "change_password", {"username": username})

            return JSONResponse({"success": True, "message": "密码修改成功"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"修改密码失败: {str(e)}")


@router.get("/user/api-keys")
@router.get("/user/app-keys", include_in_schema=False)
async def get_my_app_keys(request: Request):
    """获取当前用户的 API Key 列表。"""
    try:
        from backend.database import get_db_session
        from backend.models import User

        username = require_auth(request)
        db = get_db_session()
        try:
            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")
            keys = get_user_app_keys(user.user_id)
            return JSONResponse({"success": True, "api_keys": keys})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取 API Key 失败: {str(e)}")


@router.post("/user/api-keys")
@router.post("/user/app-keys", include_in_schema=False)
async def create_my_app_key(request: CreateAppKeyRequest, http_request: Request):
    """创建当前用户的 API Key。"""
    try:
        from backend.database import get_db_session
        from backend.models import User
        username = require_auth(http_request)
        db = get_db_session()
        try:
            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")

            created = generate_app_key(
                user_id=user.user_id,
                name=request.name,
                expires_at=_parse_optional_expiry(request.expires_at),
            )
            OperationLogger.log(username, "create_app_key", {"name": request.name})
            return JSONResponse(
                {
                    "success": True,
                    **created,
                    "api_key": created.get("api_key"),
                }
            )
        finally:
            db.close()
    except ValueError:
        raise HTTPException(status_code=400, detail="expires_at 格式无效")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建 API Key 失败: {str(e)}")


@router.delete("/user/api-keys/{key_id}")
@router.delete("/user/app-keys/{key_id}", include_in_schema=False)
async def delete_my_app_key(key_id: str, request: Request):
    """删除当前用户的 API Key。"""
    try:
        from backend.database import get_db_session
        from backend.models import User

        username = require_auth(request)
        db = get_db_session()
        try:
            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")

            deleted = delete_app_key(key_id=key_id, user_id=user.user_id)
            if not deleted:
                raise HTTPException(status_code=404, detail="API Key 不存在")

            OperationLogger.log(username, "delete_app_key", {"key_id": key_id})
            return JSONResponse({"success": True, "message": "API Key 已删除"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除 API Key 失败: {str(e)}")


@router.put("/user/api-keys/{key_id}/toggle")
@router.put("/user/app-keys/{key_id}/toggle", include_in_schema=False)
async def toggle_my_app_key(key_id: str, request: Request):
    """启用/禁用当前用户的 API Key。"""
    try:
        from backend.database import get_db_session
        from backend.models import User

        username = require_auth(request)
        db = get_db_session()
        try:
            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")

            enabled = toggle_app_key(key_id=key_id, user_id=user.user_id)
            if enabled is None:
                raise HTTPException(status_code=404, detail="API Key 不存在")

            OperationLogger.log(
                username,
                "toggle_app_key",
                {"key_id": key_id, "enabled": enabled},
            )
            return JSONResponse(
                {"success": True, "enabled": enabled, "message": f"API Key 已{'启用' if enabled else '禁用'}"}
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"切换 API Key 状态失败: {str(e)}")


def _parse_optional_expiry(value: Optional[str]):
    if not value:
        return None
    from datetime import datetime

    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


@router.get("/user/cli-credentials")
async def get_my_cli_credentials(request: Request):
    from backend.cli_credential_manager import list_credentials
    from backend.database import get_db_session
    from backend.models import User

    username = require_auth(request)
    db = get_db_session()
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        return JSONResponse(
            {"success": True, "credentials": list_credentials(user.user_id)}
        )
    finally:
        db.close()


@router.post("/user/cli-credentials")
async def create_my_cli_credential(
    request: CreateCliCredentialRequest, http_request: Request
):
    from backend.cli_credential_manager import create_credential
    from backend.database import get_db_session
    from backend.models import User

    username = require_auth(http_request)
    db = get_db_session()
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        credential = create_credential(
            user.user_id,
            request.name,
            request.public_key,
            expires_at=_parse_optional_expiry(request.expires_at),
        )
        OperationLogger.log(
            username,
            "create_cli_credential",
            {
                "credential_id": credential["credential_id"],
                "fingerprint": credential["fingerprint"],
            },
        )
        return JSONResponse({"success": True, "credential": credential})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        db.close()


@router.put("/user/cli-credentials/{credential_id}/toggle")
async def toggle_my_cli_credential(credential_id: str, request: Request):
    from backend.cli_credential_manager import toggle_credential
    from backend.database import get_db_session

    username = require_auth(request)
    db = get_db_session()
    try:
        user_id = get_user_id_by_username(db, username)
    finally:
        db.close()
    enabled = toggle_credential(user_id, credential_id)
    if enabled is None:
        raise HTTPException(status_code=404, detail="CLI 凭证不存在")
    OperationLogger.log(
        username,
        "toggle_cli_credential",
        {"credential_id": credential_id, "enabled": enabled},
    )
    return JSONResponse({"success": True, "enabled": enabled})


@router.delete("/user/cli-credentials/{credential_id}")
async def delete_my_cli_credential(credential_id: str, request: Request):
    from backend.cli_credential_manager import delete_credential
    from backend.database import get_db_session

    username = require_auth(request)
    db = get_db_session()
    try:
        user_id = get_user_id_by_username(db, username)
    finally:
        db.close()
    if not delete_credential(user_id, credential_id):
        raise HTTPException(status_code=404, detail="CLI 凭证不存在")
    OperationLogger.log(
        username, "delete_cli_credential", {"credential_id": credential_id}
    )
    return JSONResponse({"success": True, "message": "CLI 凭证已删除"})


# === 用户管理 API ===
@router.get("/users")
async def get_users(
    request: Request,
    page: int = Query(1, ge=1, description="页码，从1开始"),
    page_size: int = Query(10, ge=1, le=1000, description="每页数量"),
):
    """获取用户列表（需要管理员权限，支持分页）"""
    try:
        from backend.auth import check_role
        from backend.database import get_db_session
        from backend.models import User, UserRole, Role

        username = require_auth(request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            query = db.query(User)
            total = query.count()
            offset = (page - 1) * page_size
            users = (
                query.order_by(User.created_at.desc())
                .offset(offset)
                .limit(page_size)
                .all()
            )
            result = []
            for user in users:
                # 获取用户角色
                user_roles = (
                    db.query(UserRole)
                    .join(Role)
                    .filter(UserRole.user_id == user.user_id)
                    .all()
                )
                roles = [ur.role.name for ur in user_roles]

                result.append(
                    {
                        "user_id": user.user_id,
                        "username": user.username,
                        "email": user.email or "",
                        "enabled": user.enabled,
                        "roles": roles,
                        "created_at": (
                            user.created_at.isoformat() if user.created_at else None
                        ),
                        "updated_at": (
                            user.updated_at.isoformat() if user.updated_at else None
                        ),
                    }
                )

            total_pages = (total + page_size - 1) // page_size if total > 0 else 0

            return JSONResponse(
                {
                    "users": result,
                    "total": total,
                    "page": page,
                    "page_size": page_size,
                    "total_pages": total_pages,
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取用户列表失败: {str(e)}")


class CreateUserRequest(BaseModel):
    username: str
    password: str
    email: Optional[str] = None
    roles: List[str] = []


@router.post("/users")
async def create_user(request: CreateUserRequest, http_request: Request):
    """创建用户（需要管理员权限）"""
    try:
        from backend.auth import check_role, hash_password
        from backend.database import get_db_session
        from backend.models import User, UserRole, Role

        username = require_auth(http_request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            # 检查用户名是否已存在
            existing_user = (
                db.query(User).filter(User.username == request.username).first()
            )
            if existing_user:
                raise HTTPException(status_code=400, detail="用户名已存在")

            # 验证密码长度
            if len(request.password) < 6:
                raise HTTPException(status_code=400, detail="密码长度至少6位")

            # 创建用户
            import uuid

            new_user = User(
                user_id=str(uuid.uuid4()),
                username=request.username,
                password_hash=hash_password(request.password),
                email=request.email,
                enabled=True,
            )
            db.add(new_user)
            db.commit()

            # 分配角色：如果没有指定角色，默认分配 "user" 角色
            roles_to_assign = request.roles if request.roles else ["user"]
            for role_name in roles_to_assign:
                role = db.query(Role).filter(Role.name == role_name).first()
                if role:
                    user_role = UserRole(user_id=new_user.user_id, role_id=role.role_id)
                    db.add(user_role)
            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "create_user", {"username": request.username})

            return JSONResponse(
                {
                    "success": True,
                    "message": "用户创建成功",
                    "user_id": new_user.user_id,
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建用户失败: {str(e)}")


class UpdateUserRequest(BaseModel):
    email: Optional[str] = None
    enabled: Optional[bool] = None
    roles: Optional[List[str]] = None


@router.put("/users/{user_id}")
async def update_user(user_id: str, request: UpdateUserRequest, http_request: Request):
    """更新用户（需要管理员权限）"""
    try:
        from backend.auth import check_role
        from backend.database import get_db_session
        from backend.models import User, UserRole, Role

        username = require_auth(http_request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")

            # 更新用户信息
            if request.email is not None:
                user.email = request.email
            if request.enabled is not None:
                user.enabled = request.enabled

            # 更新角色
            if request.roles is not None:
                # 删除现有角色
                db.query(UserRole).filter(UserRole.user_id == user.user_id).delete()

                # 添加新角色：如果角色列表为空，默认分配 "user" 角色
                roles_to_assign = request.roles if request.roles else ["user"]
                for role_name in roles_to_assign:
                    role = db.query(Role).filter(Role.name == role_name).first()
                    if role:
                        user_role = UserRole(user_id=user.user_id, role_id=role.role_id)
                        db.add(user_role)

            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "update_user", {"user_id": user_id})

            return JSONResponse({"success": True, "message": "用户更新成功"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新用户失败: {str(e)}")


@router.delete("/users/{user_id}")
async def delete_user(user_id: str, request: Request):
    """删除用户（需要管理员权限）"""
    try:
        from backend.auth import check_role
        from backend.database import get_db_session
        from backend.models import User

        username = require_auth(request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")

            # 不能删除自己
            if user.username == username:
                raise HTTPException(status_code=400, detail="不能删除当前登录用户")

            # 删除用户（级联删除会删除关联的角色）
            db.delete(user)
            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "delete_user", {"user_id": user_id})

            return JSONResponse({"success": True, "message": "用户删除成功"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"删除用户失败: {str(e)}")


class ChangeUserPasswordRequest(BaseModel):
    new_password: str


@router.put("/users/{user_id}/password")
async def change_user_password(
    user_id: str, request: ChangeUserPasswordRequest, http_request: Request
):
    """修改用户密码（需要管理员权限）"""
    try:
        from backend.auth import check_role, hash_password
        from backend.database import get_db_session
        from backend.models import User

        username = require_auth(http_request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")

            # 不能修改超级管理员（admin）的密码
            if user.username == "admin":
                raise HTTPException(status_code=400, detail="不能修改超级管理员的密码")

            # 验证新密码长度
            if len(request.new_password) < 6:
                raise HTTPException(status_code=400, detail="新密码长度至少6位")

            # 更新密码
            user.password_hash = hash_password(request.new_password)
            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "change_user_password", {"user_id": user_id})

            return JSONResponse({"success": True, "message": "密码修改成功"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"修改密码失败: {str(e)}")


class ToggleEnableRequest(BaseModel):
    enabled: bool


@router.put("/users/{user_id}/enable")
async def toggle_user_enable(
    user_id: str, request: ToggleEnableRequest, http_request: Request
):
    """启用/禁用用户（需要管理员权限）"""
    try:
        from backend.auth import check_role
        from backend.database import get_db_session
        from backend.models import User

        username = require_auth(http_request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            if not user:
                raise HTTPException(status_code=404, detail="用户不存在")

            # 不能修改超级管理员（admin）的状态
            if user.username == "admin":
                raise HTTPException(status_code=400, detail="不能修改超级管理员的状态")

            # 不能禁用自己
            if user.username == username and not request.enabled:
                raise HTTPException(status_code=400, detail="不能禁用当前登录用户")

            # 更新状态
            user.enabled = request.enabled
            db.commit()

            # 记录操作日志
            OperationLogger.log(
                username,
                "toggle_user_enable",
                {"user_id": user_id, "enabled": request.enabled},
            )

            return JSONResponse(
                {
                    "success": True,
                    "message": f"用户已{'启用' if request.enabled else '禁用'}",
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"操作失败: {str(e)}")


def _require_admin(request: Request) -> str:
    from backend.auth import check_role

    username = require_auth(request)
    if not check_role(username, "admin"):
        raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")
    return username


@router.get("/users/{user_id}/api-keys")
@router.get("/users/{user_id}/app-keys", include_in_schema=False)
async def admin_get_user_app_keys(user_id: str, request: Request):
    """管理员：获取指定用户的 API Key 列表。"""
    try:
        from backend.database import get_db_session
        from backend.models import User

        admin_username = _require_admin(request)
        db = get_db_session()
        try:
            target = db.query(User).filter(User.user_id == user_id).first()
            if not target:
                raise HTTPException(status_code=404, detail="用户不存在")
            keys = get_user_app_keys(user_id)
            OperationLogger.log(
                admin_username,
                "admin_list_user_app_keys",
                {"target_user_id": user_id, "target_username": target.username},
            )
            return JSONResponse({"success": True, "api_keys": keys})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取 API Key 失败: {str(e)}")


@router.post("/users/{user_id}/api-keys")
@router.post("/users/{user_id}/app-keys", include_in_schema=False)
async def admin_create_user_app_key(
    user_id: str, request: CreateAppKeyRequest, http_request: Request
):
    """管理员：为指定用户创建 API Key。"""
    try:
        from backend.database import get_db_session
        from backend.models import User
        admin_username = _require_admin(http_request)
        db = get_db_session()
        try:
            target = db.query(User).filter(User.user_id == user_id).first()
            if not target:
                raise HTTPException(status_code=404, detail="用户不存在")

            created = generate_app_key(
                user_id=user_id,
                name=request.name,
                expires_at=_parse_optional_expiry(request.expires_at),
            )
            OperationLogger.log(
                admin_username,
                "admin_create_user_app_key",
                {
                    "target_user_id": user_id,
                    "target_username": target.username,
                    "name": request.name,
                },
            )
            return JSONResponse({"success": True, **created})
        finally:
            db.close()
    except ValueError:
        raise HTTPException(status_code=400, detail="expires_at 格式无效")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建 API Key 失败: {str(e)}")


@router.delete("/users/{user_id}/api-keys/{key_id}")
@router.delete("/users/{user_id}/app-keys/{key_id}", include_in_schema=False)
async def admin_delete_user_app_key(
    user_id: str, key_id: str, request: Request
):
    """管理员：删除指定用户的 API Key。"""
    try:
        from backend.database import get_db_session
        from backend.models import User

        admin_username = _require_admin(request)
        db = get_db_session()
        try:
            target = db.query(User).filter(User.user_id == user_id).first()
            if not target:
                raise HTTPException(status_code=404, detail="用户不存在")

            deleted = delete_app_key(key_id=key_id, user_id=user_id)
            if not deleted:
                raise HTTPException(status_code=404, detail="API Key 不存在")

            OperationLogger.log(
                admin_username,
                "admin_delete_user_app_key",
                {
                    "target_user_id": user_id,
                    "target_username": target.username,
                    "key_id": key_id,
                },
            )
            return JSONResponse({"success": True, "message": "API Key 已删除"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除 API Key 失败: {str(e)}")


@router.put("/users/{user_id}/api-keys/{key_id}/toggle")
@router.put("/users/{user_id}/app-keys/{key_id}/toggle", include_in_schema=False)
async def admin_toggle_user_app_key_user(
    user_id: str, key_id: str, request: Request
):
    """管理员：启用/禁用指定用户的 API Key。"""
    try:
        from backend.database import get_db_session
        from backend.models import User

        admin_username = _require_admin(request)
        db = get_db_session()
        try:
            target = db.query(User).filter(User.user_id == user_id).first()
            if not target:
                raise HTTPException(status_code=404, detail="用户不存在")

            enabled = toggle_app_key(key_id=key_id, user_id=user_id)
            if enabled is None:
                raise HTTPException(status_code=404, detail="API Key 不存在")

            OperationLogger.log(
                admin_username,
                "admin_toggle_user_app_key",
                {
                    "target_user_id": user_id,
                    "target_username": target.username,
                    "key_id": key_id,
                    "enabled": enabled,
                },
            )
            return JSONResponse(
                {
                    "success": True,
                    "enabled": enabled,
                    "message": f"API Key 已{'启用' if enabled else '禁用'}",
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"切换 API Key 状态失败: {str(e)}")


@router.get("/roles")
async def get_roles(request: Request):
    """获取角色列表（包含权限信息）"""
    try:
        from backend.database import get_db_session
        from backend.models import Role, RolePermission, Permission

        require_auth(request)  # 需要登录

        db = get_db_session()
        try:
            roles = db.query(Role).all()
            result = []
            for role in roles:
                # 获取角色的权限
                role_permissions = (
                    db.query(RolePermission)
                    .filter(RolePermission.role_id == role.role_id)
                    .all()
                )
                permission_ids = [rp.permission_id for rp in role_permissions]

                permissions = (
                    db.query(Permission)
                    .filter(Permission.permission_id.in_(permission_ids))
                    .all()
                    if permission_ids
                    else []
                )

                result.append(
                    {
                        "role_id": role.role_id,
                        "name": role.name,
                        "description": role.description or "",
                        "permissions": [perm.code for perm in permissions],
                    }
                )

            return JSONResponse({"roles": result})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取角色列表失败: {str(e)}")


class CreateRoleRequest(BaseModel):
    name: str
    description: Optional[str] = None
    permissions: List[str] = []


@router.post("/roles")
async def create_role(request: CreateRoleRequest, http_request: Request):
    """创建角色（需要管理员权限）"""
    try:
        from backend.auth import check_role
        from backend.database import get_db_session
        from backend.models import Role, RolePermission, Permission
        import uuid

        username = require_auth(http_request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            # 检查角色名是否已存在
            existing_role = db.query(Role).filter(Role.name == request.name).first()
            if existing_role:
                raise HTTPException(status_code=400, detail="角色名已存在")

            # 创建角色
            new_role = Role(
                role_id=str(uuid.uuid4()),
                name=request.name,
                description=request.description or "",
            )
            db.add(new_role)
            db.commit()

            # 分配权限
            if request.permissions:
                for permission_code in request.permissions:
                    permission = (
                        db.query(Permission)
                        .filter(Permission.code == permission_code)
                        .first()
                    )
                    if permission:
                        role_permission = RolePermission(
                            role_id=new_role.role_id,
                            permission_id=permission.permission_id,
                        )
                        db.add(role_permission)
                db.commit()

            # 记录操作日志
            OperationLogger.log(username, "create_role", {"role_name": request.name})

            return JSONResponse(
                {
                    "success": True,
                    "message": "角色创建成功",
                    "role_id": new_role.role_id,
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建角色失败: {str(e)}")


class UpdateRoleRequest(BaseModel):
    description: Optional[str] = None
    permissions: Optional[List[str]] = None


@router.put("/roles/{role_id}")
async def update_role(role_id: str, request: UpdateRoleRequest, http_request: Request):
    """更新角色（需要管理员权限）"""
    try:
        from backend.auth import check_role
        from backend.database import get_db_session
        from backend.models import Role, RolePermission, Permission

        username = require_auth(http_request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            role = db.query(Role).filter(Role.role_id == role_id).first()
            if not role:
                raise HTTPException(status_code=404, detail="角色不存在")

            # 系统默认角色可以更新描述和权限，但不能修改名称
            # 这里允许更新，只是在前端限制名称字段

            # 更新角色描述
            if request.description is not None:
                role.description = request.description

            # 更新权限
            if request.permissions is not None:
                # 删除现有权限
                db.query(RolePermission).filter(
                    RolePermission.role_id == role_id
                ).delete()

                # 添加新权限
                for permission_code in request.permissions:
                    permission = (
                        db.query(Permission)
                        .filter(Permission.code == permission_code)
                        .first()
                    )
                    if permission:
                        role_permission = RolePermission(
                            role_id=role_id, permission_id=permission.permission_id
                        )
                        db.add(role_permission)

            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "update_role", {"role_id": role_id})

            return JSONResponse({"success": True, "message": "角色更新成功"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新角色失败: {str(e)}")


@router.delete("/roles/{role_id}")
async def delete_role(role_id: str, request: Request):
    """删除角色（需要管理员权限）"""
    try:
        from backend.auth import check_role
        from backend.database import get_db_session
        from backend.models import Role, UserRole

        username = require_auth(request)

        # 检查是否为管理员
        if not check_role(username, "admin"):
            raise HTTPException(status_code=403, detail="权限不足：需要管理员权限")

        db = get_db_session()
        try:
            role = db.query(Role).filter(Role.role_id == role_id).first()
            if not role:
                raise HTTPException(status_code=404, detail="角色不存在")

            # 不能删除默认角色
            if role.name in ["admin", "user", "readonly"]:
                raise HTTPException(status_code=400, detail="不能删除系统默认角色")

            # 检查是否有用户使用此角色
            user_roles = db.query(UserRole).filter(UserRole.role_id == role_id).count()
            if user_roles > 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"无法删除：仍有 {user_roles} 个用户使用此角色",
                )

            # 删除角色（级联删除会删除关联的权限）
            db.delete(role)
            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "delete_role", {"role_id": role_id})

            return JSONResponse({"success": True, "message": "角色删除成功"})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"删除角色失败: {str(e)}")


@router.get("/permissions")
async def get_permissions(request: Request):
    """获取权限列表"""
    try:
        from backend.database import get_db_session
        from backend.models import Permission

        require_auth(request)  # 需要登录

        db = get_db_session()
        try:
            permissions = db.query(Permission).all()
            result = [
                {
                    "permission_id": perm.permission_id,
                    "code": perm.code,
                    "name": perm.name,
                    "category": perm.category or "menu",
                    "description": perm.description or "",
                }
                for perm in permissions
            ]

            return JSONResponse({"permissions": result})
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取权限列表失败: {str(e)}")


@router.get("/user/permissions")
async def get_current_user_permissions(request: Request):
    """获取当前用户的权限列表"""
    try:
        from backend.auth import get_user_permissions

        username = require_auth(request)
        permissions = get_user_permissions(username)

        return JSONResponse({"permissions": list(permissions)})
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取用户权限失败: {str(e)}")


def _log_details(value):
    """Omit secret-bearing fields from historical entries as well as new ones."""
    import re

    if isinstance(value, dict):
        return {key: ("***" if re.search(
            r"password|token|secret|authorization|private.?key|api.?key|cookie|passphrase|join.?code|webhook.?url",
            key, re.I) else _log_details(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [_log_details(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)(https?://)[^/\s]+@", r"\1***@", value)
        return re.sub(r"(?i)(bearer |[?&](?:token|secret|code|api_key)=)[^&\s]+", r"\1***", value)
    return value


@router.get("/operation-logs")
async def get_operation_logs(
    request: Request,
    page: int = Query(1, ge=1, description="页码，从1开始"),
    page_size: int = Query(10, ge=1, le=1000, description="每页数量"),
    username: Optional[str] = Query(None, description="过滤用户名"),
    operation: Optional[str] = Query(None, description="过滤操作类型"),
    auth_events: bool = Query(False, description="仅系统管理员可查看登录和登出"),
    system_events: bool = Query(False, description="仅系统管理员可查看未归属团队的其他操作，与 auth_events 互斥"),
    start_date: Optional[CalendarDate] = Query(None, description="起始日期，含当天"),
    end_date: Optional[CalendarDate] = Query(None, description="结束日期，含当天"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取操作日志，默认按团队分页。关联的构建任务仍存在时返回 build_task_id。"""
    try:
        from backend.database import get_db_session
        from backend.models import OperationLog, Task

        auth_username = require_auth(request)
        db = get_db_session()
        try:
            if auth_events or system_events:
                from backend.auth import check_role
                if not check_role(auth_username, "admin"):
                    raise HTTPException(403, "仅系统管理员可查看全局日志")
                if auth_events and system_events:
                    raise HTTPException(400, "请选择一种日志范围")
                login = OperationLog.action.in_(("login", "logout"))
                query = db.query(OperationLog).filter(
                    OperationLog.team_id.is_(None), login if auth_events else ~login
                )
            else:
                scoped_team_id = resolve_team_scope_from_request(db, auth_username, team_id)
                query = db.query(OperationLog).filter(OperationLog.team_id == scoped_team_id)

            if start_date and end_date and start_date > end_date:
                raise HTTPException(400, "开始日期不能晚于结束日期")
            if start_date:
                query = query.filter(OperationLog.timestamp >= Timestamp.combine(start_date, Timestamp.min.time()))
            if end_date and end_date < CalendarDate.max:
                query = query.filter(OperationLog.timestamp < Timestamp.combine(end_date + Duration(days=1), Timestamp.min.time()))
            if username:
                query = query.filter(OperationLog.username == username)
            if operation:
                query = query.filter(OperationLog.action == operation)

            # 获取总数
            total = query.count()

            # 计算分页
            offset = (page - 1) * page_size
            logs_query = (
                query.order_by(OperationLog.timestamp.desc(), OperationLog.id.desc())
                .offset(offset)
                .limit(page_size)
            )
            logs = logs_query.all()

            # A task may expire before its audit record. Resolve links in one scoped query.
            task_ids = {row.details["task_id"] for row in logs
                        if isinstance(row.details, dict) and isinstance(row.details.get("task_id"), str)}
            available = set()
            if task_ids and not auth_events:
                tasks = db.query(Task.task_id).filter(
                    Task.task_type.in_(("build", "build_from_source")), Task.task_id.in_(task_ids)
                )
                if not system_events:
                    tasks = tasks.filter(Task.team_id == scoped_team_id)
                available = {row.task_id for row in tasks}

            # 转换为字典列表
            logs_list = [
                {
                    "timestamp": log.timestamp.isoformat() if log.timestamp else None,
                    "username": log.username,
                    "operation": log.action,
                    "details": _log_details(log.details or {}),
                    "id": log.id,
                }
                for log in logs
            ]

            for entry in logs_list:
                details = entry["details"]
                task_id = details.get("task_id") if isinstance(details, dict) else None
                if isinstance(task_id, str) and task_id in available:
                    entry["build_task_id"] = task_id

            total_pages = (total + page_size - 1) // page_size if total > 0 else 0

            return JSONResponse(
                {
                    "logs": logs_list,
                    "total": total,
                    "page": page,
                    "page_size": page_size,
                    "total_pages": total_pages,
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取操作日志失败: {str(e)}")


@router.delete("/operation-logs")
async def clear_operation_logs(
    request: Request,
    days: Optional[int] = Query(
        None, description="保留最近 N 天的日志，不传则清空所有"
    ),
    team_id: Optional[str] = Query(None, description="按团队清理"),
):
    """清理操作日志"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
        finally:
            db.close()
        logger = OperationLogger()
        removed_count = logger.clear_logs(days=days, team_id=scoped_team_id)

        # 记录清理操作
        OperationLogger.log(
            username,
            "clear_logs",
            {"removed_count": removed_count, "days_kept": days},
            team_id=scoped_team_id,
        )

        return JSONResponse(
            {
                "success": True,
                "removed_count": removed_count,
                "message": (
                    f"已清理 {removed_count} 条日志" if days else "已清空所有日志"
                ),
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理操作日志失败: {str(e)}")


# === Git 配置管理 ===
@router.get("/git-config")
async def get_git_config_route(request: Request):
    """获取 Git 配置"""
    try:
        git_config = get_git_config()
        # 不返回密码和 SSH key 密码（安全考虑）
        safe_config = {
            "username": git_config.get("username", ""),
            "ssh_key_path": git_config.get("ssh_key_path", ""),
        }
        return JSONResponse({"git_config": safe_config})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取 Git 配置失败: {str(e)}")


@router.post("/git-config")
async def save_git_config_route(
    request: Request,
    username: str = Body(""),
    password: str = Body(""),
    ssh_key_path: str = Body(""),
    ssh_key_password: str = Body(""),
):
    """保存 Git 配置"""
    try:
        username_param = get_current_username(request)
        git_config = {
            "username": username,
            "password": password,
            "ssh_key_path": ssh_key_path,
            "ssh_key_password": ssh_key_password,
        }
        save_git_config(git_config)

        # 记录操作日志
        OperationLogger.log(username_param, "save_git_config", {})

        return JSONResponse({"success": True, "message": "Git 配置已保存"})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"保存 Git 配置失败: {str(e)}")


@router.get("/registries")
async def get_registries(
    http_request: Request,
    query: Optional[str] = Query(None, description="模糊搜索关键词，匹配仓库名称、registry地址、前缀"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取团队镜像仓库列表（按成员权限过滤）"""
    try:
        from backend.registry_manager import (
            ensure_team_registries_from_config,
            list_registries_for_user,
        )

        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
        finally:
            db.close()

        ensure_team_registries_from_config(scoped_team_id, user_id)
        registries = list_registries_for_user(
            user_id, scoped_team_id, query=query, limit=50
        )
        return JSONResponse({"registries": registries})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取仓库列表失败: {str(e)}")


@router.post("/registries")
async def create_registry_entry(
    request: RegistryCreateRequest,
    http_request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """创建镜像仓库"""
    try:
        from backend.registry_manager import create_registry

        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            effective_team_id = team_id or request.team_id
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, effective_team_id
            )
        finally:
            db.close()

        reg = create_registry(
            team_id=scoped_team_id,
            created_by=user_id,
            name=request.name,
            registry=request.registry,
            registry_prefix=request.registry_prefix,
            username=request.username,
            password=request.password or "",
            active=request.active,
        )
        OperationLogger.log(
            username, "registry_create", {"registry_id": reg["registry_id"]}
        )
        return JSONResponse({"message": "创建成功", "registry": reg})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建仓库失败: {str(e)}")


@router.post("/registries/demo-public")
async def create_demo_public_registry(
    http_request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """幂等创建 DaoCloud 演示公共仓库（Docker Hub / m.daocloud.io）"""
    try:
        from backend.registry_manager import ensure_demo_public_registry

        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, team_id
            )
        finally:
            db.close()

        result = ensure_demo_public_registry(scoped_team_id, user_id)
        OperationLogger.log(
            username,
            "registry_demo_create",
            {
                "registry_id": result["registry"].get("registry_id"),
                "created": result["created"],
            },
        )
        return JSONResponse(result)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"创建演示公共仓库失败: {str(e)}"
        )


@router.put("/registries/{registry_id}")
async def update_registry_entry(
    registry_id: str,
    request: RegistryUpdateRequest,
    http_request: Request,
):
    """更新镜像仓库"""
    try:
        from backend.registry_manager import update_registry

        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        password = request.password
        password_unchanged = True
        pwd_value = ""
        if password is not None:
            password_unchanged = password in ["******", "***"]
            if not password_unchanged:
                pwd_value = password
        reg = update_registry(
            registry_id,
            user_id,
            name=request.name,
            registry=request.registry,
            registry_prefix=request.registry_prefix,
            username=request.username,
            password=pwd_value,
            password_unchanged=password_unchanged,
            active=request.active,
        )
        OperationLogger.log(
            username, "registry_update", {"registry_id": registry_id}
        )
        return JSONResponse({"message": "更新成功", "registry": reg})
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新仓库失败: {str(e)}")


@router.delete("/registries/{registry_id}")
async def delete_registry_entry(registry_id: str, http_request: Request):
    """删除镜像仓库"""
    try:
        from backend.registry_manager import delete_registry

        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        if not delete_registry(registry_id, user_id):
            raise HTTPException(status_code=404, detail="镜像仓库不存在")
        OperationLogger.log(
            username, "registry_delete", {"registry_id": registry_id}
        )
        return JSONResponse({"message": "删除成功"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除仓库失败: {str(e)}")


class TestRegistryRequest(BaseModel):
    """测试Registry登录请求"""

    name: str = ""
    registry_id: str = ""
    registry: str
    username: str = ""
    password: Optional[str] = None  # 可选，如果不提供则从配置中获取


class ValidateRegistryPushRequest(BaseModel):
    """验证镜像地址是否可推送"""

    image_refs: List[str] = []
    team_id: Optional[str] = None


def _registry_v2_url(registry_host: str) -> str:
    """构建 Registry HTTP API v2 探测地址"""
    host = (registry_host or "docker.io").strip().rstrip("/")
    if host.startswith("http://") or host.startswith("https://"):
        base = host.rstrip("/")
    elif host in ("docker.io", "index.docker.io"):
        base = "https://registry-1.docker.io"
    else:
        base = f"https://{host}"
    return f"{base}/v2/"


def _test_registry_auth_http(
    registry_host: str, username: str, password: str
) -> dict:
    """通过 Registry HTTP API v2 验证账号密码（不依赖本地 Docker）。"""
    import base64
    import urllib.error
    import urllib.request

    url = _registry_v2_url(registry_host)
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode(
        "ascii"
    )
    req = urllib.request.Request(url, method="GET")
    req.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if 200 <= resp.status < 300:
                return {
                    "success": True,
                    "message": f"认证成功！Registry: {registry_host or 'docker.io'}",
                    "details": f"HTTP {resp.status} {url}",
                }
            return {
                "success": False,
                "message": f"仓库响应异常: HTTP {resp.status}",
                "details": url,
            }
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {
                "success": False,
                "message": "认证失败，请检查用户名和密码",
                "details": f"HTTP 401 {url}",
                "suggestions": [
                    "确认账号密码与仓库后台一致",
                    "若使用访问令牌，请将令牌填入密码字段",
                ],
            }
        if e.code in (200, 204):
            return {
                "success": True,
                "message": f"认证成功！Registry: {registry_host or 'docker.io'}",
                "details": f"HTTP {e.code}",
            }
        return {
            "success": False,
            "message": f"仓库探测失败: HTTP {e.code}",
            "details": str(e),
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"无法连接仓库: {e}",
            "details": url,
            "suggestions": [
                "请检查 Registry 地址是否正确",
                "确认本机网络可访问该仓库",
            ],
        }


def _test_registry_connectivity(registry_host: str) -> dict:
    """探测 Registry 是否可达（无需认证）"""
    import urllib.error
    import urllib.request

    url = _registry_v2_url(registry_host)
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if 200 <= resp.status < 300:
                return {
                    "success": True,
                    "message": f"仓库可访问，无需认证。Registry: {registry_host or 'docker.io'}",
                    "details": f"HTTP {resp.status} {url}",
                }
            return {
                "success": False,
                "message": f"仓库响应异常: HTTP {resp.status}",
                "details": url,
            }
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {
                "success": False,
                "message": "仓库可达，但需要认证。请配置用户名和密码",
                "details": f"HTTP 401 {url}",
                "suggestions": [
                    "该仓库为私有仓库，需要填写账号和密码",
                    "若使用访问令牌，请将令牌填入密码字段",
                ],
            }
        return {
            "success": False,
            "message": f"仓库探测失败: HTTP {e.code}",
            "details": str(e),
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"无法连接仓库: {e}",
            "details": url,
            "suggestions": [
                "请检查 Registry 地址是否正确",
                "确认本机网络可访问该仓库",
            ],
        }


def _registry_v2_base_url(registry_host: str) -> str:
    url = _registry_v2_url(registry_host)
    return url[:-4] if url.endswith("/v2/") else url.rstrip("/")


def _normalize_registry_host_for_match(value: str) -> str:
    host = (value or "").strip().lower().rstrip("/")
    if host.startswith("https://"):
        host = host[8:]
    elif host.startswith("http://"):
        host = host[7:]
    if host in ("index.docker.io", "registry-1.docker.io"):
        return "docker.io"
    return host


def _split_push_image_ref(image_ref: str) -> dict:
    image = validate_and_clean_image_name((image_ref or "").strip())
    if "@" in image:
        raise ValueError("推送校验仅支持 tag 格式，不支持 digest 镜像地址")

    last_slash = image.rfind("/")
    last_colon = image.rfind(":")
    if last_colon > last_slash:
        name = image[:last_colon]
        tag = image[last_colon + 1 :]
    else:
        name = image
        tag = "latest"

    if not tag:
        raise ValueError("镜像标签不能为空")

    parts = name.split("/")
    first = parts[0] if parts else ""
    has_registry = "." in first or ":" in first or first == "localhost"
    if has_registry:
        registry = first
        repository = "/".join(parts[1:])
    else:
        registry = "docker.io"
        repository = name

    if not repository or repository.startswith("/") or repository.endswith("/"):
        raise ValueError("镜像仓库路径不能为空")
    if any(not part for part in repository.split("/")):
        raise ValueError("镜像仓库路径格式不正确")
    if repository.lower() != repository:
        raise ValueError("镜像仓库路径必须使用小写字母")

    return {
        "image": f"{name}:{tag}",
        "registry": registry,
        "repository": repository,
        "tag": tag,
        "has_registry": has_registry,
    }


def _basic_auth_header(username: str, password: str) -> Optional[str]:
    if not username or not password:
        return None
    import base64

    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode(
        "ascii"
    )
    return f"Basic {token}"


def _parse_www_authenticate(header: str) -> dict:
    import re

    if not header:
        return {}
    scheme, _, rest = header.partition(" ")
    result = {"scheme": scheme.lower()}
    for key, value in re.findall(r'(\w+)="([^"]*)"', rest):
        result[key.lower()] = value
    return result


def _request_bearer_token(
    challenge: dict,
    repository: str,
    username: str,
    password: str,
) -> Optional[str]:
    import urllib.parse
    import urllib.request

    realm = challenge.get("realm")
    if not realm:
        return None

    scope = f"repository:{repository}:push,pull"
    query = {"scope": scope}
    if challenge.get("service"):
        query["service"] = challenge["service"]
    if username:
        query["account"] = username

    separator = "&" if "?" in realm else "?"
    url = f"{realm}{separator}{urllib.parse.urlencode(query)}"
    req = urllib.request.Request(url, method="GET")
    auth_header = _basic_auth_header(username, password)
    if auth_header:
        req.add_header("Authorization", auth_header)
    req.add_header("Accept", "application/json")

    with urllib.request.urlopen(req, timeout=15) as resp:
        body = resp.read().decode("utf-8")
    data = json.loads(body or "{}")
    return data.get("token") or data.get("access_token")


def _make_registry_upload_request(
    registry_host: str,
    repository: str,
    auth_header: Optional[str] = None,
):
    import urllib.parse
    import urllib.request

    base = _registry_v2_base_url(registry_host)
    repo_path = urllib.parse.quote(repository, safe="/")
    req = urllib.request.Request(
        f"{base}/v2/{repo_path}/blobs/uploads/", method="POST"
    )
    if auth_header:
        req.add_header("Authorization", auth_header)
    req.add_header("Content-Length", "0")
    return req


def _cancel_registry_upload(
    registry_host: str,
    location: str,
    auth_header: Optional[str],
) -> None:
    if not location:
        return
    import urllib.parse
    import urllib.request

    base = _registry_v2_base_url(registry_host)
    upload_url = urllib.parse.urljoin(f"{base}/", location)
    req = urllib.request.Request(upload_url, method="DELETE")
    if auth_header:
        req.add_header("Authorization", auth_header)
    try:
        urllib.request.urlopen(req, timeout=10).close()
    except Exception:
        pass


def _probe_registry_push_permission(
    registry_host: str,
    repository: str,
    username: str,
    password: str,
) -> dict:
    import urllib.error
    import urllib.request

    auth_header = _basic_auth_header(username, password)

    def handle_success(resp, used_auth_header: Optional[str]) -> dict:
        location = resp.headers.get("Location", "")
        _cancel_registry_upload(registry_host, location, used_auth_header)
        return {
            "success": True,
            "message": "镜像地址可推送",
            "details": f"Registry 接受 repository:{repository}:push,pull 权限探测",
        }

    try:
        with urllib.request.urlopen(
            _make_registry_upload_request(registry_host, repository, auth_header),
            timeout=15,
        ) as resp:
            if 200 <= resp.status < 300:
                return handle_success(resp, auth_header)
            return {
                "success": False,
                "message": f"仓库响应异常: HTTP {resp.status}",
                "details": f"{registry_host}/{repository}",
            }
    except urllib.error.HTTPError as e:
        if e.code == 401:
            challenge = _parse_www_authenticate(e.headers.get("WWW-Authenticate", ""))
            if challenge.get("scheme") != "bearer":
                return {
                    "success": False,
                    "message": "认证失败或仓库不支持自动确认推送权限",
                    "details": f"HTTP 401 {e.headers.get('WWW-Authenticate', '')}",
                    "suggestions": ["请检查仓库账号密码，或确认 Registry 支持标准 v2 认证挑战"],
                }
            try:
                token = _request_bearer_token(
                    challenge, repository, username or "", password or ""
                )
                if not token:
                    return {
                        "success": False,
                        "message": "未能获取推送权限令牌",
                        "details": "Token 响应中没有 token",
                    }
                bearer_header = f"Bearer {token}"
                with urllib.request.urlopen(
                    _make_registry_upload_request(
                        registry_host, repository, bearer_header
                    ),
                    timeout=15,
                ) as retry_resp:
                    if 200 <= retry_resp.status < 300:
                        return handle_success(retry_resp, bearer_header)
                    return {
                        "success": False,
                        "message": f"仓库响应异常: HTTP {retry_resp.status}",
                        "details": f"{registry_host}/{repository}",
                    }
            except urllib.error.HTTPError as token_error:
                if token_error.code in (401, 403):
                    return {
                        "success": False,
                        "message": "认证失败或没有该镜像命名空间的推送权限",
                        "details": f"HTTP {token_error.code}",
                        "suggestions": [
                            "请检查镜像地址中的命名空间是否归当前账号所有",
                            "请确认仓库账号或访问令牌包含 push 权限",
                        ],
                    }
                return {
                    "success": False,
                    "message": f"推送权限探测失败: HTTP {token_error.code}",
                    "details": str(token_error),
                }
            except Exception as token_error:
                return {
                    "success": False,
                    "message": f"推送权限探测失败: {token_error}",
                    "details": str(token_error),
                }
        if e.code in (403, 405):
            return {
                "success": False,
                "message": "没有该镜像地址的推送权限，或仓库不支持自动确认推送权限",
                "details": f"HTTP {e.code}",
                "suggestions": ["请确认目标命名空间可写，并使用支持标准 Registry v2 的地址"],
            }
        return {
            "success": False,
            "message": f"推送权限探测失败: HTTP {e.code}",
            "details": str(e),
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"无法连接仓库进行推送权限探测: {e}",
            "details": f"{registry_host}/{repository}",
            "suggestions": ["请检查 Registry 地址是否正确，以及服务端网络是否可访问该仓库"],
        }


def _match_registry_config_for_image(parsed: dict, team_id: str, user_id: str) -> dict:
    target_host = _normalize_registry_host_for_match(parsed["registry"])
    all_registries = get_all_registries(team_id=team_id, user_id=user_id)

    def matches(reg: dict) -> bool:
        reg_host = _normalize_registry_host_for_match(reg.get("registry", ""))
        if reg_host and reg_host == target_host:
            return True
        return False

    def prefix_matches(reg: dict) -> bool:
        reg_prefix = _normalize_registry_host_for_match(reg.get("registry_prefix", ""))
        image_name = parsed["image"].rsplit(":", 1)[0]
        if reg_prefix and (
            image_name == reg_prefix or image_name.startswith(reg_prefix + "/")
        ):
            return True
        return False

    matched = next((reg for reg in all_registries if prefix_matches(reg)), None)
    if not matched:
        matched = next((reg for reg in all_registries if matches(reg)), None)
    if not matched and target_host == "docker.io":
        matched = get_active_registry(team_id=team_id, user_id=user_id)
        if matched and _normalize_registry_host_for_match(
            matched.get("registry", "")
        ) != "docker.io":
            matched = None

    if not matched:
        raise ValueError(
            f"未找到匹配的镜像仓库配置，请先在当前团队中配置 {parsed['registry']}"
        )

    reg_key = matched.get("registry_id") or matched.get("name")
    registry_config = get_registry_by_name(reg_key, team_id=team_id, user_id=user_id)
    if not registry_config:
        raise ValueError("当前用户没有访问匹配镜像仓库配置的权限")
    return registry_config


def _validate_push_image_refs(
    image_refs: List[str], team_id: str, user_id: str
) -> dict:
    unique_refs = []
    for ref in image_refs or []:
        text = (ref or "").strip()
        if text and text not in unique_refs:
            unique_refs.append(text)

    results = []
    if not unique_refs:
        return {
            "success": True,
            "results": [],
            "message": "没有需要推送的镜像地址",
        }

    for image_ref in unique_refs:
        result = {
            "success": False,
            "image": image_ref,
            "registry": "",
            "repository": "",
            "message": "",
            "details": "",
            "suggestions": [],
        }
        try:
            parsed = _split_push_image_ref(image_ref)
            result.update(
                {
                    "image": parsed["image"],
                    "registry": parsed["registry"],
                    "repository": parsed["repository"],
                }
            )
            registry_config = _match_registry_config_for_image(parsed, team_id, user_id)
            username = (registry_config.get("username") or "").strip()
            password = registry_config.get("password") or ""
            if not username or not password:
                raise ValueError("匹配的镜像仓库未配置用户名和密码，无法确认推送权限")

            probe = _probe_registry_push_permission(
                parsed["registry"], parsed["repository"], username, password
            )
            result.update(probe)
        except Exception as e:
            result["success"] = False
            result["message"] = f"镜像地址不可推送：{e}"
            result["details"] = str(e)
            if not result["suggestions"]:
                result["suggestions"] = [
                    "请检查镜像地址、Registry 配置、账号密码和命名空间写权限"
                ]
        results.append(result)

    success = all(item.get("success") for item in results)
    return {
        "success": success,
        "results": results,
        "message": "推送权限校验通过" if success else "存在不可推送的镜像地址",
    }


def _raise_if_push_targets_invalid(
    image_refs: List[str], team_id: str, username: str
) -> None:
    from backend.database import get_db_session

    db = get_db_session()
    try:
        user_id = get_user_id_by_username(db, username)
    finally:
        db.close()

    result = _validate_push_image_refs(image_refs, team_id, user_id)
    if result.get("success"):
        return
    failed = next(
        (item for item in result.get("results", []) if not item.get("success")), None
    )
    if failed:
        image = failed.get("image") or "未知镜像"
        message = failed.get("message") or "无法确认推送权限"
        raise HTTPException(
            status_code=400, detail=f"镜像地址 {image} 不可推送：{message}"
        )
    raise HTTPException(status_code=400, detail="存在不可推送的镜像地址")


@router.post("/registries/validate-push")
async def validate_registry_push(
    request: ValidateRegistryPushRequest,
    http_request: Request,
):
    """验证镜像地址是否具备推送权限，不推送真实镜像。"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, request.team_id
            )
        finally:
            db.close()

        result = _validate_push_image_refs(
            request.image_refs or [], scoped_team_id, user_id
        )
        status_code = 200 if result.get("success") else 400
        return JSONResponse(result, status_code=status_code)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"验证推送权限失败: {str(e)}")


@router.post("/registries/test")
async def test_registry_login(
    request: TestRegistryRequest,
    http_request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """测试 Registry：有账号密码时验证登录；无认证时探测仓库是否可达。

    注意：
    - 需要系统 token 认证才能使用此功能（安全考虑）
    - 但测试的是仓库的登录信息（request.username 和 request.password），与系统用户无关
    - 如果系统 token 无效，返回 400 而不是 401，避免前端退出登录
    - 如果未提供密码，则从配置中获取解密后的密码
    - 未配置用户名和密码时，仅探测 Registry v2 API 连通性（适用于公开仓库）
    """
    try:
        # 验证系统 token（需要系统认证才能使用此功能）
        username = require_auth(http_request)

        registry_host = request.registry
        registry_username = (request.username or "").strip()

        # 如果未提供密码，从数据库或配置中获取
        test_password = request.password
        if not test_password:
            from backend.config import get_registry_password
            from backend.registry_manager import (
                get_registry_password_for_row,
                resolve_registry,
            )

            from backend.database import get_db_session

            db = get_db_session()
            try:
                scoped_team_id = resolve_team_scope_from_request_with_fallback(
                    db, username, team_id
                )
            finally:
                db.close()
            key = request.registry_id or request.name
            if key:
                row = resolve_registry(key, team_id=scoped_team_id)
                if row:
                    test_password = get_registry_password_for_row(row)
                else:
                    test_password = get_registry_password(key, team_id=scoped_team_id)

        has_credentials = bool(registry_username and test_password)

        # 无认证：仅探测连通性
        if not has_credentials:
            if registry_username or test_password:
                return JSONResponse(
                    {
                        "success": False,
                        "message": "用户名和密码需同时填写，或均留空（公开仓库无需认证）",
                    },
                    status_code=400,
                )
            result = _test_registry_connectivity(registry_host)
            status_code = 200 if result.get("success") else 400
            return JSONResponse(result, status_code=status_code)

        # 有认证：优先 Docker login；无客户端时改用 Registry HTTP API
        from backend.handlers import docker_builder

        password = test_password
        use_docker_login = (
            docker_builder
            and docker_builder.is_available()
            and hasattr(docker_builder, "client")
            and docker_builder.client
        )

        if not use_docker_login:
            result = _test_registry_auth_http(
                registry_host, registry_username, password
            )
            status_code = 200 if result.get("success") else 400
            return JSONResponse(result, status_code=status_code)

        try:
            login_registry = (
                registry_host
                if registry_host and registry_host != "docker.io"
                else None
            )
            login_result = docker_builder.client.login(
                username=registry_username,
                password=password,
                registry=login_registry,
            )

            return JSONResponse(
                {
                    "success": True,
                    "message": f"登录成功！Registry: {registry_host or 'docker.io'}",
                    "details": str(login_result) if login_result else "认证通过",
                }
            )
        except Exception as login_error:
            error_msg = str(login_error)

            # 检查是否是认证错误
            if (
                "401" in error_msg
                or "Unauthorized" in error_msg
                or "unauthorized" in error_msg
            ):
                return JSONResponse(
                    {
                        "success": False,
                        "message": "认证失败：用户名或密码不正确",
                        "details": error_msg,
                        "suggestions": [
                            "请检查用户名和密码是否正确",
                            "对于阿里云registry，请使用独立的Registry登录密码（不是阿里云账号密码）",
                            "如果使用访问令牌，请确认令牌未过期",
                        ],
                    },
                    status_code=401,
                )
            else:
                return JSONResponse(
                    {
                        "success": False,
                        "message": f"登录失败: {error_msg}",
                        "details": error_msg,
                    },
                    status_code=400,
                )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"测试Registry登录失败: {str(e)}")


@router.get("/system-settings")
async def get_system_settings():
    """获取系统设置（含全局任务并发与队列状态）。"""
    try:
        from backend.task_queue_manager import GlobalTaskQueueManager

        queue_manager = GlobalTaskQueueManager()
        return JSONResponse(
            {
                "max_concurrent_tasks": queue_manager.get_max_concurrent(),
                "running_count": queue_manager.get_running_count(),
                "pending_count": queue_manager.get_pending_count(),
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取系统设置失败: {str(e)}")


@router.get("/system/version")
async def api_get_system_version(request: Request):
    """获取当前应用版本号（来自 backend/VERSION）。"""
    require_auth(request)
    return JSONResponse({"success": True, "version": get_version()})


@router.get("/system/version/check-update")
async def api_check_system_version_update(
    request: Request,
    force: bool = Query(False, description="跳过服务端缓存，直接请求 Gitee"),
):
    """检查 Gitee Releases 是否有新版本。"""
    require_auth(request)
    update_info = check_gitee_update(force_refresh=force)
    return JSONResponse(
        {
            "success": update_info.get("success", False),
            "current_version": update_info.get("current_version"),
            "latest_version": update_info.get("latest_version"),
            "has_update": update_info.get("has_update", False),
            "release_url": update_info.get("release_url"),
            "release_name": update_info.get("release_name"),
            "release_body": update_info.get("release_body"),
            "release_body_summary": update_info.get("release_body_summary"),
            "message": update_info.get("message", ""),
        }
    )


@router.put("/system-settings")
async def update_system_settings(
    request: Request,
    max_concurrent_tasks: int = Body(..., embed=True),
):
    """更新系统设置（当前支持最大并发任务数）。"""
    try:
        username = get_current_username(request)
        from backend.task_queue_manager import GlobalTaskQueueManager
        from backend.handlers import _process_global_queued_tasks

        queue_manager = GlobalTaskQueueManager()
        new_value = queue_manager.set_max_concurrent(max_concurrent_tasks)
        _process_global_queued_tasks()

        OperationLogger.log(
            username,
            "update_system_settings",
            {"max_concurrent_tasks": new_value},
        )
        return JSONResponse(
            {
                "success": True,
                "max_concurrent_tasks": new_value,
                "running_count": queue_manager.get_running_count(),
                "pending_count": queue_manager.get_pending_count(),
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新系统设置失败: {str(e)}")


@router.get("/task-queue/status")
async def get_task_queue_status():
    """获取全局任务队列状态。"""
    try:
        from backend.database import get_db_session
        from backend.models import ExportTask, Task
        from backend.task_queue_manager import GlobalTaskQueueManager

        queue_manager = GlobalTaskQueueManager()
        db = get_db_session()
        try:
            running_tasks = (
                db.query(Task)
                .filter(Task.status == "running")
                .order_by(Task.created_at.asc())
                .all()
            )
            pending_tasks = (
                db.query(Task)
                .filter(Task.status == "pending")
                .filter(Task.task_type.in_(["build_from_source", "deploy"]))
                .order_by(Task.created_at.asc())
                .all()
            )
            running_exports = (
                db.query(ExportTask)
                .filter(ExportTask.status == "running")
                .order_by(ExportTask.created_at.asc())
                .all()
            )
            pending_exports = (
                db.query(ExportTask)
                .filter(ExportTask.status == "pending")
                .order_by(ExportTask.created_at.asc())
                .all()
            )
            return JSONResponse(
                {
                    "max_concurrent_tasks": queue_manager.get_max_concurrent(),
                    "running_count": queue_manager.get_running_count(),
                    "pending_count": queue_manager.get_pending_count(),
                    "running_tasks": [
                        {
                            "task_id": t.task_id,
                            "task_type": t.task_type,
                            "created_at": t.created_at.isoformat()
                            if t.created_at
                            else None,
                        }
                        for t in running_tasks
                    ],
                    "pending_tasks": [
                        {
                            "task_id": t.task_id,
                            "task_type": t.task_type,
                            "created_at": t.created_at.isoformat()
                            if t.created_at
                            else None,
                        }
                        for t in pending_tasks
                    ],
                    "running_export_tasks": [
                        {
                            "task_id": t.task_id,
                            "task_type": t.task_type,
                            "created_at": t.created_at.isoformat()
                            if t.created_at
                            else None,
                        }
                        for t in running_exports
                    ],
                    "pending_export_tasks": [
                        {
                            "task_id": t.task_id,
                            "task_type": t.task_type,
                            "created_at": t.created_at.isoformat()
                            if t.created_at
                            else None,
                        }
                        for t in pending_exports
                    ],
                }
            )
        finally:
            db.close()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取队列状态失败: {str(e)}")


# === 构建相关 ===
@router.post("/upload")
async def upload_file(
    request: Request,
    app_file: UploadFile = File(...),
    imagename: str = Form(...),
    tag: str = Form("latest"),
    template: str = Form(...),
    project_type: str = Form("jar"),
    push: str = Form("off"),
    template_params: Optional[str] = Form(None),  # JSON 字符串格式的模板参数
    push_registry: Optional[str] = Form(None),  # 已废弃，保留以兼容旧代码，实际不再使用
    extract_archive: str = Form("on"),  # 是否解压压缩包（默认解压）
    build_steps: Optional[str] = Form(None),  # JSON 字符串格式的构建步骤信息
    resource_package_configs: Optional[str] = Form(None),  # JSON 字符串格式的资源包配置
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
    team_id_form: Optional[str] = Form(None, description="当前团队 ID（Form 字段，与 query 二选一）"),
):
    """上传文件并开始构建"""
    try:
        username = get_current_username(request)
        from backend.database import get_db_session
        from backend.team_scope import resolve_team_scope_from_request_with_fallback

        effective_team_id = (team_id or team_id_form or "").strip() or None

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, effective_team_id
            )
            user_id = get_user_id_by_username(db, username)
        finally:
            db.close()

        if not app_file or not app_file.filename:
            raise HTTPException(status_code=400, detail="未上传文件")

        # 读取文件内容
        file_data = await app_file.read()

        # 解析模板参数
        params_dict = {}
        if template_params:
            try:
                params_dict = json.loads(template_params)
            except json.JSONDecodeError:
                raise HTTPException(status_code=400, detail="模板参数格式错误")

        # 解析构建步骤信息
        build_steps_dict = {}
        if build_steps:
            try:
                build_steps_dict = json.loads(build_steps)
            except json.JSONDecodeError:
                print(f"⚠️ 构建步骤信息格式错误，忽略: {build_steps}")

        _check_cache_options(build_steps_dict)
        # 解析资源包配置
        resource_package_configs_list = []
        if resource_package_configs:
            try:
                resource_package_configs_list = json.loads(resource_package_configs)
            except json.JSONDecodeError:
                print(f"⚠️ 资源包配置格式错误，忽略: {resource_package_configs}")

        if push == "on":
            _raise_if_push_targets_invalid(
                [f"{imagename}:{tag or 'latest'}"], scoped_team_id, username
            )

        # 调用构建管理器
        manager = BuildManager()
        task_id = manager.start_build(
            file_data=file_data,
            image_name=imagename,
            tag=tag,
            should_push=(push == "on"),
            selected_template=template,
            original_filename=app_file.filename,
            project_type=project_type,
            template_params=params_dict,  # 传递模板参数
            push_registry=None,  # 已废弃，统一使用激活的registry
            extract_archive=(extract_archive == "on"),  # 传递解压选项
            build_steps=build_steps_dict,  # 传递构建步骤信息
            resource_package_ids=resource_package_configs_list,  # 传递资源包配置
            team_id=scoped_team_id,
            created_by=user_id,
        )

        # 记录操作日志
        OperationLogger.log(
            username,
            "build",
            {
                "task_id": task_id,
                "image": f"{imagename}:{tag}",
                "template": template,
                "project_type": project_type,
                "push": push == "on",
                "filename": app_file.filename,
            },
            team_id=scoped_team_id,
        )

        return JSONResponse(
            {
                "task_id": task_id,
                "team_id": scoped_team_id,
                "message": "构建任务已启动，请查看任务管理",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"构建失败: {str(e)}")


@router.post("/verify-git-repo")
async def verify_git_repo(
    http_request: Request,
    git_url: str = Body(..., embed=True, description="Git 仓库地址"),
    save_as_source: bool = Body(False, embed=True, description="是否保存为数据源"),
    source_name: Optional[str] = Body(
        None, embed=True, description="数据源名称（保存时必填）"
    ),
    source_description: Optional[str] = Body("", embed=True, description="数据源描述"),
    username: Optional[str] = Body(None, embed=True, description="Git 用户名（可选）"),
    password: Optional[str] = Body(
        None, embed=True, description="Git 密码或 token（可选）"
    ),
    source_id: Optional[str] = Body(
        None, embed=True, description="数据源 ID（如果提供，将使用数据源的认证信息）"
    ),
    branch: Optional[str] = Body(
        None, embed=True, description="指定分支（用于扫描该分支的 Dockerfile）"
    ),
    team_id: Optional[str] = Body(
        None, embed=True, description="团队 ID（保存为数据源时必填）"
    ),
    scope: str = Body(
        "personal", embed=True, description="数据源类型：personal | team"
    ),
):
    """验证 Git 仓库并获取分支和标签列表"""
    import base64
    import subprocess
    from urllib.parse import unquote, urlparse, urlunparse

    def _split_git_url_auth(url: str) -> tuple[str, Optional[str], Optional[str]]:
        """Return URL without inline credentials plus credentials found in the URL."""
        parsed = urlparse(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or "@" not in parsed.netloc
        ):
            return url, None, None

        userinfo, host = parsed.netloc.rsplit("@", 1)
        url_username = userinfo
        url_password = None
        if ":" in userinfo:
            url_username, url_password = userinfo.split(":", 1)

        clean_url = urlunparse(
            (
                parsed.scheme,
                host,
                parsed.path,
                parsed.params,
                parsed.query,
                parsed.fragment,
            )
        )
        return clean_url, unquote(url_username), unquote(url_password or "")

    def _build_git_env(git_username: Optional[str], git_password: Optional[str]) -> dict:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GCM_INTERACTIVE"] = "Never"

        git_config = [("credential.helper", "")]
        if git_username and git_password:
            auth_value = f"{git_username}:{git_password}".encode("utf-8")
            basic_token = base64.b64encode(auth_value).decode("ascii")
            git_config.append(
                ("http.extraHeader", f"Authorization: Basic {basic_token}")
            )

        env["GIT_CONFIG_COUNT"] = str(len(git_config))
        for index, (key, value) in enumerate(git_config):
            env[f"GIT_CONFIG_KEY_{index}"] = key
            env[f"GIT_CONFIG_VALUE_{index}"] = value
        return env

    def _git_access_denied(error_msg: str) -> bool:
        lower_msg = error_msg.lower()
        denied_markers = (
            "authentication failed",
            "permission denied",
            "could not read username",
            "invalid credentials",
            "access denied",
            "authorization failed",
            "returned error: 401",
            "returned error: 403",
            "the requested url returned error: 403",
        )
        return any(marker in lower_msg for marker in denied_markers)

    def _git_auth_detail(error_msg: str) -> str:
        message = (
            "仓库访问被拒绝，请检查 Git URL、账号权限和认证信息。"
            "如果是 Gitea 25.x 私有仓库，建议使用具备仓库读取权限的 Personal Access Token "
            "作为密码/token，并填写该 token 所属用户名；开启 MFA/OAuth/LDAP 时普通登录密码可能无法用于 Git over HTTP。"
        )
        if error_msg:
            last_line = error_msg.splitlines()[-1]
            message += f" Git 返回: {last_line}"
        return message

    try:
        # 如果提供了 source_id，从数据源获取认证信息
        if source_id:
            source_manager = GitSourceManager()
            source = source_manager.get_source(source_id, include_password=False)
            if source:
                auth_config = source_manager.get_auth_config(source_id)
                if auth_config.get("username"):
                    username = username or auth_config.get("username")
                if auth_config.get("password"):
                    password = password or auth_config.get("password")

        verify_url, url_username, url_password = _split_git_url_auth(git_url)
        username = username or url_username
        password = password or url_password
        git_env = _build_git_env(username, password)

        # 使用 git ls-remote 命令获取远程仓库的分支和标签
        # 这个命令不需要克隆整个仓库，只获取引用信息
        cmd = ["git", "ls-remote", "--heads", "--tags", verify_url]

        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30, env=git_env  # 30秒超时
        )

        if result.returncode != 0:
            error_msg = result.stderr.strip()
            if _git_access_denied(error_msg):
                raise HTTPException(
                    status_code=403,  # 使用 403 而不是 401，避免被前端拦截器误判为登录失效
                    detail=_git_auth_detail(error_msg),
                )
            elif "not found" in error_msg.lower():
                raise HTTPException(
                    status_code=404, detail="仓库不存在，请检查 URL 是否正确"
                )
            else:
                raise HTTPException(
                    status_code=400, detail=f"无法访问仓库: {error_msg}"
                )

        # 解析输出
        branches = []
        tags = []

        for line in result.stdout.strip().split("\n"):
            if not line:
                continue

            parts = line.split("\t")
            if len(parts) != 2:
                continue

            ref = parts[1]

            if ref.startswith("refs/heads/"):
                branch_name = ref.replace("refs/heads/", "")
                branches.append(branch_name)
            elif ref.startswith("refs/tags/"):
                tag_name = ref.replace("refs/tags/", "")
                # 跳过带 ^{} 的标签（指向标签对象的注解）
                if not tag_name.endswith("^{}"):
                    tags.append(tag_name)

        # 扫描 Dockerfile（需要克隆仓库的指定分支或默认分支）
        dockerfiles = {}
        # 确定默认分支
        default_branch = next(
            (b for b in branches if b in ["main", "master"]),
            branches[0] if branches else None,
        )
        # 如果指定了分支，使用指定分支；否则使用默认分支
        scan_branch = branch if branch and branch in branches else default_branch

        if scan_branch:
            try:
                # 临时克隆仓库以扫描 Dockerfile
                import tempfile

                temp_dir = tempfile.mkdtemp()
                clone_url = verify_url

                # 准备克隆命令
                clone_cmd = [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    scan_branch,
                    clone_url,
                    temp_dir,
                ]

                clone_result = subprocess.run(
                    clone_cmd, capture_output=True, text=True, timeout=60, env=git_env
                )

                if clone_result.returncode == 0:
                    # 扫描 Dockerfile（递归查找）
                    for root, dirs, files in os.walk(temp_dir):
                        # 跳过 .git 目录
                        if ".git" in root.split(os.sep):
                            continue

                        for file in files:
                            # 检查是否是 Dockerfile（不区分大小写，支持多种命名）
                            file_lower = file.lower()
                            if file_lower.startswith(
                                "dockerfile"
                            ) or file_lower.endswith(".dockerfile"):
                                file_path = os.path.join(root, file)
                                relative_path = os.path.relpath(file_path, temp_dir)

                                try:
                                    with open(file_path, "r", encoding="utf-8") as f:
                                        content = f.read()
                                        dockerfiles[relative_path] = content
                                        print(f"✅ 扫描到 Dockerfile: {relative_path}")
                                except Exception as e:
                                    print(
                                        f"⚠️ 读取 Dockerfile 失败 {relative_path}: {e}"
                                    )

                    # 清理临时目录
                    shutil.rmtree(temp_dir, ignore_errors=True)
            except Exception as e:
                print(f"⚠️ 扫描 Dockerfile 失败: {e}")
                # 清理临时目录（如果存在）
                if "temp_dir" in locals():
                    shutil.rmtree(temp_dir, ignore_errors=True)

        result = {
            "success": True,
            "branches": sorted(branches, key=lambda x: (x != "main", x != "master", x)),
            "tags": sorted(tags, reverse=True),  # 标签按降序排列，最新的在前
            "default_branch": default_branch,
            "dockerfiles": dockerfiles,  # 扫描到的 Dockerfile 列表
        }

        # 如果提供了 source_id，更新数据源的缓存（即使 save_as_source=False）
        if source_id:
            try:
                source_manager = GitSourceManager()
                source = source_manager.get_source(source_id, include_password=False)
                if source:
                    # 更新数据源的分支、标签和默认分支缓存
                    source_manager.update_source(
                        source_id=source_id,
                        branches=result["branches"],
                        tags=result["tags"],
                        default_branch=result["default_branch"],
                    )
                    # 更新扫描到的 Dockerfile
                    if result.get("dockerfiles"):
                        for dockerfile_path, content in result["dockerfiles"].items():
                            source_manager.update_dockerfile(
                                source_id, dockerfile_path, content
                            )
                    print(
                        f"✅ 已更新数据源 {source_id} 的缓存（分支、标签、Dockerfile）"
                    )
            except Exception as e:
                print(f"⚠️ 更新数据源缓存失败: {e}")
                # 即使更新失败，也继续返回验证结果

        # 如果需要保存为数据源
        if save_as_source:
            if not source_name:
                raise HTTPException(
                    status_code=400, detail="保存为数据源时必须提供数据源名称"
                )
            if not team_id:
                raise HTTPException(
                    status_code=400, detail="保存为数据源时必须提供 team_id"
                )

            try:
                auth_username = require_auth(http_request)
                user_id = _resolve_user_id(http_request)
                save_scope = (scope or "personal").strip().lower()
                if save_scope not in ("personal", "team"):
                    raise HTTPException(
                        status_code=400, detail="scope 必须是 personal 或 team"
                    )

                from backend.database import get_db_session

                db = get_db_session()
                try:
                    require_team_member(db, team_id, user_id)
                    if save_scope == "team":
                        require_team_admin(db, team_id, user_id)
                finally:
                    db.close()

                source_manager = GitSourceManager()
                existing_source = None
                if save_scope == "personal":
                    existing_source = source_manager.get_personal_source_by_url(
                        team_id, user_id, git_url
                    )
                else:
                    existing_source = source_manager.get_source_by_scope_url(
                        team_id, git_url, save_scope
                    )

                if existing_source:
                    source_manager.update_source(
                        source_id=existing_source["source_id"],
                        name=source_name,
                        description=source_description or "",
                        branches=result["branches"],
                        tags=result["tags"],
                        default_branch=result["default_branch"],
                        username=username if username is not None else None,
                        password=password if password is not None else None,
                    )
                    if result.get("dockerfiles"):
                        for dockerfile_path, content in result["dockerfiles"].items():
                            source_manager.update_dockerfile(
                                existing_source["source_id"], dockerfile_path, content
                            )
                    result["source_id"] = existing_source["source_id"]
                    result["source_saved"] = True
                    result["source_updated"] = True
                else:
                    new_source_id = source_manager.create_source(
                        name=source_name,
                        git_url=git_url,
                        description=source_description or "",
                        branches=result["branches"],
                        tags=result["tags"],
                        default_branch=result["default_branch"],
                        username=username,
                        password=password,
                        team_id=team_id,
                        created_by=user_id,
                        scope=save_scope,
                        visibility="private" if save_scope == "personal" else "private",
                    )
                    if result.get("dockerfiles"):
                        for dockerfile_path, content in result["dockerfiles"].items():
                            source_manager.update_dockerfile(
                                new_source_id, dockerfile_path, content
                            )
                    db = get_db_session()
                    try:
                        grant_creator_admin(db, "git_source", new_source_id, user_id)
                    finally:
                        db.close()
                    result["source_id"] = new_source_id
                    result["source_saved"] = True
                    result["source_updated"] = False

                OperationLogger.log(
                    auth_username,
                    "git_source_create"
                    if not result.get("source_updated")
                    else "git_source_update",
                    {
                        "source_id": result["source_id"],
                        "name": source_name,
                        "git_url": git_url,
                        "scope": save_scope,
                    },
                )
            except HTTPException:
                raise
            except Exception as e:
                print(f"⚠️ 保存数据源失败: {e}")
                result["source_saved"] = False
                result["source_error"] = str(e)

        return JSONResponse(result)

    except subprocess.TimeoutExpired:
        raise HTTPException(
            status_code=408, detail="仓库访问超时，请检查网络连接或仓库地址"
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"验证仓库失败: {str(e)}")


class ParseDockerfileRequest(BaseModel):
    """解析 Dockerfile 请求模型"""

    dockerfile_content: Optional[str] = None  # 直接提供 Dockerfile 内容
    git_url: Optional[str] = None  # 从 Git 仓库获取
    branch: Optional[str] = None  # Git 分支
    dockerfile_name: str = "Dockerfile"  # Dockerfile 文件名
    source_id: Optional[str] = None  # Git 数据源 ID（可选）


@router.post("/parse-dockerfile-services")
async def parse_dockerfile_services_api(
    request: Request, body: ParseDockerfileRequest = Body(...)
):
    """解析 Dockerfile 并返回服务列表"""
    try:
        dockerfile_content = None

        # 方式1: 直接提供 Dockerfile 内容
        if body.dockerfile_content:
            dockerfile_content = body.dockerfile_content

        # 方式2: 从 Git 仓库获取
        elif body.git_url:
            from backend.git_source_manager import GitSourceManager

            # 创建临时目录
            temp_dir = tempfile.mkdtemp(prefix="dockerfile_parse_")

            try:
                # 获取 Git 配置
                git_config = get_git_config()
                if body.source_id:
                    source_manager = GitSourceManager()
                    source_auth = source_manager.get_auth_config(body.source_id)
                    if source_auth.get("username"):
                        git_config["username"] = source_auth["username"]
                    if source_auth.get("password"):
                        git_config["password"] = source_auth["password"]

                # 克隆仓库
                manager = BuildManager()
                clone_dir = os.path.join(temp_dir, "repo")
                os.makedirs(clone_dir, exist_ok=True)

                clone_success, clone_error = manager._clone_git_repo(
                    body.git_url,
                    clone_dir,
                    body.branch,
                    git_config,
                    lambda x: None,  # 不需要日志
                )

                if not clone_success:
                    error_detail = "无法克隆 Git 仓库，请检查仓库地址和认证信息"
                    if clone_error:
                        error_detail += f": {clone_error}"
                    raise HTTPException(status_code=400, detail=error_detail)

                # 找到仓库目录
                repo_name = body.git_url.rstrip("/").split("/")[-1].replace(".git", "")
                repo_path = os.path.join(clone_dir, repo_name)
                if not os.path.exists(repo_path):
                    items = os.listdir(clone_dir)
                    if items:
                        repo_path = os.path.join(clone_dir, items[0])

                # 读取 Dockerfile
                dockerfile_path = os.path.join(repo_path, body.dockerfile_name)
                if not os.path.exists(dockerfile_path):
                    raise HTTPException(
                        status_code=404,
                        detail=f"在仓库中未找到 Dockerfile: {body.dockerfile_name}",
                    )

                with open(dockerfile_path, "r", encoding="utf-8") as f:
                    dockerfile_content = f.read()

            finally:
                # 清理临时目录
                try:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                except Exception:
                    pass

        else:
            raise HTTPException(
                status_code=400, detail="必须提供 dockerfile_content 或 git_url"
            )

        if not dockerfile_content:
            raise HTTPException(status_code=400, detail="无法获取 Dockerfile 内容")

        # 解析服务列表
        try:
            services, _ = parse_dockerfile_services(dockerfile_content)
            return JSONResponse({"services": services, "count": len(services)})
        except Exception as e:
            import traceback

            traceback.print_exc()
            raise HTTPException(
                status_code=500, detail=f"解析 Dockerfile 失败: {str(e)}"
            )

    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"处理请求失败: {str(e)}")


def _resolve_api_git_source(
    db,
    user_id: str,
    team_id: str,
    git_url: str,
    source_id: Optional[str] = None,
    git_username: Optional[str] = None,
    git_password: Optional[str] = None,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """
    API 构建：Bearer Token / API Key 已定位用户，据此解析数据源与 Git 凭据。
    - 未传 source_id 时，优先按「当前用户 + 团队 + git_url」匹配个人数据源
    - 精确数据源无凭据时，自动复用同账号下最长 Git 组织路径前缀的凭据
    - 首次传入或复用凭据时写入目标仓库的个人数据源，后续仅需 git_url
    返回 (source_id, temp_username, temp_password)。
    """
    from backend.git_source_manager import GitSourceManager
    from backend.resource_permissions import (
        grant_creator_admin,
        require_resource_permission,
    )

    manager = GitSourceManager()

    if source_id:
        require_resource_permission(db, user_id, "git_source", source_id, "run")
        if git_username or git_password:
            manager.update_source(
                source_id=source_id,
                username=git_username if git_username is not None else None,
                password=git_password if git_password is not None else None,
            )
        return source_id, None, None

    personal = manager.get_personal_source_by_url(team_id, user_id, git_url)
    if personal and (git_username or git_password):
        sid = personal["source_id"]
        require_resource_permission(db, user_id, "git_source", sid, "run")
        manager.update_source(
            source_id=sid,
            username=git_username if git_username is not None else None,
            password=git_password if git_password is not None else None,
        )
        return sid, None, None

    if personal and manager.get_auth_config(personal["source_id"]):
        require_resource_permission(
            db, user_id, "git_source", personal["source_id"], "run"
        )
        return personal["source_id"], None, None

    if git_username or git_password:
        sid, _ = manager.upsert_personal_credentials(
            team_id=team_id,
            created_by=user_id,
            git_url=git_url,
            username=git_username,
            password=git_password,
        )
        grant_creator_admin(db, "git_source", sid, user_id)
        return sid, None, None

    reused_auth = manager.get_personal_credentials_by_prefix(user_id, git_url)
    if reused_auth:
        sid, _ = manager.upsert_personal_credentials(
            team_id=team_id,
            created_by=user_id,
            git_url=git_url,
            username=reused_auth.get("username"),
            password=reused_auth.get("password"),
        )
        grant_creator_admin(db, "git_source", sid, user_id)
        return sid, None, None

    if personal:
        require_resource_permission(
            db, user_id, "git_source", personal["source_id"], "run"
        )
        return personal["source_id"], None, None

    return None, None, None


@router.post("/build-from-source")
async def build_from_source(
    request: Request,
    project_type: str = Body(...),
    template: str = Body(...),
    git_url: str = Body(...),
    imagename: str = Body(...),
    tag: str = Body("latest"),
    push: str = Body("off"),
    template_params: Optional[str] = Body(None),
    push_registry: Optional[str] = Body(None),  # 已废弃，保留以兼容旧代码，实际不再使用
    branch: Optional[str] = Body(None),
    sub_path: Optional[str] = Body(None),
    use_project_dockerfile: bool = Body(
        True, description="是否优先使用项目中的 Dockerfile"
    ),
    dockerfile_name: str = Body(
        "Dockerfile", description="Dockerfile文件名，默认Dockerfile"
    ),
    source_id: Optional[str] = Body(
        None, description="Git 数据源 ID（可选，如果提供将使用数据源的认证信息）"
    ),
    selected_services: Optional[list] = Body(
        None, description="选中的服务列表（多服务构建时使用）"
    ),
    service_push_config: Optional[dict] = Body(
        None, description="每个服务的推送配置（key为服务名，value为是否推送）"
    ),
    push_mode: Optional[str] = Body(
        "multi",
        description="推送模式：'single' 单一推送，'multi' 多阶段推送（仅模板模式）",
    ),
    build_steps: Optional[dict] = Body(None, description="构建步骤信息（JSON对象）"),
    service_template_params: Optional[dict] = Body(
        None, description="服务模板参数（JSON对象）"
    ),
    resource_package_ids: Optional[list] = Body(
        None, description="资源包ID列表（已废弃，使用resource_package_configs）"
    ),
    resource_package_configs: Optional[list] = Body(
        None,
        description="资源包配置列表 [{package_id, target_path}]，target_path 为相对路径，如 'test/b.txt' 或 'resources'",
    ),
    team_id: Optional[str] = Body(None, description="当前团队 ID"),
    temp_git_username: Optional[str] = Body(
        None, description="临时 Git 认证用户名（不持久化）"
    ),
    temp_git_password: Optional[str] = Body(
        None, description="临时 Git 认证密码/Token（不持久化）"
    ),
):
    """从 Git 源码构建镜像"""
    try:
        username = require_auth(request)
        _check_cache_options(build_steps)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, team_id
            )
            user_id = get_user_id_by_username(db, username)
            resolved_source_id, resolved_temp_user, resolved_temp_pass = (
                _resolve_api_git_source(
                    db,
                    user_id,
                    scoped_team_id,
                    git_url,
                    source_id=source_id,
                    git_username=temp_git_username,
                    git_password=temp_git_password,
                )
            )
        finally:
            db.close()

        # 解析模板参数
        params_dict = {}
        if template_params:
            try:
                params_dict = json.loads(template_params)
            except json.JSONDecodeError:
                raise HTTPException(status_code=400, detail="模板参数格式错误")

        # 解析服务模板参数
        service_template_params_dict = {}
        if service_template_params:
            # 如果已经是字典，直接使用；如果是字符串，则解析
            if isinstance(service_template_params, dict):
                service_template_params_dict = service_template_params
            elif isinstance(service_template_params, str):
                try:
                    service_template_params_dict = json.loads(service_template_params)
                except json.JSONDecodeError:
                    raise HTTPException(status_code=400, detail="服务模板参数格式错误")

        push_refs = []
        if push == "on":
            push_refs.append(f"{imagename}:{tag or 'latest'}")
        if service_push_config:
            selected_service_names = set(
                selected_services or service_push_config.keys()
            )
            for service_name, cfg in service_push_config.items():
                if service_name not in selected_service_names:
                    continue
                if isinstance(cfg, dict) and cfg.get("push"):
                    service_image = (
                        cfg.get("imageName") or f"{imagename}-{service_name}"
                    ).strip()
                    service_tag = (cfg.get("tag") or tag or "latest").strip()
                    push_refs.append(f"{service_image}:{service_tag}")
                elif cfg is True:
                    push_refs.append(f"{imagename}-{service_name}:{tag or 'latest'}")
        if push_refs:
            _raise_if_push_targets_invalid(push_refs, scoped_team_id, username)

        # 调用构建管理器
        try:
            print(f"📝 开始创建构建任务: git_url={git_url}, image={imagename}:{tag}")
            try:
                manager = BuildManager()
                print(f"✅ BuildManager 初始化成功")
            except Exception as init_error:
                import traceback

                error_trace = traceback.format_exc()
                print(f"❌ BuildManager 初始化失败: {init_error}")
                print(f"错误堆栈:\n{error_trace}")
                raise HTTPException(
                    status_code=500, detail=f"构建管理器初始化失败: {str(init_error)}"
                )

            try:
                task_id = manager.start_build_from_source(
                    git_url=git_url,
                    image_name=imagename,
                    tag=tag,
                    should_push=(push == "on"),
                    selected_template=template,
                    project_type=project_type,
                    template_params=params_dict,
                    push_registry=None,  # 已废弃，统一使用激活的registry
                    branch=branch,
                    sub_path=sub_path,
                    use_project_dockerfile=use_project_dockerfile,
                    dockerfile_name=dockerfile_name,
                    source_id=resolved_source_id,
                    selected_services=selected_services,
                    service_push_config=service_push_config,
                    push_mode=push_mode or "multi",
                    build_steps=build_steps,  # 传递构建步骤信息
                    service_template_params=service_template_params_dict,  # 传递服务模板参数
                    resource_package_ids=resource_package_configs
                    or [],  # 传递资源包配置
                    team_id=scoped_team_id,
                    created_by=user_id,
                    temp_git_username=resolved_temp_user,
                    temp_git_password=resolved_temp_pass,
                )
                if not task_id:
                    raise RuntimeError("任务创建失败：未返回 task_id")
                print(f"✅ 任务创建成功: task_id={task_id}")
            except Exception as create_error:
                import traceback

                error_trace = traceback.format_exc()
                print(f"❌ 创建构建任务失败: {create_error}")
                print(f"错误堆栈:\n{error_trace}")
                raise HTTPException(
                    status_code=500, detail=f"创建构建任务失败: {str(create_error)}"
                )
        except HTTPException:
            raise
        except Exception as create_error:
            import traceback

            error_trace = traceback.format_exc()
            print(f"❌ 创建构建任务异常: {create_error}")
            print(f"错误堆栈:\n{error_trace}")
            raise HTTPException(
                status_code=500, detail=f"创建构建任务失败: {str(create_error)}"
            )

        # 记录操作日志
        try:
            OperationLogger.log(
                username,
                "build_from_source",
                {
                    "task_id": task_id,
                    "image": f"{imagename}:{tag}",
                    "template": template,
                    "project_type": project_type,
                    "git_url": git_url,
                    "branch": branch,
                    "push": push == "on",
                },
                team_id=scoped_team_id,
            )
        except Exception as log_error:
            print(f"⚠️ 记录操作日志失败: {log_error}")

        return JSONResponse(
            {
                "task_id": task_id,
                "message": "构建任务已启动，请查看任务管理",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        error_trace = traceback.format_exc()
        print(f"❌ 构建请求处理失败: {e}")
        print(f"错误堆栈:\n{error_trace}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"构建失败: {str(e)}")


class BuildWithConfigRequest(BaseModel):
    """通过 .app2docker.yaml 配置触发构建"""

    git_url: str
    branch: Optional[str] = None
    tag_name: Optional[str] = None
    profile: Optional[str] = None
    git_username: Optional[str] = None
    git_password: Optional[str] = None
    project_type: Optional[str] = None
    template: Optional[str] = None
    image_name: Optional[str] = None
    tag: Optional[str] = None
    push: Optional[bool] = None
    team_id: Optional[str] = None
    pipeline_name: Optional[str] = None
    pipeline_description: Optional[str] = None
    trigger_source: Optional[str] = None


def _create_cli_pipeline(
    *,
    name: str,
    description: str,
    git_url: str,
    branch: Optional[str],
    profile: Optional[str],
    team_id: str,
    user_id: str,
    project_type: Optional[str] = None,
    template: Optional[str] = None,
    image_name: Optional[str] = None,
    tag: Optional[str] = None,
    push: Optional[bool] = None,
    source_id: Optional[str] = None,
) -> tuple:
    """Create the optional pipeline before a CLI build so the task is linked from birth."""
    from backend.pipeline_manager import PipelineManager
    from backend.resource_permissions import grant_creator_admin
    from backend.database import get_db_session

    clean_name = (name or "").strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="流水线名称不能为空")

    manager = PipelineManager()
    if manager.pipeline_name_exists(clean_name, team_id):
        raise HTTPException(status_code=409, detail="同团队已存在同名流水线")

    pipeline_id = manager.create_pipeline(
        name=clean_name,
        description=(description or "").strip(),
        git_url=git_url,
        branch=branch,
        profile=profile,
        project_type=project_type or "jar",
        template=template,
        image_name=image_name,
        tag=tag or "latest",
        push=bool(push),
        source_id=source_id,
        use_project_dockerfile=True,
        team_id=team_id,
        created_by=user_id,
    )
    db = get_db_session()
    try:
        grant_creator_admin(db, "pipeline", pipeline_id, user_id)
    finally:
        db.close()
    return manager, pipeline_id


def _record_cli_pipeline_trigger(manager, pipeline_id: str, task_id: str, source_mode: str):
    if manager and pipeline_id:
        manager.record_trigger(
            pipeline_id,
            task_id,
            trigger_source="cli",
            trigger_info={"source_mode": source_mode},
        )


@router.post("/build-with-config")
async def build_with_config(http_request: Request, body: BuildWithConfigRequest):
    """通过 Git 地址 + profile 触发构建（支持 .app2docker.yaml 配置文件）"""
    try:
        username = require_auth(http_request)
        from backend.database import get_db_session
        from backend.team_scope import resolve_team_scope_from_request

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, body.team_id
            )
            user_id = get_user_id_by_username(db, username)
            resolved_source_id, resolved_temp_user, resolved_temp_pass = (
                _resolve_api_git_source(
                    db,
                    user_id,
                    scoped_team_id,
                    body.git_url,
                    git_username=body.git_username,
                    git_password=body.git_password,
                )
            )
        finally:
            db.close()

        from backend.app2docker_config import resolve_profile, peek_profile_config

        branch = body.branch
        tag_name = body.tag_name
        resolved_profile = resolve_profile(
            body.profile, branch=branch, tag_name=tag_name
        )

        git_config = get_git_config()
        if resolved_source_id:
            from backend.git_source_manager import GitSourceManager

            source_auth = GitSourceManager().get_auth_config(resolved_source_id)
            if source_auth.get("username"):
                git_config["username"] = source_auth["username"]
            if source_auth.get("password"):
                git_config["password"] = source_auth["password"]
        else:
            if body.git_username:
                git_config["username"] = body.git_username
            if body.git_password:
                git_config["password"] = body.git_password

        config_source = None
        if not branch and not tag_name:
            peeked, config_source = peek_profile_config(
                body.git_url,
                profile=resolved_profile,
                branch=None,
                git_config=git_config,
            )
            if peeked:
                git_branch = (peeked.get("git") or {}).get("branch")
                if git_branch:
                    branch = git_branch

        config_overrides = {}
        if body.project_type:
            config_overrides["project_type"] = body.project_type
        if body.template:
            config_overrides["template"] = body.template
        if body.image_name:
            config_overrides["image_name"] = body.image_name
        if body.tag:
            config_overrides["tag"] = body.tag
        if body.push is not None:
            config_overrides["push"] = body.push

        pipeline_manager = None
        pipeline_id = None
        if body.pipeline_name:
            pipeline_manager, pipeline_id = _create_cli_pipeline(
                name=body.pipeline_name,
                description=body.pipeline_description or "",
                git_url=body.git_url,
                branch=branch,
                profile=body.profile,
                team_id=scoped_team_id,
                user_id=user_id,
                project_type=body.project_type,
                template=body.template,
                image_name=body.image_name,
                tag=body.tag,
                push=body.push,
                source_id=resolved_source_id,
            )

        manager = BuildManager()
        try:
            task_id = manager.start_build_from_source(
                git_url=body.git_url,
                image_name=body.image_name or "myapp/demo",
                tag=body.tag or "latest",
                should_push=body.push if body.push is not None else False,
                selected_template=body.template or "",
                project_type=body.project_type or "jar",
                branch=branch,
                source_id=resolved_source_id,
                temp_git_username=resolved_temp_user,
                temp_git_password=resolved_temp_pass,
                profile=body.profile,
                tag_name=tag_name,
                config_overrides=config_overrides,
                config_only_overrides=True,
                trigger_source="cli" if body.trigger_source == "cli" else "api",
                pipeline_id=pipeline_id,
                team_id=scoped_team_id,
                created_by=user_id,
            )
        except Exception:
            if pipeline_manager and pipeline_id:
                pipeline_manager.delete_pipeline(pipeline_id)
            raise

        _record_cli_pipeline_trigger(
            pipeline_manager, pipeline_id, task_id, source_mode="git"
        )

        try:
            OperationLogger.log(
                username,
                "build_with_config",
                {
                    "task_id": task_id,
                    "git_url": body.git_url,
                    "branch": branch,
                    "tag_name": tag_name,
                    "profile": resolved_profile,
                    "pipeline_id": pipeline_id,
                },
                team_id=scoped_team_id,
            )
        except Exception as log_error:
            print(f"⚠️ 记录操作日志失败: {log_error}")

        return JSONResponse(
            {
                "task_id": task_id,
                "branch": branch,
                "tag_name": tag_name,
                "profile": resolved_profile,
                "config_source": config_source,
                "team_id": scoped_team_id,
                "pipeline_id": pipeline_id,
                "message": "构建任务已启动",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"构建失败: {str(e)}")


@router.post("/build-from-local")
async def build_from_local(
    http_request: Request,
    project_archive: UploadFile = File(...),
    git_url: str = Form(""),
    branch: Optional[str] = Form(None),
    commit: Optional[str] = Form(None),
    profile: Optional[str] = Form(None),
    project_type: Optional[str] = Form(None),
    template: Optional[str] = Form(None),
    image_name: Optional[str] = Form(None),
    tag: Optional[str] = Form(None),
    push: Optional[bool] = Form(None),
    team_id: Optional[str] = Form(None),
    pipeline_name: Optional[str] = Form(None),
    pipeline_description: Optional[str] = Form(None),
):
    """上传本地 Git 工作区快照，并复用现有 app2docker 源码构建流程。"""
    import uuid
    import zipfile

    username = require_auth(http_request)
    archive_id = str(uuid.uuid4())
    archive_path = get_source_archive_path(archive_id)
    pipeline_manager = None
    pipeline_id = None

    from backend.database import get_db_session

    db = get_db_session()
    try:
        scoped_team_id = resolve_team_scope_from_request_with_fallback(
            db, username, team_id
        )
        user_id = get_user_id_by_username(db, username)
        resolved_source_id = None
        if git_url:
            resolved_source_id, _, _ = _resolve_api_git_source(
                db, user_id, scoped_team_id, git_url
            )
    finally:
        db.close()

    if pipeline_name and not git_url.strip():
        raise HTTPException(
            status_code=400,
            detail="保存流水线时必须提供可供后续构建使用的 Git 地址",
        )

    try:
        os.makedirs(PENDING_SOURCE_DIR, exist_ok=True)
        max_bytes = int(
            os.environ.get("APP2DOCKER_SOURCE_ARCHIVE_MAX_BYTES", 512 * 1024 * 1024)
        )
        uploaded = 0
        with open(archive_path, "wb") as target:
            while True:
                chunk = await project_archive.read(1024 * 1024)
                if not chunk:
                    break
                uploaded += len(chunk)
                if uploaded > max_bytes:
                    raise HTTPException(status_code=413, detail="本地源码包过大")
                target.write(chunk)
        await project_archive.close()

        if not zipfile.is_zipfile(archive_path):
            raise HTTPException(status_code=400, detail="本地源码包必须是有效的 ZIP 文件")

        if pipeline_name:
            pipeline_manager, pipeline_id = _create_cli_pipeline(
                name=pipeline_name,
                description=pipeline_description or "",
                git_url=git_url,
                branch=branch,
                profile=profile,
                team_id=scoped_team_id,
                user_id=user_id,
                project_type=project_type,
                template=template,
                image_name=image_name,
                tag=tag,
                push=push,
                source_id=resolved_source_id,
            )

        config_overrides = {}
        for key, value in (
            ("project_type", project_type),
            ("template", template),
            ("image_name", image_name),
            ("tag", tag),
        ):
            if value:
                config_overrides[key] = value
        if push is not None:
            config_overrides["push"] = push

        task_id = BuildManager().start_build_from_source(
            git_url=git_url or "local://workspace",
            image_name=image_name or "myapp/demo",
            tag=tag or "latest",
            should_push=push if push is not None else False,
            selected_template=template or "",
            project_type=project_type or "jar",
            branch=branch,
            source_id=resolved_source_id,
            profile=profile,
            config_overrides=config_overrides,
            config_only_overrides=True,
            source_mode="local",
            source_archive_id=archive_id,
            source_commit=commit,
            trigger_source="cli",
            pipeline_id=pipeline_id,
            team_id=scoped_team_id,
            created_by=user_id,
        )
        _record_cli_pipeline_trigger(
            pipeline_manager, pipeline_id, task_id, source_mode="local"
        )

        try:
            OperationLogger.log(
                username,
                "build_from_local",
                {
                    "task_id": task_id,
                    "branch": branch,
                    "commit": commit,
                    "profile": profile,
                    "pipeline_id": pipeline_id,
                },
                team_id=scoped_team_id,
            )
        except Exception as log_error:
            print(f"⚠️ 记录操作日志失败: {log_error}")

        return JSONResponse(
            {
                "task_id": task_id,
                "branch": branch,
                "commit": commit,
                "profile": profile,
                "team_id": scoped_team_id,
                "pipeline_id": pipeline_id,
                "message": "本地源码构建任务已启动",
            }
        )
    except HTTPException:
        cleanup_source_archive(archive_id)
        if pipeline_manager and pipeline_id:
            pipeline_manager.delete_pipeline(pipeline_id)
        raise
    except Exception as exc:
        cleanup_source_archive(archive_id)
        if pipeline_manager and pipeline_id:
            pipeline_manager.delete_pipeline(pipeline_id)
        raise HTTPException(status_code=500, detail=f"本地源码构建失败: {exc}")


@router.get("/build-tasks")
async def get_build_tasks(
    request: Request,
    status: Optional[str] = Query(None, description="任务状态过滤"),
    task_type: Optional[str] = Query(None, description="任务类型过滤"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取构建任务列表"""
    try:
        from backend.database import get_db_session
        from backend.team_scope import resolve_team_scope_from_request

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
            user_id = get_user_id_by_username(db, username)
        finally:
            db.close()
        manager = BuildTaskManager()
        tasks = manager.list_tasks(
            status=status,
            task_type=task_type,
            team_id=scoped_team_id,
            user_id=user_id,
        )
        return JSONResponse({"tasks": tasks})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取构建任务列表失败: {str(e)}")


@router.get("/tasks")
async def get_all_tasks(
    request: Request,
    status: Optional[str] = Query(None, description="任务状态过滤"),
    task_type: Optional[str] = Query(
        None, description="任务类型过滤: build, build_from_source, export, deploy"
    ),
    deploy_config_id: Optional[str] = Query(None, description="按部署配置ID筛选"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
    page: int = Query(1, ge=1, description="页码，从1开始"),
    page_size: int = Query(10, ge=1, le=1000, description="每页数量"),
):
    """获取所有任务（构建任务 + 导出任务 + 部署任务），支持后台分页"""
    try:
        from backend.database import get_db_session
        from backend.team_scope import resolve_team_scope_from_request, task_belongs_to_team

        username = require_auth(request)
        db_scope = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(
                db_scope, username, team_id
            )
            user_id = get_user_id_by_username(db_scope, username)
        finally:
            db_scope.close()

        all_tasks = []

        # 获取构建任务（排除部署任务）
        build_manager = BuildTaskManager()
        if task_type and task_type == "deploy":
            build_tasks = []
        else:
            # The build filter includes both uploaded and source/pipeline builds.
            build_task_type = None if task_type == "build" else task_type
            build_tasks = build_manager.list_tasks(
                status=status,
                task_type=build_task_type,
                team_id=scoped_team_id,
                user_id=user_id,
            )
            build_tasks = [t for t in build_tasks if t.get("task_type") != "deploy"]

            # 批量获取流水线名称（避免 N+1 查询）
            pipeline_ids = list({t.get("pipeline_id") for t in build_tasks if t.get("pipeline_id")})
            pipeline_name_map = {}
            if pipeline_ids:
                try:
                    from backend.pipeline_manager import PipelineManager
                    pm = PipelineManager()
                    # 批量查询所有需要的流水线
                    from backend.database import get_db_session
                    from backend.models import Pipeline
                    db = get_db_session()
                    try:
                        pipelines = db.query(Pipeline).filter(Pipeline.pipeline_id.in_(pipeline_ids)).all()
                        pipeline_name_map = {p.pipeline_id: p.name for p in pipelines}
                    finally:
                        db.close()
                except Exception as e:
                    print(f"⚠️ 批量获取流水线名称失败: {e}")

            for task in build_tasks:
                task["task_category"] = "build"
                if task.get("pipeline_id"):
                    task["pipeline_name"] = pipeline_name_map.get(task["pipeline_id"])
                all_tasks.append(task)

        # 获取部署任务（包括配置和执行产生的任务）
        if not task_type or task_type == "deploy":
            try:
                from backend.database import get_db_session
                from backend.models import Task, DeployConfig

                db = get_db_session()
                try:
                    # 查询所有部署执行任务（Task 表中 task_type="deploy" 的记录）
                    query = db.query(Task).filter(Task.task_type == "deploy")
                    if status:
                        query = query.filter(Task.status == status)
                    if deploy_config_id:
                        query = query.filter(Task.deploy_config_id == deploy_config_id)
                    deploy_tasks = query.order_by(Task.created_at.desc()).all()
                    if scoped_team_id:
                        deploy_tasks = [
                            t
                            for t in deploy_tasks
                            if task_visible_to_user(db, user_id, t, scoped_team_id)
                        ]
                    creator_names = _usernames_by_id(
                        [getattr(t, "created_by", None) for t in deploy_tasks]
                    )

                    # 只查询关联到的部署配置（避免全表加载）
                    deploy_config_ids = list({t.deploy_config_id for t in deploy_tasks if t.deploy_config_id})
                    deploy_configs = {}
                    if deploy_config_ids:
                        deploy_configs = {
                            config.config_id: config
                            for config in db.query(DeployConfig).filter(DeployConfig.config_id.in_(deploy_config_ids)).all()
                        }

                    for task_obj in deploy_tasks:
                        task_config = task_obj.task_config or {}
                        task_dict = {
                            "task_id": task_obj.task_id,
                            "task_type": "deploy",
                            "task_category": "deploy",
                            "status": task_obj.status,
                            "created_at": (
                                task_obj.created_at.isoformat()
                                if task_obj.created_at
                                else None
                            ),
                            "started_at": (
                                task_obj.started_at.isoformat()
                                if task_obj.started_at
                                else None
                            ),
                            "completed_at": (
                                task_obj.completed_at.isoformat()
                                if task_obj.completed_at
                                else None
                            ),
                            "error": task_obj.error,
                            "task_config": task_config,
                            "deploy_config_id": task_obj.deploy_config_id,  # 关联的配置ID
                            # 任务列表「来源」列：与 Task 表一致（Webhook / 手动 + trigger_source）
                            "source": task_obj.source,
                            "trigger_source": task_obj.trigger_source,
                            "team_id": getattr(task_obj, "team_id", None),
                            "created_by": getattr(task_obj, "created_by", None),
                            "created_by_username": creator_names.get(
                                getattr(task_obj, "created_by", None)
                            ),
                        }

                        # 如果有 deploy_config_id，从配置中获取应用名称
                        if task_obj.deploy_config_id:
                            deploy_config = deploy_configs.get(task_obj.deploy_config_id)
                            if deploy_config:
                                task_dict["image"] = deploy_config.app_name
                                task_dict["deploy_config_name"] = deploy_config.app_name
                        else:
                            # 向后兼容：从 task_config 中获取应用名称
                            try:
                                config = task_config.get("config", {})
                                if isinstance(config, dict):
                                    app = config.get("app", {})
                                    if isinstance(app, dict):
                                        app_name = app.get("name")
                                        if app_name:
                                            task_dict["image"] = app_name
                            except Exception as e:
                                print(
                                    f"⚠️ 解析部署任务配置失败 (task_id={task_obj.task_id[:8]}): {e}"
                                )

                        all_tasks.append(task_dict)
                finally:
                    db.close()
            except Exception as e:
                # 如果获取部署任务失败，记录错误但不影响其他任务
                print(f"⚠️ 获取部署任务失败: {e}")
                import traceback

                traceback.print_exc()

        # 获取导出任务
        if not task_type or task_type == "export":
            export_manager = ExportTaskManager()
            export_tasks = export_manager.list_tasks(
                status=status, team_id=scoped_team_id, user_id=user_id
            )
            for task in export_tasks:
                task["task_category"] = "export"  # 标记为导出任务
                all_tasks.append(task)

        # 按创建时间倒序排列
        all_tasks.sort(key=lambda x: x.get("created_at", ""), reverse=True)

        # 计算总数
        total = len(all_tasks)

        # 后台分页
        start = (page - 1) * page_size
        end = start + page_size
        paginated_tasks = all_tasks[start:end]

        return JSONResponse(
            {
                "tasks": paginated_tasks,
                "total": total,
                "summary": {
                    "status": Counter(t.get("status") or "pending" for t in all_tasks),
                    "category": Counter(t["task_category"] for t in all_tasks),
                },
                "page": page,
                "page_size": page_size,
                "total_pages": (total + page_size - 1) // page_size if total > 0 else 0,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务列表失败: {str(e)}")


@router.get("/tasks/running")
async def get_running_tasks(
    request: Request,
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取所有运行中的任务（running 或 pending 状态）"""
    try:
        from backend.database import get_db_session
        from backend.team_scope import resolve_team_scope_from_request, task_belongs_to_team

        username = require_auth(request)
        db_scope = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(
                db_scope, username, team_id
            )
            user_id = get_user_id_by_username(db_scope, username)
        finally:
            db_scope.close()

        all_running_tasks = []

        # 获取构建任务和部署任务（running 或 pending）
        build_manager = BuildTaskManager()

        # 一次查询获取 running 和 pending 状态的构建任务（避免两次全表扫描）
        all_build_tasks = build_manager.list_tasks(
            status="running,pending", team_id=scoped_team_id, user_id=user_id
        )
        for task in all_build_tasks:
            # 排除部署任务
            if task.get("task_type") != "deploy":
                task["task_category"] = "build"
                all_running_tasks.append(task)

        # 查询部署执行任务（running 或 pending）
        from backend.database import get_db_session
        from backend.models import Task, DeployConfig

        db = get_db_session()
        try:
            # 查询 running 和 pending 状态的部署任务
            running_deploy_tasks = (
                db.query(Task)
                .filter(
                    Task.task_type == "deploy",
                    Task.status.in_(["running", "pending"]),
                )
                .all()
            )
            if scoped_team_id:
                running_deploy_tasks = [
                    t
                    for t in running_deploy_tasks
                    if task_visible_to_user(db, user_id, t, scoped_team_id)
                ]
            creator_names = _usernames_by_id(
                [getattr(t, "created_by", None) for t in running_deploy_tasks]
            )

            # 只查询关联到的部署配置（避免全表加载）
            deploy_config_ids = list({t.deploy_config_id for t in running_deploy_tasks if t.deploy_config_id})
            deploy_configs = {}
            if deploy_config_ids:
                deploy_configs = {
                    config.config_id: config
                    for config in db.query(DeployConfig).filter(DeployConfig.config_id.in_(deploy_config_ids)).all()
                }

            for task_obj in running_deploy_tasks:
                task_dict = {
                    "task_id": task_obj.task_id,
                    "task_type": "deploy",
                    "task_category": "deploy",
                    "status": task_obj.status,
                    "created_at": (
                        task_obj.created_at.isoformat()
                        if task_obj.created_at
                        else None
                    ),
                    "task_config": task_obj.task_config or {},
                    "deploy_config_id": task_obj.deploy_config_id,
                    "source": task_obj.source,
                    "trigger_source": task_obj.trigger_source,
                    "team_id": getattr(task_obj, "team_id", None),
                    "created_by": getattr(task_obj, "created_by", None),
                    "created_by_username": creator_names.get(
                        getattr(task_obj, "created_by", None)
                    ),
                }

                # 如果有 deploy_config_id，从配置中获取应用名称
                if task_obj.deploy_config_id:
                    deploy_config = deploy_configs.get(task_obj.deploy_config_id)
                    if deploy_config:
                        task_dict["image"] = deploy_config.app_name
                else:
                    # 向后兼容：从 task_config 中获取应用名称
                    try:
                        task_config = task_obj.task_config or {}
                        config = task_config.get("config", {})
                        if isinstance(config, dict):
                            app = config.get("app", {})
                            if isinstance(app, dict):
                                app_name = app.get("name")
                                if app_name:
                                    task_dict["image"] = app_name
                    except Exception as e:
                        print(
                            f"⚠️ 解析部署任务配置失败 (task_id={task_obj.task_id[:8]}): {e}"
                        )

                all_running_tasks.append(task_dict)
        finally:
            db.close()

        # 获取导出任务（running 或 pending）
        export_manager = ExportTaskManager()
        running_export_tasks = export_manager.list_tasks(
            status="running", team_id=scoped_team_id, user_id=user_id
        )
        for task in running_export_tasks:
            task["task_category"] = "export"
            all_running_tasks.append(task)

        pending_export_tasks = export_manager.list_tasks(
            status="pending", team_id=scoped_team_id, user_id=user_id
        )
        for task in pending_export_tasks:
            task["task_category"] = "export"
            # 避免重复添加
            if not any(
                t.get("task_id") == task.get("task_id") for t in all_running_tasks
            ):
                all_running_tasks.append(task)

        # 只返回必要的字段以减少数据传输量
        result_tasks = []
        for task in all_running_tasks:
            result_task = {
                "task_id": task.get("task_id"),
                "status": task.get("status"),
                "task_category": task.get("task_category"),
                "completed_at": task.get("completed_at"),
                "error": task.get("error"),
                "file_size": task.get("file_size"),
                "created_at": task.get("created_at"),
                "started_at": task.get("started_at"),
            }
            # 保留一些可能有用的字段
            if task.get("image"):
                result_task["image"] = task.get("image")
            if task.get("tag"):
                result_task["tag"] = task.get("tag")
            if task.get("task_category") == "deploy":
                if task.get("source") is not None:
                    result_task["source"] = task.get("source")
                if task.get("trigger_source") is not None:
                    result_task["trigger_source"] = task.get("trigger_source")
            result_tasks.append(result_task)

        return JSONResponse({"tasks": result_tasks})
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取运行中任务列表失败: {str(e)}")


@router.get("/build-tasks/{task_id}")
async def get_build_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """获取构建任务详情"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        manager = BuildTaskManager()
        task = manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return JSONResponse(task)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务详情失败: {str(e)}")


@router.get("/build-tasks/{task_id}/logs")
async def get_build_task_logs(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
    after_id: Optional[int] = Query(None, ge=0, description="仅返回该日志 ID 之后的内容"),
):
    """获取构建任务日志"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        manager = BuildTaskManager()
        if after_id is not None:
            logs, next_after_id = manager.get_logs_after(task_id, after_id)
            return JSONResponse({"logs": logs, "next_after_id": next_after_id})
        logs = manager.get_logs(task_id)
        return PlainTextResponse(logs)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务日志失败: {str(e)}")


def _create_build_task_log_share_token(
    task_id: str,
    user_id: str,
    team_id: Optional[str],
) -> tuple[str, datetime]:
    expires_at = datetime.now() + timedelta(days=BUILD_TASK_LOG_SHARE_EXPIRE_DAYS)
    payload = {
        "type": BUILD_TASK_LOG_SHARE_TOKEN_TYPE,
        "task_id": task_id,
        "user_id": user_id,
        "team_id": team_id,
        "exp": expires_at,
        "iat": datetime.now(),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256"), expires_at


def _verify_build_task_log_share_token(token: str) -> str:
    if not token or not token.strip():
        raise HTTPException(status_code=401, detail="访问令牌不能为空")
    try:
        payload = jwt.decode(
            token.strip(),
            SECRET_KEY,
            algorithms=["HS256"],
            options={"verify_iat": False},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="日志访问链接已过期")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="日志访问链接无效")

    if payload.get("type") != BUILD_TASK_LOG_SHARE_TOKEN_TYPE:
        raise HTTPException(status_code=401, detail="日志访问链接无效")
    task_id = payload.get("task_id")
    if not task_id:
        raise HTTPException(status_code=401, detail="日志访问链接无效")
    return task_id


@router.post("/build-tasks/{task_id}/logs/share-link")
async def create_build_task_log_share_link(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """生成无需登录即可访问的单任务日志链接"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            username = require_auth(request)
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()

        manager = BuildTaskManager()
        task = manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")

        token, expires_at = _create_build_task_log_share_token(
            task_id, user_id, scoped_team_id
        )
        OperationLogger.log(
            username,
            "create_build_task_log_share_link",
            {"task_id": task_id, "expires_at": expires_at.isoformat()},
        )
        return JSONResponse(
            {
                "url": f"/api/public/build-task-logs?token={token}",
                "expires_at": expires_at.isoformat(),
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"生成日志访问链接失败: {str(e)}")


@router.get("/public/build-task-logs")
async def get_public_build_task_logs(
    token: str = Query(..., description="日志访问令牌"),
):
    """通过公开日志令牌读取单个构建任务日志"""
    try:
        task_id = _verify_build_task_log_share_token(token)
        manager = BuildTaskManager()
        task = manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        logs = manager.get_logs(task_id)
        return PlainTextResponse(logs or "暂无日志")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务日志失败: {str(e)}")


@router.post("/build-tasks/{task_id}/stop")
async def stop_build_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """停止构建任务"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        manager = BuildTaskManager()
        if manager.stop_task(task_id):
            OperationLogger.log(username, "stop_build_task", {"task_id": task_id})
            return JSONResponse({"success": True, "message": "任务已停止"})
        else:
            raise HTTPException(
                status_code=400,
                detail="任务不存在或无法停止（只有运行中或等待中的任务才能停止）",
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"停止任务失败: {str(e)}")


@router.get("/build-tasks/{task_id}/config")
async def get_build_task_config(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """获取构建任务的配置JSON"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        manager = BuildTaskManager()
        task = manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")

        # 优先返回task_config，如果没有则从任务信息构建
        task_config = task.get("task_config")
        if not task_config:
            # 向后兼容：从任务信息构建配置
            from backend.handlers import build_task_config

            task_config = build_task_config(
                git_url=task.get("git_url", ""),
                image_name=task.get("image", ""),
                tag=task.get("tag", "latest"),
                branch=task.get("branch"),
                project_type=task.get("project_type", "jar"),
                template=task.get("selected_template", ""),
                template_params=task.get("template_params", {}),
                should_push=task.get("should_push", False),
                sub_path=task.get("sub_path"),
                use_project_dockerfile=task.get("use_project_dockerfile", True),
                dockerfile_name=task.get("dockerfile_name", "Dockerfile"),
                source_id=task.get("source_id"),
                selected_services=task.get("selected_services"),
                service_push_config=task.get("service_push_config"),
                service_template_params=task.get("service_template_params"),
                push_mode=task.get("push_mode", "multi"),
                resource_package_ids=task.get("resource_package_ids"),
                pipeline_id=task.get("pipeline_id"),
                trigger_source=task.get("trigger_source", "manual"),
            )

        return JSONResponse(task_config)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务配置失败: {str(e)}")


@router.post("/build-tasks/{task_id}/retry")
async def retry_build_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
    body: Optional[dict] = Body(None, description="可选 JSON，可含 team_id"),
):
    """重试构建任务（使用任务保存的JSON配置）"""
    try:
        from backend.database import get_db_session
        from backend.models import Task

        username = require_auth(request)
        body_team_id = (
            (body or {}).get("team_id") if isinstance(body, dict) else None
        )
        request_team_id = (team_id or body_team_id or "").strip() or None

        db = get_db_session()
        try:
            task_row = db.query(Task).filter(Task.task_id == task_id).first()
            if not task_row:
                raise HTTPException(status_code=404, detail="任务不存在")
            resource_team_id = get_effective_team_id_for_task(db, task_row)
            scoped_team_id = resolve_team_scope_for_existing_resource(
                db, username, request_team_id, resource_team_id
            )
            user_id = get_user_id_by_username(db, username)
            if not task_visible_to_user(db, user_id, task_row, scoped_team_id):
                raise HTTPException(status_code=403, detail="无权访问该任务")
        finally:
            db.close()

        manager = BuildTaskManager()
        task = manager.get_task(task_id)

        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")

        # 检查任务状态
        if task.get("status") in ["pending", "running"]:
            raise HTTPException(status_code=400, detail="任务正在运行中，无法重试")

        # 获取任务配置
        task_config = task.get("task_config")
        if not task_config:
            # 向后兼容：从任务信息构建配置
            from backend.handlers import build_task_config

            task_config = build_task_config(
                git_url=task.get("git_url", ""),
                image_name=task.get("image", ""),
                tag=task.get("tag", "latest"),
                branch=task.get("branch"),
                project_type=task.get("project_type", "jar"),
                template=task.get("selected_template", ""),
                template_params=task.get("template_params", {}),
                should_push=task.get("should_push", False),
                sub_path=task.get("sub_path"),
                use_project_dockerfile=task.get("use_project_dockerfile", True),
                dockerfile_name=task.get("dockerfile_name", "Dockerfile"),
                source_id=task.get("source_id"),
                selected_services=task.get("selected_services"),
                service_push_config=task.get("service_push_config"),
                service_template_params=task.get("service_template_params"),
                push_mode=task.get("push_mode", "multi"),
                resource_package_ids=task.get("resource_package_ids"),
                pipeline_id=task.get("pipeline_id"),
                trigger_source="retry",  # 标记为重试
            )

        file_ci = task.get("project_type") in ci_runner.TYPES
        if file_ci:
            if not task_config.get("ci") or task_config.get("pipeline_id") != task.get("pipeline_id"):
                raise HTTPException(409, "缺少原流水线快照")
            ci_routes.pipeline_for(request, task["pipeline_id"], "run")
        elif isinstance(task_config, dict):
            if not task_config.get("team_id"):
                task_config = {
                    **task_config,
                    "team_id": scoped_team_id or task.get("team_id"),
                }
            task_config["trigger_source"] = "retry"
            task_config["created_by"] = task.get("created_by") or user_id

        # 使用统一触发函数重新触发任务
        build_manager = BuildManager()
        try:
            kwargs = {"retry_of": task_id, "actor": username} if file_ci else {}
            new_task_id = await asyncio.to_thread(build_manager._trigger_task_from_config, task_config, **kwargs)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

        # 记录操作日志
        OperationLogger.log(
            username,
            "retry_build_task",
            {
                "original_task_id": task_id,
                "new_task_id": new_task_id,
            },
        )

        return JSONResponse(
            {
                "message": "任务重试成功",
                "original_task_id": task_id,
                "new_task_id": new_task_id,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"重试任务失败: {str(e)}")


@router.delete("/build-tasks/{task_id}")
async def delete_build_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """删除构建任务（只有停止、完成或失败的任务才能删除）"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        manager = BuildTaskManager()
        task = manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")

        status = task.get("status")
        if status not in ("stopped", "completed", "failed"):
            raise HTTPException(
                status_code=400,
                detail=f"无法删除任务：只有停止、完成或失败的任务才能删除（当前状态: {status}）",
            )

        if manager.delete_task(task_id):
            OperationLogger.log(username, "delete_build_task", {"task_id": task_id})
            return JSONResponse({"success": True, "message": "任务已删除"})
        else:
            raise HTTPException(status_code=404, detail="任务不存在")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除任务失败: {str(e)}")


@router.post("/tasks/cleanup")
async def cleanup_tasks(
    request: Request,
    status: Optional[str] = Body(
        None, description="清理指定状态的任务：completed, failed"
    ),
    days: Optional[int] = Body(None, description="清理N天前的任务"),
    task_type: Optional[str] = Body(None, description="任务类型：build, export"),
    team_id: Optional[str] = Body(None, description="当前团队 ID"),
):
    """批量清理任务"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
            user_id = get_user_id_by_username(db, username)
            require_team_admin(db, scoped_team_id, user_id)
        finally:
            db.close()
        removed_count = 0

        # 清理构建任务
        if not task_type or task_type == "build":
            build_manager = BuildTaskManager()
            if days:
                # 清理指定天数前的任务
                from datetime import timedelta

                cutoff_time = datetime.now() - timedelta(days=days)

                # 获取所有任务
                all_tasks = build_manager.list_tasks(team_id=scoped_team_id)
                tasks_to_remove = [
                    task["task_id"]
                    for task in all_tasks
                    if task.get("created_at")
                    and datetime.fromisoformat(task["created_at"]) < cutoff_time
                    and (not status or task.get("status") == status)
                ]

                # 执行删除
                for task_id in tasks_to_remove:
                    build_manager.delete_task(task_id)
                    removed_count += 1
            elif status:
                # 清理指定状态的任务
                tasks_to_remove = [
                    task["task_id"]
                    for task in build_manager.list_tasks(
                        status=status, team_id=scoped_team_id
                    )
                ]

                # 执行删除
                for task_id in tasks_to_remove:
                    build_manager.delete_task(task_id)
                    removed_count += 1
            elif not days and not status:
                # 清理全部（只清理非运行中的任务）
                all_tasks = build_manager.list_tasks(team_id=scoped_team_id)
                tasks_to_remove = [
                    task["task_id"]
                    for task in all_tasks
                    if task.get("status") not in ["running", "pending"]
                ]

                # 执行删除
                for task_id in tasks_to_remove:
                    build_manager.delete_task(task_id)
                    removed_count += 1

        # 清理导出任务
        if not task_type or task_type == "export":
            export_manager = ExportTaskManager()
            if days:
                # 清理指定天数前的任务
                from datetime import timedelta

                cutoff_time = datetime.now() - timedelta(days=days)

                # 获取所有任务
                all_tasks = export_manager.list_tasks(team_id=scoped_team_id)
                tasks_to_remove = [
                    task["task_id"]
                    for task in all_tasks
                    if task.get("created_at")
                    and datetime.fromisoformat(task["created_at"]) < cutoff_time
                    and (not status or task.get("status") == status)
                ]

                # 执行删除
                for task_id in tasks_to_remove:
                    export_manager.delete_task(task_id)
                    removed_count += 1
            elif status:
                # 清理指定状态的任务
                tasks_to_remove = [
                    task["task_id"]
                    for task in export_manager.list_tasks(
                        status=status, team_id=scoped_team_id
                    )
                ]

                # 执行删除
                for task_id in tasks_to_remove:
                    export_manager.delete_task(task_id)
                    removed_count += 1
            elif not days and not status:
                # 清理全部（只清理非运行中的任务）
                all_tasks = export_manager.list_tasks(team_id=scoped_team_id)
                tasks_to_remove = [
                    task["task_id"]
                    for task in all_tasks
                    if task.get("status") not in ["running", "pending"]
                ]

                # 执行删除
                for task_id in tasks_to_remove:
                    export_manager.delete_task(task_id)
                    removed_count += 1

        # 记录操作日志
        OperationLogger.log(
            username,
            "cleanup_tasks",
            {
                "removed_count": removed_count,
                "status": status,
                "days": days,
                "task_type": task_type,
            },
            team_id=scoped_team_id,
        )

        return JSONResponse(
            {
                "success": True,
                "removed_count": removed_count,
                "message": f"已清理 {removed_count} 个任务",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"清理任务失败: {str(e)}")


@router.get("/docker-build/stats")
async def get_docker_build_stats(request: Request):
    """获取 docker_build 目录的统计信息（容量、目录数量等）"""
    try:
        cache_manager = StatsCacheManager(BUILD_DIR)
        return cache_manager.get_build_dir_stats()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取构建目录统计失败: {str(e)}")


def _check_cache_options(steps):
    from backend.dependency_cache import validate
    if isinstance(steps, dict) and "cache" in steps:
        try:
            validate(steps["cache"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.get("/dependency-caches")
def dependency_caches(request: Request, team_id: str):
    from backend import dependency_cache as cache
    from backend.database import get_db_session
    from backend.models import AgentHost, Pipeline
    username = require_auth(request)
    with get_db_session() as db:
        team = resolve_team_scope_from_request(db, username, team_id)
        member = require_team_member(db, team, get_user_id_by_username(db, username))
        nodes = {h.host_id: h.name for h in db.query(AgentHost).filter_by(team_id=team)}
        pipes = {p.pipeline_id: p.name for p in db.query(Pipeline).filter_by(team_id=team)}
        rows = []
        for row in cache.records(team):
            public = {k: row[k] for k in ("key", "ref", "node", "engine", "tools", "runs",
                                           "size", "used", "failed", "pipeline", "job", "project")}
            public.update(layers=row.get("layers"),
                          node_name=nodes.get(row["node"], "本机" if row["node"] == "local" else "离线节点"),
                          pipeline_name=pipes.get(row["pipeline"], "已删除" if row["pipeline"] else "手动构建"),
                          busy=row["busy"] > cache.time.time())
            rows.append(public)
        return dict(items=rows, manage=member.role in ("admin", "owner"),
                    days=int(cache.os.getenv("A2D_CACHE_DAYS", "30")),
                    types=cache.os.getenv("A2D_CACHE_TYPES", ""), disabled=cache.os.getenv("A2D_CACHE_DISABLED") == "1")


@router.delete("/dependency-caches/{key}")
def clear_dependency_cache(key: str, request: Request, team_id: str):
    from backend import dependency_cache as cache
    from backend.database import get_db_session
    username = require_auth(request)
    with get_db_session() as db:
        team = resolve_team_scope_from_request(db, username, team_id)
        require_team_admin(db, team, get_user_id_by_username(db, username))
    try:
        if key == "expired":
            return {"removed": cache.cleanup(team)}
        if cache.clear(key, team):
            return {"removed": 1}
    except (ValueError, OSError, cache.subprocess.SubprocessError):
        raise HTTPException(409, "无法安全清理缓存，请检查卷归属及使用状态")
    raise HTTPException(409, "缓存不存在或正在使用")


@router.get("/maintenance/cache-cleanup/status")
async def get_cache_cleanup_status(request: Request):
    """获取自动构建缓存清理状态（含最后一次清理摘要）"""
    require_auth(request)
    try:
        from backend.build_cache_cleaner import get_cleanup_status

        return get_cleanup_status()
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"获取自动清理状态失败: {str(e)}"
        )


@router.get("/exports/stats")
async def get_exports_stats(request: Request):
    """获取 exports 目录的统计信息（容量、文件数量等）"""
    try:
        cache_manager = StatsCacheManager(EXPORT_DIR)
        return cache_manager.get_export_dir_stats()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取导出目录统计失败: {str(e)}")


@router.get("/dashboard/stats")
async def get_dashboard_stats(
    request: Request,
    force_refresh: bool = Query(False, description="是否强制刷新缓存"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取仪表盘统计数据（带缓存）"""
    try:
        user_id = None
        if team_id:
            user_id = _resolve_user_id(request)
            from backend.database import get_db_session

            db = get_db_session()
            try:
                require_team_member(db, team_id, user_id)
            finally:
                db.close()
        return dashboard_cache.get_stats(
            team_id=team_id,
            user_id=user_id,
            force_refresh=force_refresh,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取仪表盘统计失败: {str(e)}")


@router.post("/exports/cleanup")
async def cleanup_exports_dir(
    request: Request,
    days: Optional[int] = Body(
        None, description="清理N天前的导出文件（不传则清理所有）"
    ),
    keep_tasks: bool = Body(True, description="是否保留任务元数据文件（tasks.json）"),
):
    """清理导出目录中的文件"""
    try:
        username = get_current_username(request)
        if username == "unknown":
            raise HTTPException(status_code=401, detail="未授权，请重新登录")

        if not os.path.exists(EXPORT_DIR):
            return JSONResponse(
                {
                    "success": True,
                    "message": "导出目录不存在，无需清理",
                    "removed_count": 0,
                    "freed_space_mb": 0,
                }
            )

        removed_count = 0
        freed_space = 0
        cutoff_time = None

        if days and days > 0:
            from datetime import datetime, timedelta

            cutoff_time = datetime.now() - timedelta(days=days)

        # 遍历导出目录
        for root, dirs, files in os.walk(EXPORT_DIR):
            for filename in files:
                # 如果保留任务元数据，跳过 tasks.json
                if keep_tasks and filename == "tasks.json":
                    continue

                file_path = os.path.join(root, filename)
                try:
                    # 检查文件修改时间
                    if cutoff_time:
                        file_mtime = datetime.fromtimestamp(os.path.getmtime(file_path))
                        if file_mtime > cutoff_time:
                            continue  # 文件未过期，跳过

                    file_size = os.path.getsize(file_path)
                    os.remove(file_path)
                    removed_count += 1
                    freed_space += file_size
                    print(f"✅ 清理导出文件: {file_path}")
                except Exception as e:
                    print(f"⚠️ 删除导出文件失败 ({file_path}): {e}")

            # 清理空目录（但保留根目录）
            if root != EXPORT_DIR:
                try:
                    if not os.listdir(root):
                        os.rmdir(root)
                        print(f"✅ 清理空目录: {root}")
                except Exception as e:
                    print(f"⚠️ 删除空目录失败 ({root}): {e}")

        freed_space_mb = round(freed_space / 1024 / 1024, 2)

        # 记录操作日志
        OperationLogger.log(
            username,
            "cleanup_exports",
            {
                "removed_count": removed_count,
                "freed_space_mb": freed_space_mb,
                "days": days,
            },
        )

        message = (
            f"成功清理了 {removed_count} 个文件，释放空间 {freed_space_mb} MB"
            if removed_count > 0
            else "没有需要清理的文件"
        )

        return JSONResponse(
            {
                "success": True,
                "message": message,
                "removed_count": removed_count,
                "freed_space_mb": freed_space_mb,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"清理导出目录失败: {str(e)}")


def force_remove_directory(dir_path: str) -> tuple[bool, str]:
    """
    强制删除目录（适用于Windows）
    返回: (是否成功, 错误信息)
    """
    import errno
    import stat
    import time
    import platform

    def handle_remove_readonly(func, path, exc):
        excvalue = exc[1]
        if func in (os.rmdir, os.remove, os.unlink) and excvalue.errno == errno.EACCES:
            try:
                os.chmod(path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                func(path)
            except Exception:
                raise

    try:
        # 首先尝试使用onerror回调删除
        shutil.rmtree(dir_path, onerror=handle_remove_readonly)

        # 等待文件系统更新
        for _ in range(5):
            time.sleep(0.1)
            if not os.path.exists(dir_path):
                return True, ""

        # 如果还存在，尝试手动删除
        if os.path.exists(dir_path):
            for root, dirs, files in os.walk(dir_path, topdown=False):
                for name in files:
                    file_path = os.path.join(root, name)
                    try:
                        os.chmod(file_path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                        os.remove(file_path)
                    except Exception as e:
                        print(f"⚠️ 删除文件失败 ({file_path}): {e}")
                for name in dirs:
                    dir_path_full = os.path.join(root, name)
                    try:
                        os.chmod(
                            dir_path_full, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO
                        )
                        os.rmdir(dir_path_full)
                    except Exception as e:
                        print(f"⚠️ 删除子目录失败 ({dir_path_full}): {e}")
            try:
                os.chmod(dir_path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                os.rmdir(dir_path)
            except Exception as e:
                # 最后尝试Windows系统命令
                if platform.system() == "Windows":
                    try:
                        import subprocess

                        result = subprocess.run(
                            ["cmd", "/c", "rmdir", "/s", "/q", dir_path],
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        if result.returncode != 0:
                            return (
                                False,
                                f"系统命令删除失败: {result.stderr or result.stdout}",
                            )
                    except Exception as sub_err:
                        return False, f"系统命令执行失败: {sub_err}"
                else:
                    return False, f"删除失败: {e}"

        # 最终验证
        time.sleep(0.2)
        if os.path.exists(dir_path):
            return False, "删除后目录仍然存在"

        return True, ""
    except Exception as e:
        import traceback

        return False, f"删除异常: {str(e)}\n{traceback.format_exc()}"


@router.post("/docker-build/cleanup")
async def cleanup_docker_build_dir(
    request: Request,
    keep_days: Optional[int] = Body(
        0, description="保留最近N天的构建上下文，0表示清空所有"
    ),
    cleanup_orphans_only: Optional[bool] = Body(
        False, description="仅清理异常文件夹（无对应任务的文件夹）"
    ),
):
    """清理 docker_build 目录中的构建上下文"""
    try:
        username = get_current_username(request)

        # 确保 BUILD_DIR 是绝对路径
        build_dir = os.path.abspath(BUILD_DIR)
        print(f"🔍 清理编译目录: {build_dir}")
        print(f"🔍 keep_days: {keep_days}")
        print(f"🔍 cleanup_orphans_only: {cleanup_orphans_only}")

        if not os.path.exists(build_dir):
            print(f"⚠️ 构建目录不存在: {build_dir}")
            return JSONResponse(
                {
                    "success": True,
                    "message": "构建目录不存在，无需清理",
                    "removed_count": 0,
                    "freed_space_mb": 0,
                }
            )

        removed_count = 0
        total_size = 0
        errors = []
        orphan_count = 0  # 异常文件夹计数

        # 获取所有有效任务的构建上下文路径集合
        valid_build_contexts = set()
        try:
            build_manager = BuildTaskManager()
            all_tasks = build_manager.list_tasks()
            for task in all_tasks:
                task_id = task.get("task_id")
                # 获取构建上下文路径（从 image_name 和 task_id 推导）
                image_name = task.get("image", "")
                if image_name:
                    build_context = os.path.join(
                        BUILD_DIR,
                        f"{image_name.replace('/', '_')}_{task_id[:8]}",
                    )
                    if build_context:
                        # 转换为绝对路径并规范化
                        abs_path = os.path.abspath(build_context)
                        valid_build_contexts.add(abs_path)
                        # 同时添加相对路径到 BUILD_DIR 的路径，以防匹配问题
                        if not os.path.isabs(build_context):
                            valid_build_contexts.add(os.path.abspath(build_context))
            print(f"🔍 找到 {len(valid_build_contexts)} 个有效任务的构建上下文")
            if len(valid_build_contexts) > 0:
                print(f"🔍 有效路径示例: {list(valid_build_contexts)[:3]}")
        except Exception as e:
            print(f"⚠️ 获取有效任务列表失败: {e}")

        # 如果仅清理异常文件夹
        if cleanup_orphans_only:
            print(f"🗑️ 开始清理异常文件夹...")
            try:
                items = os.listdir(build_dir)
                print(f"🔍 找到 {len(items)} 个项目")
            except Exception as e:
                print(f"❌ 无法列出目录内容: {e}")
                raise HTTPException(
                    status_code=500, detail=f"无法访问构建目录: {str(e)}"
                )

            for item in items:
                item_path = os.path.join(build_dir, item)
                if not os.path.isdir(item_path):
                    continue

                # 跳过 tasks 目录（任务元数据目录）
                if item == "tasks":
                    continue

                abs_item_path = os.path.abspath(item_path)
                # 尝试多种路径匹配方式
                is_valid = (
                    abs_item_path in valid_build_contexts
                    or item_path in valid_build_contexts
                    or os.path.normpath(abs_item_path)
                    in {os.path.normpath(p) for p in valid_build_contexts}
                )

                # 只清理异常文件夹
                if not is_valid:
                    orphan_count += 1
                    print(f"⚠️ 发现异常文件夹（无对应任务）: {item_path}")
                    try:
                        # 检查目录是否存在
                        if not os.path.exists(item_path):
                            print(f"⏭️ 目录不存在，跳过: {item_path}")
                            continue

                        # 计算目录大小
                        dir_size = 0
                        try:
                            dir_size = sum(
                                os.path.getsize(os.path.join(dirpath, filename))
                                for dirpath, dirnames, filenames in os.walk(item_path)
                                for filename in filenames
                            )
                        except Exception as size_err:
                            print(f"⚠️ 计算目录大小失败 ({item_path}): {size_err}")

                        total_size += dir_size

                        # 删除目录
                        print(f"🗑️ 正在删除目录: {item_path}")
                        success, error_detail = force_remove_directory(item_path)

                        if success:
                            removed_count += 1
                            print(f"✅ 成功清理异常文件夹: {item_path}")
                        else:
                            error_msg = (
                                f"清理异常文件夹失败 ({item_path}): {error_detail}"
                            )
                            print(f"❌ {error_msg}")
                            errors.append(error_msg)
                    except Exception as e:
                        import traceback

                        error_detail = traceback.format_exc()
                        error_msg = (
                            f"清理异常文件夹失败 ({item_path}): {e}\n{error_detail}"
                        )
                        print(f"❌ {error_msg}")
                        errors.append(error_msg)

        # 如果 keep_days 为 0，清空所有目录
        elif keep_days == 0:
            print(f"🗑️ 开始清空所有目录...")
            # 遍历构建目录，删除所有
            try:
                items = os.listdir(build_dir)
                print(f"🔍 找到 {len(items)} 个项目")
            except Exception as e:
                print(f"❌ 无法列出目录内容: {e}")
                raise HTTPException(
                    status_code=500, detail=f"无法访问构建目录: {str(e)}"
                )

            for item in items:
                item_path = os.path.join(build_dir, item)
                if not os.path.isdir(item_path):
                    print(f"⏭️ 跳过非目录项: {item}")
                    continue

                # 跳过 tasks 目录（任务元数据目录）
                if item == "tasks":
                    continue

                try:
                    abs_item_path = os.path.abspath(item_path)
                    is_valid = abs_item_path in valid_build_contexts

                    if not is_valid:
                        orphan_count += 1
                        print(f"⚠️ 发现异常文件夹（无对应任务）: {item_path}")

                    print(f"🗑️ 正在删除: {item_path}")
                    # 计算目录大小
                    dir_size = 0
                    try:
                        for dirpath, dirnames, filenames in os.walk(item_path):
                            for filename in filenames:
                                file_path = os.path.join(dirpath, filename)
                                try:
                                    dir_size += os.path.getsize(file_path)
                                except Exception as e:
                                    print(f"⚠️ 无法获取文件大小 ({file_path}): {e}")
                    except Exception as e:
                        print(f"⚠️ 遍历目录失败 ({item_path}): {e}")

                    total_size += dir_size

                    # 删除目录
                    print(f"🗑️ 正在删除目录: {item_path}")
                    success, error_detail = force_remove_directory(item_path)

                    if success:
                        removed_count += 1
                        print(f"✅ 成功删除: {item_path}")
                    else:
                        error_msg = f"清理目录失败 ({item_path}): {error_detail}"
                        print(f"❌ {error_msg}")
                        errors.append(error_msg)
                except Exception as e:
                    import traceback

                    error_detail = traceback.format_exc()
                    error_msg = f"清理构建上下文失败 ({item_path}): {e}\n{error_detail}"
                    print(f"❌ {error_msg}")
                    errors.append(error_msg)
        else:
            # 计算截止时间，清理指定天数前的目录
            from datetime import timedelta

            cutoff_time = datetime.now() - timedelta(days=keep_days)

            # 遍历构建目录
            for item in os.listdir(build_dir):
                item_path = os.path.join(build_dir, item)
                if not os.path.isdir(item_path):
                    continue

                # 跳过 tasks 目录（任务元数据目录）
                if item == "tasks":
                    continue

                abs_item_path = os.path.abspath(item_path)
                # 尝试多种路径匹配方式
                is_valid = (
                    abs_item_path in valid_build_contexts
                    or item_path in valid_build_contexts
                    or os.path.normpath(abs_item_path)
                    in {os.path.normpath(p) for p in valid_build_contexts}
                )

                # 异常文件夹无论时间如何都要清理
                if not is_valid:
                    orphan_count += 1
                    print(f"⚠️ 发现异常文件夹（无对应任务）: {item_path}")
                    try:
                        # 检查目录是否存在
                        if not os.path.exists(item_path):
                            print(f"⏭️ 目录不存在，跳过: {item_path}")
                            continue

                        # 计算目录大小
                        dir_size = 0
                        try:
                            dir_size = sum(
                                os.path.getsize(os.path.join(dirpath, filename))
                                for dirpath, dirnames, filenames in os.walk(item_path)
                                for filename in filenames
                            )
                        except Exception as size_err:
                            print(f"⚠️ 计算目录大小失败 ({item_path}): {size_err}")
                        total_size += dir_size

                        # 删除目录
                        print(f"🗑️ 正在删除异常文件夹: {item_path}")
                        success, error_detail = force_remove_directory(item_path)

                        if success:
                            removed_count += 1
                            print(f"✅ 清理异常文件夹: {item_path}")
                        else:
                            error_msg = (
                                f"清理异常文件夹失败 ({item_path}): {error_detail}"
                            )
                            print(f"❌ {error_msg}")
                            errors.append(error_msg)
                    except Exception as e:
                        import traceback

                        error_detail = traceback.format_exc()
                        error_msg = (
                            f"清理异常文件夹失败 ({item_path}): {e}\n{error_detail}"
                        )
                        print(f"❌ {error_msg}")
                        errors.append(error_msg)
                    continue  # 异常文件夹已处理，跳过时间检查

                # 对于有效文件夹，检查是否超过保留天数
                try:
                    mtime = os.path.getmtime(item_path)
                    is_old = mtime < cutoff_time.timestamp()

                    # 超过保留天数的有效文件夹也要清理
                    if is_old:
                        # 计算目录大小
                        dir_size = 0
                        try:
                            dir_size = sum(
                                os.path.getsize(os.path.join(dirpath, filename))
                                for dirpath, dirnames, filenames in os.walk(item_path)
                                for filename in filenames
                            )
                        except Exception as size_err:
                            print(f"⚠️ 计算目录大小失败 ({item_path}): {size_err}")
                        total_size += dir_size

                        # 删除目录
                        print(f"🗑️ 正在删除目录（超过保留天数）: {item_path}")
                        success, error_detail = force_remove_directory(item_path)

                        if success:
                            removed_count += 1
                            print(f"✅ 清理目录（超过保留天数）: {item_path}")
                        else:
                            error_msg = f"清理目录失败 ({item_path}): {error_detail}"
                            print(f"❌ {error_msg}")
                            errors.append(error_msg)
                except Exception as e:
                    import traceback

                    error_detail = traceback.format_exc()
                    error_msg = f"清理构建上下文失败 ({item_path}): {e}\n{error_detail}"
                    print(f"❌ {error_msg}")
                    errors.append(error_msg)

        # 记录操作日志
        try:
            OperationLogger.log(
                username=username,
                operation="清理构建上下文",
                details={
                    "removed_count": removed_count,
                    "freed_space_mb": round(total_size / 1024 / 1024, 2),
                },
            )
        except Exception as log_error:
            print(f"⚠️ 记录操作日志失败: {log_error}")

        freed_space_mb = round(total_size / 1024 / 1024, 2)
        message = f"成功清理了 {removed_count} 个目录，释放空间 {freed_space_mb} MB"
        if orphan_count > 0:
            message += f"（其中 {orphan_count} 个异常文件夹）"

        if errors:
            message += f"\n警告: {len(errors)} 个目录清理失败"
            print(f"⚠️ 清理过程中有错误: {errors}")

        print(f"✅ 清理完成: {message}")

        return JSONResponse(
            {
                "success": True,
                "removed_count": removed_count,
                "freed_space_mb": freed_space_mb,
                "message": message,
                "errors": errors if errors else None,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        error_trace = traceback.format_exc()
        print(f"❌ 清理构建上下文异常: {e}")
        print(f"错误堆栈:\n{error_trace}")
        raise HTTPException(status_code=500, detail=f"清理构建上下文失败: {str(e)}")


@router.get("/get-logs")
async def get_logs(build_id: str = Query(...)):
    """获取构建日志（兼容旧接口）"""
    try:
        # 尝试作为 task_id 获取
        task_manager = BuildTaskManager()
        logs = task_manager.get_logs(build_id)
        if logs:
            return PlainTextResponse(logs)
        # 回退到旧的日志系统
        manager = BuildManager()
        logs = manager.get_logs(build_id)
        log_text = "".join(logs) if isinstance(logs, list) else str(logs)
        return PlainTextResponse(log_text)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取日志失败: {str(e)}")


# === 镜像相关 ===
@router.post("/suggest-image-name")
async def suggest_image_name(jar_file: UploadFile = File(...)):
    """根据文件名建议镜像名称"""
    try:
        app_filename = jar_file.filename
        if not app_filename:
            raise HTTPException(status_code=400, detail="未找到文件")

        # 使用激活仓库的 registry_prefix
        active_registry = get_active_registry()
        base_name = active_registry.get("registry_prefix", "")
        suggested_name = generate_image_name(base_name, app_filename)

        return JSONResponse({"suggested_imagename": suggested_name})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"生成镜像名失败: {str(e)}")


@router.post("/export-image")
async def create_export_task(
    request: Request,
    image: str = Body(..., description="镜像名称"),
    tag: str = Body("latest", description="镜像标签"),
    compress: str = Body("none", description="压缩格式: none, gzip"),
    registry: Optional[str] = Body(None, description="仓库名称（用于获取认证信息）"),
    use_local: bool = Body(False, description="是否使用本地仓库（不执行 pull）"),
    team_id: Optional[str] = Body(None, description="当前团队 ID"),
):
    """创建导出任务"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
            user_id = get_user_id_by_username(db, username)
        finally:
            db.close()
        if not DOCKER_AVAILABLE:
            raise HTTPException(
                status_code=503, detail="Docker 服务不可用，无法导出镜像"
            )

        image_name = image.strip()
        tag_name = tag.strip()

        if not image_name:
            raise HTTPException(status_code=400, detail="缺少 image 参数")

        # 如果镜像名包含标签，分离出来
        if ":" in image_name and not tag:
            image_name, inferred_tag = image_name.rsplit(":", 1)
            if inferred_tag:
                tag_name = inferred_tag

        # 验证和清理镜像名称（检查格式，移除协议前缀等）
        try:
            image_name = validate_and_clean_image_name(image_name)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        # 创建导出任务
        task_manager = ExportTaskManager()
        task_id = task_manager.create_task(
            image=image_name,
            tag=tag_name,
            compress=compress,
            registry=registry,
            use_local=use_local,
            team_id=scoped_team_id,
            created_by=user_id,
        )

        # 记录操作日志
        OperationLogger.log(
            username,
            "export",
            {
                "task_id": task_id,
                "image": f"{image_name}:{tag_name}",
                "compress": compress,
            },
            team_id=scoped_team_id,
        )

        return JSONResponse(
            {
                "task_id": task_id,
                "message": "导出任务已创建，请到任务清单查看进度",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建导出任务失败: {str(e)}")


@router.get("/export-tasks")
async def list_export_tasks(
    request: Request,
    status: Optional[str] = Query(
        None, description="任务状态过滤: pending, running, completed, failed"
    ),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取导出任务列表"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
            user_id = get_user_id_by_username(db, username)
        finally:
            db.close()
        task_manager = ExportTaskManager()
        tasks = task_manager.list_tasks(
            status=status, team_id=scoped_team_id, user_id=user_id
        )
        return JSONResponse({"tasks": tasks})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务列表失败: {str(e)}")


@router.get("/export-tasks/{task_id}")
async def get_export_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """获取导出任务详情"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_export_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        task_manager = ExportTaskManager()
        task = task_manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return JSONResponse({"task": task})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务详情失败: {str(e)}")


@router.get("/export-tasks/{task_id}/download")
async def download_export_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """下载导出任务的文件"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_export_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        task_manager = ExportTaskManager()
        task = task_manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")

        if task["status"] != "completed":
            raise HTTPException(
                status_code=400, detail=f"任务尚未完成，当前状态: {task['status']}"
            )

        file_path = task_manager.get_task_file_path(task_id)

        # 确定文件类型
        if file_path.endswith(".gz"):
            content_type = "application/gzip"
        else:
            content_type = "application/x-tar"

        # 生成下载文件名
        image = task["image"]
        tag = task["tag"]
        compress = task["compress"]
        filename = f"{image.replace('/', '_')}-{tag}.tar"
        if compress.lower() in ("gzip", "gz", "tgz", "1", "true", "yes"):
            filename += ".gz"

        return FileResponse(
            file_path,
            media_type=content_type,
            filename=filename,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"下载失败: {str(e)}")


@router.post("/export-tasks/{task_id}/stop")
async def stop_export_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """停止导出任务"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_export_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        task_manager = ExportTaskManager()
        if task_manager.stop_task(task_id):
            OperationLogger.log(username, "stop_export_task", {"task_id": task_id})
            return JSONResponse({"success": True, "message": "任务已停止"})
        else:
            raise HTTPException(
                status_code=400,
                detail="任务不存在或无法停止（只有运行中或等待中的任务才能停止）",
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"停止任务失败: {str(e)}")


@router.post("/export-tasks/{task_id}/retry")
async def retry_export_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """重试导出任务（失败或停止的任务可以重试）"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_export_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        task_manager = ExportTaskManager()
        if task_manager.retry_task(task_id, created_by=user_id):
            OperationLogger.log(username, "retry_export_task", {"task_id": task_id})
            return JSONResponse({"success": True, "message": "任务已重新启动"})
        else:
            raise HTTPException(
                status_code=400,
                detail="任务不存在或无法重试（只有失败或停止的任务才能重试）",
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重试任务失败: {str(e)}")


@router.delete("/export-tasks/{task_id}")
async def delete_export_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """删除导出任务（只有停止、完成或失败的任务才能删除）"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_export_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        task_manager = ExportTaskManager()
        task = task_manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")

        status = task.get("status")
        if status not in ("stopped", "completed", "failed"):
            raise HTTPException(
                status_code=400,
                detail=f"无法删除任务：只有停止、完成或失败的任务才能删除（当前状态: {status}）",
            )

        success = task_manager.delete_task(task_id)
        if not success:
            raise HTTPException(status_code=404, detail="任务不存在")

        # 记录操作日志
        if task:
            OperationLogger.log(
                username,
                "delete_export_task",
                {
                    "task_id": task_id,
                    "image": task.get("image"),
                    "tag": task.get("tag"),
                },
            )

        return JSONResponse({"message": "任务已删除"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除任务失败: {str(e)}")


@router.get("/messages")
async def get_messages(request: Request, team_id: str, count_only: bool = False):
    from backend.database import get_db_session
    from backend.inbox import inbox

    username = require_auth(request)
    with get_db_session() as db:
        return inbox(db, username, team_id, count_only=count_only)


class MessageReadRequest(BaseModel):
    ids: List[str]


@router.post("/messages/read")
async def mark_messages_read(request: Request, team_id: str, body: MessageReadRequest):
    from backend.database import get_db_session
    from backend.inbox import inbox

    username = require_auth(request)
    if len(body.ids) > 200:
        raise HTTPException(status_code=400, detail="一次最多标记 200 条消息")
    with get_db_session() as db:
        return inbox(db, username, team_id, mark=body.ids)


# === 镜像迁移 ===
@router.post("/team-approval-requests")
async def create_team_approval_request(
    request: Request,
    body: TeamApprovalCreateRequest,
    team_id: Optional[str] = Query(None),
):
    """Create a generic team approval request."""
    try:
        from backend.database import get_db_session
        from backend.team_approval_manager import TeamApprovalManager

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, team_id or body.team_id
            )
            user_id = get_user_id_by_username(db, username)
            require_team_member(db, scoped_team_id, user_id)
        finally:
            db.close()

        manager = TeamApprovalManager()
        if body.request_type in ("image_tag", "image_migration"):
            from backend.migration_manager import MigrationTaskManager, build_registry_image_ref
            from backend.team_approval_manager import APPROVAL_HANDLERS

            handler = APPROVAL_HANDLERS.get(body.request_type)
            cleaned_payload = handler["validate_payload"](body.payload or {})
            if not _registry_write_requires_approval(
                cleaned_payload["target_registry_name"], scoped_team_id, user_id
            ):
                source_image = build_registry_image_ref(
                    cleaned_payload["source_image"],
                    cleaned_payload["source_registry_name"],
                    scoped_team_id,
                    user_id,
                )
                target_image = build_registry_image_ref(
                    cleaned_payload["target_image"],
                    cleaned_payload["target_registry_name"],
                    scoped_team_id,
                    user_id,
                )
                task_manager = MigrationTaskManager()
                task_id = task_manager.create_task(
                    task_name=body.title or handler["title"](cleaned_payload),
                    source_image=source_image,
                    target_image=target_image,
                    source_registry_name=cleaned_payload["source_registry_name"],
                    target_registry_name=cleaned_payload["target_registry_name"],
                    team_id=scoped_team_id,
                    created_by=user_id,
                    execute_now=True,
                )
                return JSONResponse(
                    {
                        "success": True,
                        "approval_required": False,
                        "task_id": task_id,
                        "task": task_manager.get_task(task_id),
                    }
                )
        request_id = manager.create_request(
            team_id=scoped_team_id,
            request_type=body.request_type,
            payload=body.payload,
            requested_by=user_id,
            title=body.title,
        )
        approval_request = manager.get_request(request_id)
        if body.request_type in ("image_tag", "image_migration"):
            _bind_image_approval_task(approval_request, user_id=user_id)
            approval_request = manager.get_request(request_id)
        OperationLogger.log(
            username,
            "create_team_approval_request",
            {"request_id": request_id, "request_type": body.request_type},
        )
        task_id = (approval_request.get("result") or {}).get("migration_task_id")
        task = None
        if task_id:
            from backend.migration_manager import MigrationTaskManager

            task = MigrationTaskManager().get_task(task_id)
        return JSONResponse(
            {
                "success": True,
                "request_id": request_id,
                "request": approval_request,
                "task_id": task_id,
                "task": task,
            }
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建团队申请失败: {str(e)}")


@router.get("/team-approval-requests")
async def list_team_approval_requests(
    request: Request,
    team_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    request_type: Optional[str] = Query(None),
):
    """List team approval requests."""
    try:
        from backend.database import get_db_session
        from backend.team_approval_manager import TeamApprovalManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            member = require_team_member(db, scoped_team_id, user_id)
            requested_by = None if member.role in ("owner", "admin") else user_id
        finally:
            db.close()

        requests = TeamApprovalManager().list_requests(
            team_id=scoped_team_id,
            status=status,
            request_type=request_type,
            requested_by=requested_by,
        )
        return JSONResponse({"requests": requests})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取团队申请失败: {str(e)}")


@router.get("/team-approval-requests/{request_id}")
async def get_team_approval_request(
    request_id: str,
    request: Request,
    team_id: Optional[str] = Query(None),
):
    """Get one team approval request."""
    try:
        from backend.database import get_db_session
        from backend.models import TeamApprovalRequest
        from backend.team_approval_manager import TeamApprovalManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            member = require_team_member(db, scoped_team_id, user_id)
            row = (
                db.query(TeamApprovalRequest)
                .filter(TeamApprovalRequest.request_id == request_id)
                .first()
            )
            if not row:
                raise HTTPException(status_code=404, detail="申请不存在")
            if row.team_id != scoped_team_id:
                raise HTTPException(status_code=403, detail="无权访问该团队申请")
            if member.role not in ("owner", "admin") and row.requested_by != user_id:
                raise HTTPException(status_code=403, detail="无权访问该团队申请")
        finally:
            db.close()

        item = TeamApprovalManager().get_request(request_id)
        return JSONResponse({"request": item})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取团队申请详情失败: {str(e)}")


@router.post("/team-approval-requests/{request_id}/approve")
async def approve_team_approval_request(
    request_id: str,
    request: Request,
    body: TeamApprovalReviewRequest = Body(default=TeamApprovalReviewRequest()),
    team_id: Optional[str] = Query(None),
):
    """Approve a team request and run its handler."""
    try:
        from backend.database import get_db_session
        from backend.models import TeamApprovalRequest
        from backend.team_approval_manager import TeamApprovalManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_team_admin(db, scoped_team_id, user_id)
            row = (
                db.query(TeamApprovalRequest)
                .filter(TeamApprovalRequest.request_id == request_id)
                .first()
            )
            if not row:
                raise HTTPException(status_code=404, detail="申请不存在")
            if row.team_id != scoped_team_id:
                raise HTTPException(status_code=403, detail="无权审批该团队申请")
        finally:
            db.close()

        item = TeamApprovalManager().approve_request(
            request_id,
            reviewer_id=user_id,
            review_note=body.review_note,
        )
        OperationLogger.log(
            username,
            "approve_team_approval_request",
            {"request_id": request_id},
        )
        return JSONResponse({"success": True, "request": item})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"同意团队申请失败: {str(e)}")


@router.post("/team-approval-requests/{request_id}/reject")
async def reject_team_approval_request(
    request_id: str,
    request: Request,
    body: TeamApprovalReviewRequest = Body(default=TeamApprovalReviewRequest()),
    team_id: Optional[str] = Query(None),
):
    """Reject a team request."""
    try:
        from backend.database import get_db_session
        from backend.models import TeamApprovalRequest
        from backend.team_approval_manager import TeamApprovalManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_team_admin(db, scoped_team_id, user_id)
            row = (
                db.query(TeamApprovalRequest)
                .filter(TeamApprovalRequest.request_id == request_id)
                .first()
            )
            if not row:
                raise HTTPException(status_code=404, detail="申请不存在")
            if row.team_id != scoped_team_id:
                raise HTTPException(status_code=403, detail="无权审批该团队申请")
        finally:
            db.close()

        item = TeamApprovalManager().reject_request(
            request_id,
            reviewer_id=user_id,
            review_note=body.review_note,
        )
        OperationLogger.log(
            username,
            "reject_team_approval_request",
            {"request_id": request_id},
        )
        return JSONResponse({"success": True, "request": item})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"驳回团队申请失败: {str(e)}")


@router.get("/migration-tasks")
async def list_migration_tasks(
    request: Request,
    team_id: Optional[str] = Query(None, description="按团队过滤"),
    status: Optional[str] = Query(None, description="状态过滤"),
):
    """列出镜像迁移任务"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
            user_id = get_user_id_by_username(db, username)
            member = require_team_member(db, scoped_team_id, user_id)
            created_by = None if member.role in ("owner", "admin") else user_id
        finally:
            db.close()
        manager = MigrationTaskManager()
        tasks = manager.list_tasks(
            team_id=scoped_team_id, status=status, created_by=created_by
        )
        return JSONResponse({"tasks": tasks})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取迁移任务列表失败: {str(e)}")


@router.get("/migration-tasks/{task_id}")
async def get_migration_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None),
):
    """获取镜像迁移任务详情"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_migration_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        task = MigrationTaskManager().get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return JSONResponse({"task": task})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务详情失败: {str(e)}")


@router.post("/migration-tasks/test-source-image")
async def test_migration_source_image(
    request: Request,
    body: MigrationTestSourceImageRequest,
    team_id: Optional[str] = Query(None),
):
    """检测源镜像在远程仓库是否存在（非仓库连通性测试）"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import test_source_image_availability

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, team_id
            )
            user_id = get_user_id_by_username(db, username)
        finally:
            db.close()

        result = test_source_image_availability(
            body.source_image,
            body.source_registry_name,
            scoped_team_id,
            user_id,
        )
        return JSONResponse(result, status_code=200)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"检测源镜像失败: {str(e)}")


@router.post("/migration-tasks")
async def create_migration_task(
    request: Request,
    body: MigrationTaskCreateRequest,
    team_id: Optional[str] = Query(None),
):
    """创建镜像迁移任务"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request_with_fallback(
                db, username, team_id or body.team_id
            )
            user_id = get_user_id_by_username(db, username)
            if _migration_schedule_requested(
                body.schedule_enabled, body.schedule_cron
            ):
                require_team_admin(db, scoped_team_id, user_id)
            target_needs_approval = _registry_write_requires_approval(
                body.target_registry_name, scoped_team_id, user_id
            )
            if target_needs_approval and (
                body.execute_now
                or _migration_schedule_requested(
                    body.schedule_enabled, body.schedule_cron
                )
            ):
                approval_request = _create_migration_approval_request(
                    team_id=scoped_team_id,
                    user_id=user_id,
                    task_name=body.task_name,
                    source_registry_name=body.source_registry_name,
                    source_image=body.source_image,
                    target_registry_name=body.target_registry_name,
                    target_image=body.target_image,
                    schedule_cron=body.schedule_cron,
                    schedule_enabled=body.schedule_enabled,
                )
                OperationLogger.log(
                    username,
                    "create_migration_approval_request",
                    {"request_id": approval_request.get("request_id")},
                )
                return _approval_required_response(approval_request)
        finally:
            db.close()

        manager = MigrationTaskManager()
        task_id = manager.create_task(
            task_name=body.task_name,
            source_image=body.source_image,
            target_image=body.target_image,
            source_registry=body.source_registry,
            source_registry_name=body.source_registry_name,
            source_username=body.source_username,
            source_password=body.source_password,
            target_registry=body.target_registry,
            target_registry_name=body.target_registry_name,
            target_username=body.target_username,
            target_password=body.target_password,
            schedule_cron=body.schedule_cron,
            schedule_enabled=body.schedule_enabled,
            team_id=scoped_team_id,
            created_by=user_id,
            execute_now=body.execute_now,
        )
        OperationLogger.log(
            username,
            "create_migration_task",
            {"task_id": task_id, "source_image": body.source_image},
        )
        return JSONResponse(
            {"success": True, "task_id": task_id, "task": manager.get_task(task_id)}
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建迁移任务失败: {str(e)}")


@router.put("/migration-tasks/{task_id}")
async def update_migration_task(
    task_id: str,
    request: Request,
    body: MigrationTaskUpdateRequest,
    team_id: Optional[str] = Query(None),
):
    """更新镜像迁移任务配置"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            task = require_migration_task_in_team(
                db, user_id, task_id, scoped_team_id
            )
            if getattr(task, "approval_request_id", None):
                raise HTTPException(
                    status_code=400,
                    detail="该任务已绑定审批申请，不能编辑；如需变更请重新提交任务",
                )
            payload = body.model_dump(exclude_unset=True)
            schedule_field_present = _migration_schedule_payload_has_field(payload)
            existing_has_schedule = bool(task.schedule_enabled) or bool(
                (task.schedule_cron or "").strip()
            )
            if schedule_field_present and (
                existing_has_schedule
                or _migration_schedule_payload_sets_timer(payload)
            ):
                require_team_admin(db, scoped_team_id, user_id)
            effective_target_registry = payload.get(
                "target_registry_name", task.target_registry_name
            )
            effective_schedule_enabled = payload.get(
                "schedule_enabled", bool(task.schedule_enabled)
            )
            effective_schedule_cron = payload.get(
                "schedule_cron", task.schedule_cron or ""
            )
            if (
                _migration_schedule_requested(
                    bool(effective_schedule_enabled), effective_schedule_cron
                )
                and _registry_write_requires_approval(
                    effective_target_registry, scoped_team_id, user_id
                )
                and not getattr(task, "approval_request_id", None)
            ):
                approval_request = _create_migration_approval_request(
                    team_id=scoped_team_id,
                    user_id=user_id,
                    task_name=payload.get("task_name", task.task_name or ""),
                    source_registry_name=payload.get(
                        "source_registry_name", task.source_registry_name
                    ),
                    source_image=payload.get("source_image", task.source_image),
                    target_registry_name=effective_target_registry,
                    target_image=payload.get("target_image", task.target_image),
                    schedule_cron=effective_schedule_cron,
                    schedule_enabled=bool(effective_schedule_enabled),
                )
                OperationLogger.log(
                    username,
                    "create_migration_approval_request",
                    {"request_id": approval_request.get("request_id")},
                )
                return _approval_required_response(approval_request)
        finally:
            db.close()

        if not MigrationTaskManager().update_task(task_id, **payload):
            raise HTTPException(status_code=404, detail="任务不存在")
        OperationLogger.log(username, "update_migration_task", {"task_id": task_id})
        return JSONResponse(
            {
                "success": True,
                "task": MigrationTaskManager().get_task(task_id),
            }
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新迁移任务失败: {str(e)}")


@router.delete("/migration-tasks/{task_id}")
async def delete_migration_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None),
):
    """删除镜像迁移任务"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_migration_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()

        task = MigrationTaskManager().get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task.get("status") == "running":
            raise HTTPException(status_code=400, detail="任务运行中，无法删除")

        if not MigrationTaskManager().delete_task(task_id):
            raise HTTPException(status_code=400, detail="无法删除任务")

        OperationLogger.log(username, "delete_migration_task", {"task_id": task_id})
        return JSONResponse({"success": True, "message": "任务已删除"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除迁移任务失败: {str(e)}")


@router.post("/migration-tasks/{task_id}/execute")
async def execute_migration_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None),
):
    """手动触发镜像迁移"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            task_row = require_migration_task_in_team(db, user_id, task_id, scoped_team_id)
            if _registry_write_requires_approval(
                task_row.target_registry_name, scoped_team_id, user_id
            ):
                existing_approval = None
                if getattr(task_row, "approval_request_id", None):
                    from backend.team_approval_manager import TeamApprovalManager

                    existing_approval = TeamApprovalManager().get_request(
                        task_row.approval_request_id
                    )
                if existing_approval and existing_approval.get("status") in (
                    "pending",
                    "approved",
                    "running",
                ):
                    return _approval_required_response(existing_approval)
                approval_request = _create_migration_approval_request(
                    team_id=scoped_team_id,
                    user_id=user_id,
                    task_name=task_row.task_name or "",
                    source_registry_name=task_row.source_registry_name,
                    source_image=task_row.source_image,
                    target_registry_name=task_row.target_registry_name,
                    target_image=task_row.target_image,
                    existing_task_id=task_id,
                )
                OperationLogger.log(
                    username,
                    "create_migration_approval_request",
                    {"request_id": approval_request.get("request_id"), "task_id": task_id},
                )
                return _approval_required_response(approval_request)
        finally:
            db.close()

        if not MigrationTaskManager().execute_task(task_id, trigger_source="manual"):
            raise HTTPException(
                status_code=400,
                detail="任务不存在或正在执行中",
            )
        OperationLogger.log(username, "execute_migration_task", {"task_id": task_id})
        return JSONResponse(
            {
                "success": True,
                "message": "迁移任务已启动",
                "task": MigrationTaskManager().get_task(task_id),
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"启动迁移任务失败: {str(e)}")


@router.post("/migration-tasks/{task_id}/stop")
async def stop_migration_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None),
):
    """停止镜像迁移任务"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_migration_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()

        if not MigrationTaskManager().stop_task(task_id):
            raise HTTPException(
                status_code=400,
                detail="任务不存在或无法停止",
            )
        OperationLogger.log(username, "stop_migration_task", {"task_id": task_id})
        return JSONResponse({"success": True, "message": "任务已停止"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"停止迁移任务失败: {str(e)}")


@router.post("/migration-tasks/{task_id}/toggle-schedule")
async def toggle_migration_schedule(
    task_id: str,
    request: Request,
    body: MigrationToggleScheduleRequest = Body(default=MigrationToggleScheduleRequest()),
    team_id: Optional[str] = Query(None),
):
    """启用/禁用镜像迁移定时"""
    try:
        from backend.database import get_db_session
        from backend.migration_manager import MigrationTaskManager

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_migration_task_in_team(db, user_id, task_id, scoped_team_id)
            require_team_admin(db, scoped_team_id, user_id)
        finally:
            db.close()

        if not MigrationTaskManager().toggle_schedule(task_id, enabled=body.enabled):
            raise HTTPException(status_code=404, detail="任务不存在")
        task = MigrationTaskManager().get_task(task_id)
        OperationLogger.log(
            username,
            "toggle_migration_schedule",
            {"task_id": task_id, "schedule_enabled": task.get("schedule_enabled")},
        )
        return JSONResponse({"success": True, "task": task})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"切换定时失败: {str(e)}")


# === Compose 相关 ===
@router.post("/parse-compose")
async def parse_compose(request: ParseComposeRequest):
    """解析 Docker Compose 文件"""
    try:
        import yaml

        compose_doc = yaml.safe_load(request.content)

        def split_image_reference(reference: str):
            """分离镜像名和标签"""
            if not reference:
                return "", "latest"
            reference = reference.strip()

            # 处理 digest (格式: image@sha256:...)
            if "@" in reference:
                name, digest = reference.split("@", 1)
                return name.strip(), digest.strip()

            # 处理 tag (格式: image:tag)
            # 需要找到最后一个冒号，但要排除端口号的情况
            # 例如: registry.com:5000/image:tag
            colon_index = reference.rfind(":")
            if colon_index > 0:
                # 检查冒号前是否有斜杠（说明是 registry:port 格式）
                before_colon = reference[:colon_index]
                if "/" in before_colon:
                    # 有斜杠，说明是 registry:port/image:tag 格式
                    # 找到最后一个斜杠后的冒号
                    last_slash = before_colon.rfind("/")
                    if last_slash >= 0:
                        # 斜杠后的部分
                        after_slash = reference[last_slash + 1 :]
                        if ":" in after_slash:
                            # 分离镜像名和标签
                            name = reference[:colon_index]
                            tag = reference[colon_index + 1 :].strip()
                            # 如果 tag 为空，使用 latest
                            return name.strip(), tag if tag else "latest"

                # 没有斜杠或斜杠在冒号前，直接分离
                name = reference[:colon_index]
                tag = reference[colon_index + 1 :].strip()
                # 如果 tag 为空，使用 latest
                return name.strip(), tag if tag else "latest"

            # 检查是否以冒号结尾（格式: image:）
            if reference.endswith(":"):
                # 移除末尾的冒号，tag 使用 latest
                return reference[:-1].strip(), "latest"

            # 没有冒号，返回原镜像名和 latest
            return reference, "latest"

        # 提取镜像列表
        images = []
        if isinstance(compose_doc, dict):
            services = compose_doc.get("services", {})
            for service_name, service_config in services.items():
                if isinstance(service_config, dict):
                    image_ref = service_config.get("image", "")
                    if image_ref:
                        image_name, tag = split_image_reference(str(image_ref))
                        if image_name:
                            images.append(
                                {
                                    "service": service_name,
                                    "image": image_name,
                                    "tag": tag,
                                    "raw": image_ref,
                                }
                            )

        return JSONResponse({"images": images})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"解析 Compose 文件失败: {str(e)}")


# === 模板相关 ===
@router.get("/list-templates")
async def list_templates(
    http_request: Request,
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """列出所有可用模板（按成员权限过滤）"""
    try:
        from backend.template_manager import list_templates_for_user

        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
        finally:
            db.close()
        details = list_templates_for_user(user_id, scoped_team_id)
        details.sort(key=lambda item: natural_sort_key(item["name"]))
        return JSONResponse(details)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取模板列表失败: {str(e)}")


@router.get("/template-params")
async def get_template_params(
    http_request: Request,
    template: str = Query(..., description="模板名称"),
    project_type: Optional[str] = Query(None, description="项目类型"),
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """获取模板的参数列表"""
    try:
        from backend.template_manager import user_can_read_template_by_name

        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
        finally:
            db.close()
        if not user_can_read_template_by_name(user_id, scoped_team_id, template):
            raise HTTPException(status_code=403, detail="无权访问该模板")

        # 获取模板路径
        template_path = get_template_path(template, project_type)
        if not template_path or not os.path.exists(template_path):
            raise HTTPException(status_code=404, detail="模板不存在")

        # 读取模板内容
        with open(template_path, "r", encoding="utf-8") as f:
            content = f.read()

        # 解析参数（全局参数）
        all_params = parse_template_variables(content)

        # 解析服务阶段（多阶段构建）
        services, global_param_names = parse_dockerfile_services(content)

        # 区分全局参数和服务参数
        global_params = [p for p in all_params if p["name"] in global_param_names]
        # 服务参数已经在 services 中的 template_params 字段中

        return JSONResponse(
            {
                "template": template,
                "project_type": project_type,
                "params": global_params,  # 全局模板参数
                "services": services,  # 服务列表，每个服务可能包含 template_params
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"解析模板参数失败: {str(e)}")


@router.get("/project-types")
async def get_project_types_api():
    """获取项目类型字典列表"""
    try:
        project_types = get_project_types()
        return JSONResponse({"project_types": project_types})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取项目类型列表失败: {str(e)}")


@router.get("/templates")
async def get_template(
    http_request: Request,
    name: Optional[str] = Query(None),
    page: int = Query(1, ge=1, description="页码，从1开始"),
    page_size: int = Query(10, ge=1, le=1000, description="每页数量"),
    query: Optional[str] = Query(None, description="模糊搜索关键词，匹配模板名称、项目类型"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取模板详情或列表（支持分页和模糊查询，按成员权限过滤）"""
    try:
        from backend.template_manager import (
            get_template_record_by_name,
            list_templates_for_user,
            user_can_read_template_by_name,
        )

        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
        finally:
            db.close()

        if name:
            if not user_can_read_template_by_name(user_id, scoped_team_id, name):
                raise HTTPException(status_code=403, detail="无权访问该模板")

            templates = get_all_templates()
            if name not in templates:
                raise HTTPException(status_code=404, detail="模板不存在")

            template_path = templates[name]["path"]
            if not os.path.exists(template_path):
                raise HTTPException(status_code=404, detail="模板文件不存在")

            with open(template_path, "r", encoding="utf-8") as f:
                content = f.read()

            record = get_template_record_by_name(scoped_team_id, name)
            return JSONResponse(
                {
                    "name": name,
                    "content": content,
                    "type": templates[name]["type"],
                    "project_type": templates[name].get("project_type", "jar"),
                    "template_id": record.template_id if record else None,
                }
            )
        else:
            details = list_templates_for_user(
                user_id, scoped_team_id, query=query
            )
            details.sort(key=lambda item: natural_sort_key(item["name"]))

            if len(details) > 50:
                details = details[:50]

            total = len(details)
            start = (page - 1) * page_size
            end = start + page_size
            paginated_items = details[start:end]
            total_pages = (total + page_size - 1) // page_size if total > 0 else 0

            return JSONResponse(
                {
                    "items": paginated_items,
                    "total": total,
                    "page": page,
                    "page_size": page_size,
                    "total_pages": total_pages,
                    "builtin": sum(1 for d in details if d["type"] == "builtin"),
                    "user": sum(1 for d in details if d["type"] == "user"),
                }
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取模板失败: {str(e)}")


@router.post("/templates")
async def create_template(request: TemplateRequest, http_request: Request):
    """创建新模板"""
    try:
        username = get_current_username(http_request)
        name = request.name
        content = request.content
        project_type = request.project_type

        print(f"📝 创建模板请求: name={name}, project_type={project_type}")

        # 验证模板名称
        if not name or ".." in name or "/" in name:
            raise HTTPException(status_code=400, detail="非法模板名称")

        # 确定保存路径
        template_dir = os.path.join(USER_TEMPLATES_DIR, project_type)
        print(f"📁 模板目录: {template_dir}")
        os.makedirs(template_dir, exist_ok=True)

        template_path = os.path.join(template_dir, f"{name}.Dockerfile")
        print(f"💾 保存路径: {template_path}")

        if os.path.exists(template_path):
            raise HTTPException(status_code=400, detail="模板已存在")

        # 保存模板
        with open(template_path, "w", encoding="utf-8") as f:
            f.write(content)

        print(f"✅ 模板已保存: {template_path}")
        print(f"📊 文件大小: {os.path.getsize(template_path)} bytes")

        from backend.template_manager import create_template_record
        from backend.team_permissions import require_team_member

        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, request.team_id)
            require_team_member(db, scoped_team_id, user_id)
        finally:
            db.close()

        row = create_template_record(
            team_id=scoped_team_id,
            created_by=user_id,
            name=name,
            project_type=project_type,
            file_path=template_path,
        )

        # 记录操作日志
        OperationLogger.log(
            username, "template_create", {"name": name, "project_type": project_type}
        )

        return JSONResponse(
            {
                "message": "模板创建成功",
                "name": name,
                "template_id": row.template_id,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建模板失败: {str(e)}")


@router.put("/templates")
async def update_template(request: TemplateRequest, http_request: Request):
    """更新模板"""
    try:
        username = get_current_username(http_request)
        name = request.name
        content = request.content
        original_name = request.original_name or name  # 支持重命名
        old_project_type = (
            request.old_project_type or request.project_type
        )  # 使用旧的项目类型或当前项目类型

        templates = get_all_templates()

        # 查找原始模板：优先使用 old_project_type 来匹配
        template_info = None

        # 方法1: 如果提供了 old_project_type，直接通过路径查找
        if old_project_type:
            expected_path = os.path.join(
                USER_TEMPLATES_DIR, old_project_type, f"{original_name}.Dockerfile"
            )
            if os.path.exists(expected_path):
                template_info = {
                    "name": original_name,
                    "path": expected_path,
                    "type": "user",
                    "project_type": old_project_type,
                }

        # 方法2: 在 templates 字典中查找匹配的模板（名称和项目类型都匹配）
        if not template_info:
            for tpl_name, tpl_info in templates.items():
                if tpl_name == original_name:
                    # 如果提供了 old_project_type，必须匹配
                    if old_project_type:
                        if tpl_info.get("project_type") == old_project_type:
                            template_info = tpl_info
                            break
                    else:
                        # 如果没有提供 old_project_type，使用第一个匹配的
                        template_info = tpl_info
                        break

        if not template_info:
            error_msg = f"模板不存在: {original_name}"
            if old_project_type:
                error_msg += f" (项目类型: {old_project_type})"
            raise HTTPException(status_code=404, detail=error_msg)

        if template_info.get("type") == "builtin":
            raise HTTPException(status_code=403, detail="不能修改内置模板")

        from backend.template_manager import (
            get_template_record_by_name,
            update_template_record,
        )

        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, request.team_id)
        finally:
            db.close()

        record = get_template_record_by_name(scoped_team_id, original_name)
        if not record:
            raise HTTPException(status_code=404, detail="模板元数据不存在，请重新创建")

        old_path = template_info.get("path")
        if not old_path:
            # 如果路径不存在，根据项目类型和名称构建路径
            old_path = os.path.join(
                USER_TEMPLATES_DIR, old_project_type, f"{original_name}.Dockerfile"
            )

        # 确保旧文件存在
        if not os.path.exists(old_path):
            raise HTTPException(status_code=404, detail=f"模板文件不存在: {old_path}")

        # 如果项目类型改变或名称改变，需要移动/重命名文件
        if (
            request.old_project_type
            and request.old_project_type != request.project_type
        ):
            # 项目类型改变，需要移动文件
            new_dir = os.path.join(USER_TEMPLATES_DIR, request.project_type)
            os.makedirs(new_dir, exist_ok=True)
            new_path = os.path.join(new_dir, f"{name}.Dockerfile")

            # 保存到新位置
            with open(new_path, "w", encoding="utf-8") as f:
                f.write(content)

            # 删除旧文件
            if os.path.exists(old_path):
                os.remove(old_path)
        elif original_name != name:
            # 仅重命名
            new_path = os.path.join(os.path.dirname(old_path), f"{name}.Dockerfile")
            with open(new_path, "w", encoding="utf-8") as f:
                f.write(content)
            if os.path.exists(old_path) and old_path != new_path:
                os.remove(old_path)
        else:
            # 仅更新内容
            with open(old_path, "w", encoding="utf-8") as f:
                f.write(content)

        final_path = old_path
        if (
            request.old_project_type
            and request.old_project_type != request.project_type
        ):
            final_path = os.path.join(
                USER_TEMPLATES_DIR, request.project_type, f"{name}.Dockerfile"
            )
        elif original_name != name:
            final_path = os.path.join(os.path.dirname(old_path), f"{name}.Dockerfile")

        update_template_record(
            record.template_id,
            user_id,
            name=name,
            project_type=request.project_type,
            file_path=final_path,
        )

        # 记录操作日志
        OperationLogger.log(
            username,
            "template_update",
            {
                "name": name,
                "original_name": original_name,
                "project_type": request.project_type,
            },
        )

        return JSONResponse(
            {
                "message": "模板更新成功",
                "name": name,
                "template_id": record.template_id,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新模板失败: {str(e)}")


@router.delete("/templates")
async def delete_template(request: DeleteTemplateRequest, http_request: Request):
    """删除模板"""
    try:
        username = get_current_username(http_request)
        name = request.name
        templates = get_all_templates()

        if name not in templates:
            raise HTTPException(status_code=404, detail="模板不存在")

        template_info = templates[name]

        if template_info["type"] == "builtin":
            raise HTTPException(status_code=403, detail="不能删除内置模板")

        from backend.template_manager import (
            delete_template_record,
            get_template_record_by_name,
        )

        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, None)
        finally:
            db.close()

        record = get_template_record_by_name(scoped_team_id, name)
        if record:
            deleted = delete_template_record(record.template_id, user_id)
            if not deleted:
                raise HTTPException(status_code=404, detail="模板不存在")

        template_path = template_info["path"]

        # 删除文件
        if os.path.exists(template_path):
            os.remove(template_path)

        # 记录操作日志
        OperationLogger.log(
            username,
            "template_delete",
            {"name": name, "project_type": request.project_type},
        )

        return JSONResponse({"message": "模板删除成功", "name": name})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除模板失败: {str(e)}")


# === Docker 管理相关 ===
@router.get("/docker/info")
async def get_docker_info(
    force_refresh: bool = Query(False, description="是否强制刷新缓存")
):
    """获取 Docker 服务信息（带30分钟缓存）"""
    try:
        from backend.docker_info_cache import docker_info_cache

        # 使用缓存获取Docker信息
        info = await docker_inventory.read(("info", force_refresh),
            lambda: docker_info_cache.get_docker_info(force_refresh=force_refresh))

        # 添加缓存年龄信息
        cache_age = docker_info_cache.get_cache_age()
        if cache_age is not None:
            info["cache_age_seconds"] = int(cache_age)
            info["cache_age_minutes"] = round(cache_age / 60, 1)

        return JSONResponse(info)
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取Docker信息失败: {str(e)}")


@router.post("/docker/info/refresh")
async def refresh_docker_info(request: Request):
    """强制刷新Docker信息缓存"""
    try:
        username = get_current_username(request)
        from backend.docker_info_cache import docker_info_cache

        # 强制刷新缓存
        info = await docker_inventory.read(("info", True), docker_info_cache.refresh_cache)

        # 记录操作日志
        OperationLogger.log(
            username,
            "docker_info_refresh",
            {"cache_age_seconds": docker_info_cache.get_cache_age() or 0},
        )

        cache_age = docker_info_cache.get_cache_age()
        if cache_age is not None:
            info["cache_age_seconds"] = int(cache_age)
            info["cache_age_minutes"] = round(cache_age / 60, 1)

        return JSONResponse(
            {"success": True, "message": "Docker信息已刷新", "info": info}
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"刷新Docker信息失败: {str(e)}")


@router.get("/docker/images")
async def get_docker_images(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=1000),
    search: Optional[str] = Query(None, description="搜索镜像名称或标签"),
    tag_filter: Optional[str] = Query(None, description="过滤标签: latest, none"),
    poll: bool = False,
    force: bool = False,
    scope: str = Query("all", pattern="^(all|running|repository)$"),
):
    return await docker_inventory.listing("images", page, page_size, search, tag_filter, poll, force, scope)


class DeleteImageRequest(BaseModel):
    image_id: str


@router.delete("/docker/images")
async def delete_docker_image(request: DeleteImageRequest, http_request: Request):
    """删除 Docker 镜像"""
    try:
        username = get_current_username(http_request)
        from backend.handlers import docker_builder, DOCKER_AVAILABLE

        if not DOCKER_AVAILABLE or not docker_builder:
            raise HTTPException(status_code=503, detail="Docker 服务不可用")

        if not hasattr(docker_builder, "client") or not docker_builder.client:
            raise HTTPException(status_code=503, detail="Docker 客户端不可用")

        try:
            docker_builder.client.images.remove(request.image_id, force=True)
            OperationLogger.log(
                username, "docker_image_delete", {"image_id": request.image_id}
            )
            return JSONResponse({"message": "镜像已删除"})
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"删除镜像失败: {str(e)}")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除镜像失败: {str(e)}")


@router.post("/docker/images/prune")
async def prune_docker_images(http_request: Request):
    """清理未使用的镜像"""
    try:
        username = get_current_username(http_request)
        from backend.handlers import docker_builder, DOCKER_AVAILABLE

        if not DOCKER_AVAILABLE or not docker_builder:
            raise HTTPException(status_code=503, detail="Docker 服务不可用")

        result = docker_builder.client.images.prune()
        space_reclaimed = result.get("SpaceReclaimed", 0)
        OperationLogger.log(
            username, "docker_images_prune", {"space_reclaimed": space_reclaimed}
        )
        return JSONResponse({"space_reclaimed": space_reclaimed})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理镜像失败: {str(e)}")


# === 容器管理 ===
@router.get("/docker/containers")
async def get_docker_containers(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=1000),
    search: Optional[str] = Query(None, description="搜索容器名称或镜像"),
    state: Optional[str] = Query(
        None, description="过滤容器状态: running, exited, paused"
    ),
    poll: bool = False,
    force: bool = False,
):
    return await docker_inventory.listing("containers", page, page_size, search, state, poll, force)


@router.post("/docker/containers/{container_id}/start")
async def start_container(container_id: str, http_request: Request):
    """启动容器"""
    try:
        username = get_current_username(http_request)
        from backend.handlers import docker_builder, DOCKER_AVAILABLE

        if not DOCKER_AVAILABLE or not docker_builder:
            raise HTTPException(status_code=503, detail="Docker 服务不可用")

        container = docker_builder.client.containers.get(container_id)
        container.start()
        OperationLogger.log(
            username, "docker_container_start", {"container_id": container_id}
        )
        return JSONResponse({"message": "容器已启动"})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"启动容器失败: {str(e)}")


@router.post("/docker/containers/{container_id}/stop")
async def stop_container(
    container_id: str, http_request: Request, force: bool = Query(False)
):
    """停止容器，支持强制停止"""
    try:
        username = get_current_username(http_request)
        from backend.handlers import docker_builder, DOCKER_AVAILABLE

        if not DOCKER_AVAILABLE or not docker_builder:
            raise HTTPException(status_code=503, detail="Docker 服务不可用")

        container = docker_builder.client.containers.get(container_id)
        if force:
            container.kill()  # 强制停止
        else:
            container.stop()  # 正常停止
        OperationLogger.log(
            username,
            "docker_container_stop",
            {"container_id": container_id, "force": force},
        )
        return JSONResponse(
            {"message": "容器已停止" if not force else "容器已强制停止"}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"停止容器失败: {str(e)}")


@router.post("/docker/containers/{container_id}/restart")
async def restart_container(container_id: str, http_request: Request):
    """重启容器"""
    try:
        username = get_current_username(http_request)
        from backend.handlers import docker_builder, DOCKER_AVAILABLE

        if not DOCKER_AVAILABLE or not docker_builder:
            raise HTTPException(status_code=503, detail="Docker 服务不可用")

        container = docker_builder.client.containers.get(container_id)
        container.restart()
        OperationLogger.log(
            username, "docker_container_restart", {"container_id": container_id}
        )
        return JSONResponse({"message": "容器已重启"})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重启容器失败: {str(e)}")


@router.delete("/docker/containers/{container_id}")
async def remove_container(container_id: str, http_request: Request):
    """删除容器"""
    try:
        username = get_current_username(http_request)
        from backend.handlers import docker_builder, DOCKER_AVAILABLE

        if not DOCKER_AVAILABLE or not docker_builder:
            raise HTTPException(status_code=503, detail="Docker 服务不可用")

        container = docker_builder.client.containers.get(container_id)
        container.remove(force=True)
        OperationLogger.log(
            username, "docker_container_remove", {"container_id": container_id}
        )
        return JSONResponse({"message": "容器已删除"})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除容器失败: {str(e)}")


@router.post("/docker/containers/prune")
async def prune_containers(http_request: Request):
    """清理已停止的容器"""
    try:
        username = get_current_username(http_request)
        from backend.handlers import docker_builder, DOCKER_AVAILABLE

        if not DOCKER_AVAILABLE or not docker_builder:
            raise HTTPException(status_code=503, detail="Docker 服务不可用")

        result = docker_builder.client.containers.prune()
        deleted = len(result.get("ContainersDeleted", []) or [])
        OperationLogger.log(username, "docker_containers_prune", {"deleted": deleted})
        return JSONResponse({"deleted": deleted})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理容器失败: {str(e)}")


# === 流水线管理 ===
from backend.pipeline_manager import PipelineManager
from backend.resource_permissions import (
    get_effective_permission,
    grant_creator_admin,
    require_resource_permission,
    user_can_access_resource,
)
# === Git 数据源管理 ===
from backend.git_source_manager import GitSourceManager


def _resolve_user_id(http_request: Request) -> str:
    from backend.database import get_db_session

    username = require_auth(http_request)
    db = get_db_session()
    try:
        return get_user_id_by_username(db, username)
    finally:
        db.close()


def _require_scoped_team(http_request: Request, team_id: Optional[str]) -> str:
    """校验 team_id 并返回（业务接口租户隔离）"""
    from backend.database import get_db_session

    db = get_db_session()
    try:
        username = require_auth(http_request)
        return resolve_team_scope_from_request(db, username, team_id)
    finally:
        db.close()


def _filter_pipelines_by_access(
    user_id: str, pipelines: list, team_id: str | None = None
) -> list:
    from backend.database import get_db_session
    from backend.models import Pipeline

    db = get_db_session()
    try:
        result = []
        for p in pipelines:
            pid = p.get("pipeline_id")
            if not pid:
                continue
            row = db.query(Pipeline).filter(Pipeline.pipeline_id == pid).first()
            if not row:
                continue
            if team_id and row.team_id != team_id:
                continue
            if user_can_access_resource(db, user_id, "pipeline", row):
                p["my_permission"] = get_effective_permission(
                    db, user_id, "pipeline", pid
                )
                result.append(p)
        return result
    finally:
        db.close()


class CreatePipelineRequest(BaseModel):
    cache: Optional[dict] = None
    config_source: str = "native"
    workflow_path: Optional[str] = None
    team_id: str
    group_id: Optional[str] = None
    name: str
    git_url: Optional[str] = None  # 如果提供了 source_id，git_url 可以从数据源获取
    branch: Optional[str] = None
    profile: Optional[str] = None
    project_type: str = "jar"
    template: Optional[str] = None
    image_name: Optional[str] = None
    tag: str = "latest"
    push: bool = False
    push_registry: Optional[str] = None
    template_params: Optional[dict] = None
    sub_path: Optional[str] = None
    use_project_dockerfile: bool = True
    dockerfile_name: str = "Dockerfile"  # Dockerfile文件名，默认Dockerfile
    webhook_secret: Optional[str] = None
    webhook_token: Optional[str] = None  # Webhook token（如果为空则自动生成）
    enabled: bool = True
    description: str = ""
    cron_expression: Optional[str] = None
    webhook_branch_filter: bool = False
    webhook_use_push_branch: bool = True
    webhook_allowed_branches: Optional[list] = None  # 允许触发的分支列表
    tag_build_enabled: bool = False
    branch_tag_mapping: Optional[dict] = (
        None  # 分支到标签的映射，如 {"main": "latest", "dev": "dev"}
    )
    source_id: Optional[str] = None  # Git 数据源 ID（可选）
    selected_services: Optional[list] = None  # 选中的服务列表（多服务构建时使用）
    service_push_config: Optional[dict] = (
        None  # 每个服务的推送配置（key为服务名，value为是否推送）
    )
    service_template_params: Optional[dict] = None  # 服务模板参数
    push_mode: Optional[str] = (
        "multi"  # 推送模式：'single' 单一推送，'multi' 多阶段推送
    )
    resource_package_configs: Optional[list] = None  # 资源包配置列表
    post_build_webhooks: Optional[list] = None  # 构建完成后触发的webhook列表


class RunPipelineRequest(BaseModel):
    """手动触发流水线请求"""

    cache_off: bool = False

    branch: Optional[str] = None  # 指定构建分支（如果提供则覆盖流水线配置）
    ref_type: Optional[str] = None  # branch / tag
    ref_name: Optional[str] = None  # 指定构建的分支或标签名称
    trigger_source: Optional[str] = None


class UpdatePipelineRequest(BaseModel):
    flow: Optional[dict] = None
    config_source: Optional[str] = None
    workflow_path: Optional[str] = None
    name: Optional[str] = None
    git_url: Optional[str] = None
    branch: Optional[str] = None
    profile: Optional[str] = None
    project_type: Optional[str] = None
    template: Optional[str] = None
    image_name: Optional[str] = None
    tag: Optional[str] = None
    push: Optional[bool] = None
    push_registry: Optional[str] = None
    template_params: Optional[dict] = None
    sub_path: Optional[str] = None
    use_project_dockerfile: Optional[bool] = None
    dockerfile_name: Optional[str] = None
    webhook_secret: Optional[str] = None
    webhook_token: Optional[str] = None
    enabled: Optional[bool] = None
    description: Optional[str] = None
    cron_expression: Optional[str] = None
    webhook_branch_filter: Optional[bool] = None
    webhook_use_push_branch: Optional[bool] = None
    webhook_allowed_branches: Optional[list] = None
    tag_build_enabled: Optional[bool] = None
    branch_tag_mapping: Optional[dict] = None
    source_id: Optional[str] = None
    selected_services: Optional[list] = None
    service_push_config: Optional[dict] = None
    service_template_params: Optional[dict] = None
    push_mode: Optional[str] = None
    resource_package_configs: Optional[list] = None
    post_build_webhooks: Optional[list] = None  # 构建完成后触发的webhook列表


def _is_valid_docker_tag(tag: str) -> bool:
    """Validate a Docker image tag without changing the user's Git tag."""
    import re

    if not isinstance(tag, str):
        return False
    return tag == tag.strip() and bool(re.fullmatch(r"[\w][\w.-]{0,127}", tag))


def _require_valid_git_tag_for_image(tag: str):
    if not _is_valid_docker_tag(tag):
        raise HTTPException(
            status_code=400,
            detail=(
                "Git tag 不能作为 Docker 镜像标签使用。"
                "Docker tag 必须以字母、数字或下划线开头，且只能包含字母、数字、下划线、点和短横线，长度不超过128。"
            ),
        )


@router.post("/pipelines")
async def create_pipeline(request: CreatePipelineRequest, http_request: Request):
    """创建流水线配置"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_team_member(db, request.team_id, user_id)
        finally:
            db.close()
        manager = PipelineManager()

        # 如果提供了 source_id，从数据源获取 git_url 和 branch
        git_url = request.git_url
        branch = request.branch

        if request.source_id:
            from backend.git_source_manager import GitSourceManager

            source_manager = GitSourceManager()
            source = source_manager.get_source(
                request.source_id, include_password=False
            )
            if source:
                # 如果提供了 source_id，优先使用数据源的 git_url
                if source.get("git_url"):
                    git_url = source["git_url"]
                # 如果没有指定分支，使用数据源的默认分支
                if not branch and source.get("default_branch"):
                    branch = source["default_branch"]
            else:
                raise HTTPException(
                    status_code=404, detail=f"数据源不存在: {request.source_id}"
                )

        # 验证：如果没有 source_id 也没有 git_url，则报错
        if not request.source_id and not git_url:
            raise HTTPException(status_code=400, detail="必须提供 git_url 或 source_id")

        if request.cache is not None:
            _check_cache_options({"cache": request.cache})
        pipeline_id = manager.create_pipeline(
            name=request.name,
            git_url=git_url,
            branch=branch,
            cache=request.cache,
            profile=request.profile,
            config_source=request.config_source,
            workflow_path=request.workflow_path,
            project_type=request.project_type,
            template=request.template,
            image_name=request.image_name,
            tag=request.tag,
            push=request.push,
            push_registry=request.push_registry,
            template_params=request.template_params,
            sub_path=request.sub_path,
            use_project_dockerfile=request.use_project_dockerfile,
            dockerfile_name=request.dockerfile_name,
            webhook_secret=request.webhook_secret,
            webhook_token=request.webhook_token,
            enabled=request.enabled,
            description=request.description,
            cron_expression=request.cron_expression,
            webhook_branch_filter=request.webhook_branch_filter,
            webhook_use_push_branch=request.webhook_use_push_branch,
            webhook_allowed_branches=request.webhook_allowed_branches,
            tag_build_enabled=request.tag_build_enabled,
            branch_tag_mapping=request.branch_tag_mapping,
            source_id=request.source_id,
            selected_services=request.selected_services,
            service_push_config=request.service_push_config,
            service_template_params=request.service_template_params,
            push_mode=request.push_mode or "multi",
            resource_package_configs=request.resource_package_configs,
            post_build_webhooks=request.post_build_webhooks,
            team_id=request.team_id,
            group_id=request.group_id,
            created_by=user_id,
        )

        db = get_db_session()
        try:
            grant_creator_admin(db, "pipeline", pipeline_id, user_id)
        finally:
            db.close()

        # 记录操作日志
        OperationLogger.log(
            username,
            "pipeline_create",
            {
                "pipeline_id": pipeline_id,
                "name": request.name,
                "git_url": request.git_url,
                "team_id": request.team_id,
            },
        )

        return JSONResponse({"pipeline_id": pipeline_id, "message": "流水线创建成功"})
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建流水线失败: {str(e)}")


@router.post("/pipelines/json")
async def create_pipeline_from_json(pipeline_data: dict, http_request: Request):
    """通过 JSON 创建流水线（功能与任务中另存为流水线一致）

    接收一个 JSON 对象，包含流水线的所有配置字段。
    字段定义与 CreatePipelineRequest 相同。
    """
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        if not pipeline_data.get("team_id"):
            raise HTTPException(status_code=400, detail="创建流水线需要指定 team_id")
        db = get_db_session()
        try:
            require_team_member(db, pipeline_data["team_id"], user_id)
        finally:
            db.close()
        manager = PipelineManager()

        # 验证必填字段
        if not pipeline_data.get("name"):
            raise HTTPException(status_code=400, detail="流水线名称不能为空")

        if not pipeline_data.get("git_url") and not pipeline_data.get("source_id"):
            raise HTTPException(status_code=400, detail="必须提供 git_url 或 source_id")

        # 如果提供了 source_id，从数据源获取 git_url 和 branch
        git_url = pipeline_data.get("git_url")
        branch = pipeline_data.get("branch")

        if pipeline_data.get("source_id"):
            from backend.git_source_manager import GitSourceManager

            source_manager = GitSourceManager()
            source = source_manager.get_source(
                pipeline_data["source_id"], include_password=False
            )
            if source:
                # 如果提供了 source_id，优先使用数据源的 git_url
                if source.get("git_url"):
                    git_url = source["git_url"]
                # 如果没有指定分支，使用数据源的默认分支
                if not branch and source.get("default_branch"):
                    branch = source["default_branch"]
            else:
                raise HTTPException(
                    status_code=404,
                    detail=f"数据源不存在: {pipeline_data['source_id']}",
                )

        # 创建流水线（使用与 create_pipeline 相同的逻辑）
        pipeline_id = manager.create_pipeline(
            name=pipeline_data["name"],
            git_url=git_url,
            branch=branch,
            profile=pipeline_data.get("profile"),
            project_type=pipeline_data.get("project_type", "jar"),
            config_source=pipeline_data.get("config_source", "native"),
            workflow_path=pipeline_data.get("workflow_path"),
            template=pipeline_data.get("template"),
            image_name=pipeline_data.get("image_name"),
            tag=pipeline_data.get("tag", "latest"),
            push=pipeline_data.get("push", False),
            push_registry=pipeline_data.get("push_registry"),
            template_params=pipeline_data.get("template_params"),
            sub_path=pipeline_data.get("sub_path"),
            use_project_dockerfile=pipeline_data.get("use_project_dockerfile", True),
            dockerfile_name=pipeline_data.get("dockerfile_name", "Dockerfile"),
            webhook_secret=pipeline_data.get("webhook_secret"),
            webhook_token=pipeline_data.get("webhook_token"),
            enabled=pipeline_data.get("enabled", True),
            description=pipeline_data.get("description", ""),
            cron_expression=pipeline_data.get("cron_expression"),
            webhook_branch_filter=pipeline_data.get("webhook_branch_filter", False),
            webhook_use_push_branch=pipeline_data.get("webhook_use_push_branch", True),
            webhook_allowed_branches=pipeline_data.get("webhook_allowed_branches"),
            tag_build_enabled=pipeline_data.get("tag_build_enabled", False),
            branch_tag_mapping=pipeline_data.get("branch_tag_mapping"),
            source_id=pipeline_data.get("source_id"),
            selected_services=pipeline_data.get("selected_services"),
            service_push_config=pipeline_data.get("service_push_config"),
            service_template_params=pipeline_data.get("service_template_params"),
            push_mode=pipeline_data.get("push_mode", "multi"),
            resource_package_configs=pipeline_data.get("resource_package_configs"),
            post_build_webhooks=pipeline_data.get("post_build_webhooks"),
            team_id=pipeline_data.get("team_id"),
            created_by=user_id,
        )

        db = get_db_session()
        try:
            grant_creator_admin(db, "pipeline", pipeline_id, user_id)
        finally:
            db.close()

        # 记录操作日志
        OperationLogger.log(
            username,
            "pipeline_create",
            {
                "pipeline_id": pipeline_id,
                "name": pipeline_data["name"],
                "git_url": git_url,
                "source": "json",
            },
        )

        return JSONResponse(
            {
                "pipeline_id": pipeline_id,
                "message": "流水线创建成功",
                "data": {
                    "pipeline_id": pipeline_id,
                    "name": pipeline_data["name"],
                },
            }
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建流水线失败: {str(e)}")


def _enrich_pipelines_with_build_stats(
    manager: PipelineManager,
    pipelines: list,
    build_manager: BuildManager,
) -> None:
    """为流水线列表补充任务状态、最近构建与队列信息（仅处理传入列表）。"""
    page_ids = {p.get("pipeline_id") for p in pipelines if p.get("pipeline_id")}
    if not page_ids:
        return

    try:
        all_tasks = build_manager.task_manager.list_tasks(
            task_type="build_from_source"
        )
    except Exception as e:
        print(f"⚠️ 查询任务列表失败: {e}")
        import traceback

        traceback.print_exc()
        all_tasks = []

    tasks_by_pipeline = {}
    for task in all_tasks:
        task_pipeline_id = task.get("pipeline_id")
        if task_pipeline_id and task_pipeline_id in page_ids:
            if task_pipeline_id not in tasks_by_pipeline:
                tasks_by_pipeline[task_pipeline_id] = []
            tasks_by_pipeline[task_pipeline_id].append(task)

    for pipeline in pipelines:
        pipeline_id = pipeline.get("pipeline_id")
        if not pipeline_id:
            pipeline["last_build"] = None
            pipeline["last_build_success"] = None
            pipeline["success_count"] = 0
            pipeline["failed_count"] = 0
            pipeline["queue_length"] = 0
            pipeline["has_queued_tasks"] = False
            continue

        task_id = pipeline.get("current_task_id")
        if task_id:
            try:
                task = build_manager.task_manager.get_task(task_id)
                if task:
                    pipeline["current_task_status"] = task.get("status")
                    pipeline["current_task_info"] = {
                        "task_id": task_id,
                        "status": task.get("status"),
                        "created_at": task.get("created_at"),
                        "image": task.get("image"),
                        "tag": task.get("tag"),
                    }
                else:
                    manager.unbind_task(pipeline_id)
                    pipeline["current_task_id"] = None
            except Exception as e:
                print(f"⚠️ 获取任务 {task_id} 失败: {e}")
                manager.unbind_task(pipeline_id)
                pipeline["current_task_id"] = None

        pipeline_tasks = tasks_by_pipeline.get(pipeline_id, [])
        last_task = None
        success_count = 0
        failed_count = 0

        for task in pipeline_tasks:
            task_status = task.get("status")
            if task_status == "completed":
                success_count += 1
            elif task_status == "failed":
                failed_count += 1

            task_created_at = task.get("created_at", "")
            if not last_task or (
                task_created_at
                and task_created_at > last_task.get("created_at", "")
            ):
                last_task = task

        if last_task:
            pipeline["last_build"] = {
                "task_id": last_task.get("task_id"),
                "status": last_task.get("status"),
                "created_at": last_task.get("created_at"),
                "completed_at": last_task.get("completed_at"),
                "image": last_task.get("image"),
                "tag": last_task.get("tag"),
                "error": last_task.get("error"),
            }
            pipeline["last_build_success"] = last_task.get("status") == "completed"
        else:
            pipeline["last_build"] = None
            pipeline["last_build_success"] = None

        pipeline["success_count"] = success_count
        pipeline["failed_count"] = failed_count

        try:
            queue_length = manager.get_queue_length(pipeline_id)
            pipeline["queue_length"] = queue_length
            pipeline["has_queued_tasks"] = queue_length > 0
        except Exception as e:
            print(f"⚠️ 获取流水线 {pipeline_id} 队列长度失败: {e}")
            pipeline["queue_length"] = 0
            pipeline["has_queued_tasks"] = False


@router.get("/pipelines")
async def list_pipelines(
    http_request: Request,
    enabled: Optional[bool] = Query(None, description="过滤启用状态"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
    query: Optional[str] = Query(None, description="名称或描述模糊搜索"),
    project_type: Optional[str] = Query(None, description="项目类型"),
    page: int = Query(1, ge=1, description="页码，从1开始"),
    page_size: int = Query(12, ge=1, le=1000, description="每页数量"),
):
    """获取流水线列表（支持筛选与分页）"""
    try:
        user_id = _resolve_user_id(http_request)
        manager = PipelineManager()
        pipelines, _ = manager.list_pipelines(
            enabled=enabled,
            query=query,
            project_type=project_type,
            team_id=team_id,
        )
        pipelines = _filter_pipelines_by_access(user_id, pipelines, team_id=team_id)

        total = len(pipelines)
        start = (page - 1) * page_size
        paginated = pipelines[start : start + page_size]
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0

        build_manager = BuildManager()
        _enrich_pipelines_with_build_stats(manager, paginated, build_manager)

        return JSONResponse(
            {
                "pipelines": paginated,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
            }
        )
    except Exception as e:
        import traceback

        error_detail = traceback.format_exc()
        print(f"❌ 获取流水线列表失败: {e}")
        print(f"错误详情:\n{error_detail}")
        raise HTTPException(status_code=500, detail=f"获取流水线列表失败: {str(e)}")


@router.get("/pipelines/{pipeline_id}")
async def get_pipeline(pipeline_id: str, http_request: Request):
    """获取流水线详情"""
    try:
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "pipeline", pipeline_id, "view")
        finally:
            db.close()
        manager = PipelineManager()
        pipeline = manager.get_pipeline(pipeline_id)
        if not pipeline:
            raise HTTPException(status_code=404, detail="流水线不存在")
        return JSONResponse(pipeline)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取流水线详情失败: {str(e)}")


@router.get("/pipelines/{pipeline_id}/flow")
def pipeline_flow(pipeline_id: str, http_request: Request, task_id: Optional[str] = None):
    from backend.pipeline_flow import read_flow
    return JSONResponse(read_flow(http_request, pipeline_id, task_id), headers={"Cache-Control": "no-store"})


@router.get("/pipelines/{pipeline_id}/artifacts")
def list_ci_artifacts(pipeline_id: str, http_request: Request):
    return ci_routes.artifacts(http_request, pipeline_id)


@router.get("/pipelines/{pipeline_id}/artifacts/{artifact_id}/verify")
def verify_ci_artifact(pipeline_id: str, artifact_id: str, http_request: Request):
    return ci_routes.verify(http_request, pipeline_id, artifact_id)


@router.get("/pipelines/{pipeline_id}/artifacts/{artifact_id}/download")
def download_ci_artifact(pipeline_id: str, artifact_id: str, http_request: Request,
                         file: Optional[str] = None):
    return ci_routes.download(http_request, pipeline_id, artifact_id, file)


@router.get("/pipelines/{pipeline_id}/ci-preview")
def preview_ci(pipeline_id: str, http_request: Request):
    return ci_routes.preview(http_request, pipeline_id)


@router.get("/pipelines/{pipeline_id}/tasks")
async def get_pipeline_tasks(
    pipeline_id: str,
    http_request: Request,
    search: Optional[str] = Query(None, max_length=128),
    status: Optional[str] = Query(None, description="过滤任务状态"),
    page: int = Query(1, ge=1, description="页码，从1开始"),
    page_size: int = Query(10, ge=1, le=200, description="每页数量"),
    trigger_source: Optional[str] = Query(
        None, description="过滤触发来源: webhook, manual, cron"
    ),
):
    """获取流水线关联的所有任务历史记录（支持分页）"""
    from backend.database import get_db_session

    try:
        user_id = _resolve_user_id(http_request)
        db_perm = get_db_session()
        try:
            require_resource_permission(
                db_perm, user_id, "pipeline", pipeline_id, "view"
            )
        finally:
            db_perm.close()
        # 获取流水线配置
        manager = PipelineManager()
        pipeline = manager.get_pipeline(pipeline_id)
        if not pipeline:
            raise HTTPException(status_code=404, detail="流水线不存在")

        # 从PipelineTaskHistory表获取任务历史
        from backend.models import PipelineTaskHistory
        from datetime import datetime

        db = get_db_session()
        try:
            history_records = (
                db.query(PipelineTaskHistory)
                .filter(PipelineTaskHistory.pipeline_id == pipeline_id)
                .order_by(PipelineTaskHistory.triggered_at.desc())
                .all()
            )

            # 转换为字典列表
            task_history = []
            for record in history_records:
                task_history.append(
                    {
                        "task_id": record.task_id,
                        "trigger_source": record.trigger_source,
                        "triggered_at": (
                            record.triggered_at.isoformat()
                            if isinstance(record.triggered_at, datetime)
                            else record.triggered_at
                        ),
                        "trigger_info": record.trigger_info or {},
                    }
                )
        finally:
            db.close()

        # 获取所有任务并补充详细信息
        build_manager = BuildManager()
        tasks_with_details = []
        task_ids_from_history = set()  # 用于去重

        # Load only this pipeline, without task logs or unrelated teams.
        from backend.models import Task
        with get_db_session() as db:
            query = db.query(Task).filter(Task.pipeline_id == pipeline_id)
            if pipeline.get("team_id") and pipeline.get("project_type") in ci_runner.TYPES:
                query = query.filter(Task.team_id == pipeline["team_id"])
            by_id = {row.task_id: build_manager.task_manager._to_dict(row) for row in query}

        # 处理历史记录中的任务
        for history_entry in task_history:
            task_id = history_entry.get("task_id")
            if not task_id:
                continue

            # 应用过滤
            if trigger_source and history_entry.get("trigger_source") != trigger_source:
                continue

            task_ids_from_history.add(task_id)

            # 获取任务详情
            task = by_id.get(task_id)
            if not task:
                # 任务不存在，但保留历史记录
                task_info = {
                    "task_id": task_id,
                    "status": "deleted",
                    "created_at": history_entry.get("triggered_at"),
                    "image": "未知",
                    "tag": "未知",
                }
            else:
                # 应用状态过滤
                if status and task.get("status") != status:
                    continue

                task_info = {
                    **ci_routes.history_fields(task),
                    "task_id": task_id,
                    "status": task.get("status"),
                    "created_at": task.get("created_at"),
                    "completed_at": task.get("completed_at"),
                    "image": task.get("image"),
                    "tag": task.get("tag"),
                    "error": task.get("error"),
                }

            # 合并历史记录信息
            task_info.update(
                {
                    "trigger_source": history_entry.get("trigger_source"),
                    "triggered_at": history_entry.get("triggered_at"),
                    "trigger_info": history_entry.get("trigger_info", {}),
                }
            )

            tasks_with_details.append(task_info)

        # 从任务表中查询所有关联该流水线的任务（补充历史记录中没有的任务）
        all_tasks = (t for t in by_id.values() if t["task_type"] == "build_from_source")
        for task in all_tasks:
            task_pipeline_id = task.get("pipeline_id")
            if task_pipeline_id == pipeline_id:
                task_id = task.get("task_id")
                # 如果任务不在历史记录中，添加到结果中
                if task_id and task_id not in task_ids_from_history:
                    # 应用状态过滤
                    if status and task.get("status") != status:
                        continue

                    # 应用触发来源过滤（如果没有trigger_source，默认为unknown）
                    task_trigger_source = task.get("trigger_source", "unknown")
                    if trigger_source and task_trigger_source != trigger_source:
                        continue

                    task_info = {
                        **ci_routes.history_fields(task),
                        "task_id": task_id,
                        "status": task.get("status"),
                        "created_at": task.get("created_at"),
                        "completed_at": task.get("completed_at"),
                        "image": task.get("image"),
                        "tag": task.get("tag"),
                        "error": task.get("error"),
                        "trigger_source": task_trigger_source,
                        "triggered_at": task.get(
                            "created_at"
                        ),  # 使用创建时间作为触发时间
                        "trigger_info": task.get("trigger_info", {}),
                    }
                    tasks_with_details.append(task_info)

        if pipeline.get("project_type") in ci_runner.TYPES:
            tasks_with_details = ci_trace.history(pipeline, tasks_with_details, status, trigger_source, search)

        # 按触发时间倒序排列
        tasks_with_details.sort(key=lambda x: x.get("triggered_at", ""), reverse=True)

        # 计算总数（过滤后）
        total = len(tasks_with_details)

        # 应用分页
        offset = (page - 1) * page_size
        paginated_tasks = tasks_with_details[offset : offset + page_size]
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0

        return JSONResponse(
            {
                "tasks": paginated_tasks,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "has_more": offset + page_size < total,
                "pipeline_id": pipeline_id,
                "pipeline_name": pipeline.get("name"),
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取流水线任务失败: {str(e)}")


@router.put("/pipelines/{pipeline_id}")
async def update_pipeline(
    pipeline_id: str, request: UpdatePipelineRequest, http_request: Request
):
    """更新流水线配置"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "pipeline", pipeline_id, "edit")
        finally:
            db.close()
        manager = PipelineManager()

        if request.flow is not None:
            from backend.pipeline_flow import validate_update
            validate_update(manager.get_pipeline(pipeline_id), request.flow, user_id)

        success = manager.update_pipeline(
            pipeline_id=pipeline_id,
            flow=request.flow,
            flow_only=request.flow is not None and request.model_fields_set == {"flow"},
            name=request.name,
            git_url=request.git_url,
            branch=request.branch,
            profile=request.profile,
            config_source=request.config_source,
            workflow_path=request.workflow_path,
            project_type=request.project_type,
            template=request.template,
            image_name=request.image_name,
            tag=request.tag,
            push=request.push,
            push_registry=request.push_registry,
            template_params=request.template_params,
            sub_path=request.sub_path,
            use_project_dockerfile=request.use_project_dockerfile,
            dockerfile_name=request.dockerfile_name,
            webhook_secret=request.webhook_secret,
            webhook_token=request.webhook_token,
            enabled=request.enabled,
            description=request.description,
            cron_expression=request.cron_expression,
            webhook_branch_filter=request.webhook_branch_filter,
            webhook_use_push_branch=request.webhook_use_push_branch,
            webhook_allowed_branches=request.webhook_allowed_branches,
            tag_build_enabled=request.tag_build_enabled,
            branch_tag_mapping=request.branch_tag_mapping,
            source_id=request.source_id,
            selected_services=request.selected_services,
            service_push_config=request.service_push_config,
            service_template_params=request.service_template_params,
            push_mode=request.push_mode,
            resource_package_configs=request.resource_package_configs,
            post_build_webhooks=request.post_build_webhooks,
        )

        if not success:
            raise HTTPException(status_code=404, detail="流水线不存在")

        # 记录操作日志
        OperationLogger.log(username, "pipeline_update", {"pipeline_id": pipeline_id})

        return JSONResponse({"message": "流水线更新成功"})
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新流水线失败: {str(e)}")


@router.delete("/pipelines/{pipeline_id}")
async def delete_pipeline(pipeline_id: str, http_request: Request):
    """删除流水线配置"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "pipeline", pipeline_id, "admin")
            from backend.models import Pipeline
            owner = db.query(Pipeline.team_id, Pipeline.name).filter_by(pipeline_id=pipeline_id).first()
        finally:
            db.close()
        manager = PipelineManager()

        success = manager.delete_pipeline(pipeline_id)
        if not success:
            raise HTTPException(status_code=404, detail="流水线不存在")

        # 记录操作日志
        OperationLogger.log(username, "pipeline_delete", {
            "pipeline_id": pipeline_id, "pipeline_name": owner.name if owner else None
        }, team_id=owner.team_id if owner else None)

        return JSONResponse({"message": "流水线已删除"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除流水线失败: {str(e)}")


@router.post("/pipelines/{pipeline_id}/copy")
async def copy_pipeline(pipeline_id: str, http_request: Request):
    """复制流水线配置"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session
        from backend.models import Pipeline

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "pipeline", pipeline_id, "edit")
            source = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not source:
                raise HTTPException(status_code=404, detail="流水线不存在")
            if source.team_id:
                require_team_member(db, source.team_id, user_id)
        finally:
            db.close()

        manager = PipelineManager()
        new_pipeline_id = manager.copy_pipeline(pipeline_id, created_by=user_id)

        db = get_db_session()
        try:
            from backend.models import PipelinePermission

            has_perm = (
                db.query(PipelinePermission)
                .filter(
                    PipelinePermission.pipeline_id == new_pipeline_id,
                    PipelinePermission.user_id == user_id,
                )
                .first()
            )
            if not has_perm:
                grant_creator_admin(db, "pipeline", new_pipeline_id, user_id)
        finally:
            db.close()

        source_pipeline = manager.get_pipeline(pipeline_id)
        OperationLogger.log(
            username,
            "pipeline_copy",
            {
                "source_pipeline_id": pipeline_id,
                "pipeline_id": new_pipeline_id,
                "source_name": source_pipeline.get("name") if source_pipeline else None,
            },
        )

        new_pipeline = manager.get_pipeline(new_pipeline_id)
        return JSONResponse(
            {
                "pipeline_id": new_pipeline_id,
                "name": new_pipeline.get("name") if new_pipeline else None,
                "message": "流水线复制成功",
            }
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"复制流水线失败: {str(e)}")


@router.post("/pipelines/{pipeline_id}/run")
async def run_pipeline(
    pipeline_id: str,
    request: Optional[RunPipelineRequest] = Body(None),
    http_request: Request = None,
):
    """手动触发流水线执行"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "pipeline", pipeline_id, "run")
            from backend import android_prod_release
            if pipeline_id == android_prod_release.PIPELINE:
                from backend.team_permissions import require_team_admin
                require_team_admin(db, android_prod_release.TEAM, user_id)
        finally:
            db.close()
        manager = PipelineManager()
        trigger_source = (
            "cli" if request and request.trigger_source == "cli" else "manual"
        )

        # 获取流水线配置
        pipeline = manager.get_pipeline(pipeline_id)
        if not pipeline:
            raise HTTPException(status_code=404, detail="流水线不存在")

        if pipeline.get("config_source") == "flow_import":
            raise HTTPException(409, "云效导入版本仅供核验，不能执行")

        # 获取请求中的分支参数（如果提供则覆盖流水线配置）
        # 如果请求体存在且有branch字段，使用请求的分支；否则使用流水线配置的分支
        selected_branch = None
        final_ref_type = "branch"
        final_ref_name = None
        if request:
            requested_ref_type = (getattr(request, "ref_type", None) or "").strip().lower()
            requested_ref_name = (getattr(request, "ref_name", None) or "").strip()
            if requested_ref_type:
                if requested_ref_type not in ("branch", "tag"):
                    raise HTTPException(status_code=400, detail="ref_type 仅支持 branch 或 tag")
                final_ref_type = requested_ref_type
                final_ref_name = requested_ref_name or None
            # 检查请求对象是否有branch属性
            if hasattr(request, "branch"):
                selected_branch = request.branch
                # 如果branch是空字符串，也视为有效（表示使用默认分支）
                if selected_branch == "":
                    selected_branch = None
            if final_ref_type == "branch" and not final_ref_name:
                final_ref_name = selected_branch
        if final_ref_type == "tag":
            if not pipeline.get("tag_build_enabled", False):
                raise HTTPException(status_code=403, detail="流水线未启用 Tag 构建")
            if not final_ref_name:
                raise HTTPException(status_code=400, detail="Tag 构建必须提供 ref_name")
            _require_valid_git_tag_for_image(final_ref_name)
            selected_branch = final_ref_name
        final_branch = (
            final_ref_name
            if final_ref_type == "tag"
            else selected_branch if selected_branch is not None else pipeline.get("branch")
        )
        final_ref_name = final_ref_name or final_branch
        if pipeline.get("project_type") in ci_runner.TYPES:
            return await ci_routes.dispatch(pipeline, final_ref_name, final_ref_type, trigger_source, actor=username,
                                            cache_off=bool(request and request.cache_off))

        # 调试日志 - 详细输出
        print(f"🔍 {trigger_source} 触发流水线 {pipeline_id}:")
        print(f"   - 请求对象类型: {type(request)}")
        print(f"   - 请求对象: {request}")
        if request:
            print(f"   - 请求对象属性: {dir(request)}")
            if hasattr(request, "branch"):
                print(f"   - request.branch值: {repr(request.branch)}")
                print(f"   - request.branch类型: {type(request.branch)}")
        print(f"   - selected_branch: {repr(selected_branch)}")
        print(f"   - selected_branch类型: {type(selected_branch)}")
        print(f"   - 配置分支: {repr(pipeline.get('branch'))}")
        print(f"   - 配置分支类型: {type(pipeline.get('branch'))}")
        print(f"   - 最终分支: {repr(final_branch)}")
        print(f"   - 最终分支类型: {type(final_branch)}")
        print(
            f"   - selected_branch == pipeline.get('branch'): {selected_branch == pipeline.get('branch')}"
        )
        print(f"   - selected_branch is not None: {selected_branch is not None}")
        print(f"   - final_ref_type: {final_ref_type}")
        print(f"   - final_ref_name: {final_ref_name}")

        # 处理分支标签映射（与webhook使用相同的逻辑）
        branch_tag_mapping = pipeline.get("branch_tag_mapping", {})
        default_tag = pipeline.get("tag", "latest")  # 默认标签

        # 获取标签列表（支持单个标签或多个标签）
        tags = [final_ref_name] if final_ref_type == "tag" else [default_tag]  # 默认只有一个标签

        if final_ref_type != "tag" and final_branch and branch_tag_mapping:
            mapped_tag_value = get_branch_mapping_value(final_branch, branch_tag_mapping)

            # 处理标签值（支持字符串、数组或逗号分隔的字符串）
            if mapped_tag_value:
                if isinstance(mapped_tag_value, list):
                    # 如果是数组，直接使用
                    tags = mapped_tag_value
                elif isinstance(mapped_tag_value, str):
                    # 如果是字符串，检查是否包含逗号（兼容全角逗号）
                    normalized = mapped_tag_value.replace("，", ",")
                    if "," in normalized:
                        # 逗号分隔的多个标签
                        tags = [
                            t.strip() for t in normalized.split(",") if t.strip()
                        ]
                    else:
                        # 单个标签
                        tags = [normalized]

        # 检查防抖（5秒内重复触发直接加入队列）
        if manager.check_debounce(pipeline_id, debounce_seconds=5):
            from backend.handlers import pipeline_to_task_config

            build_manager = BuildManager()
            task_ids = []

            # 为每个标签创建任务
            for tag in tags:
                task_config = pipeline_to_task_config(
                    pipeline,
                    trigger_source=trigger_source,
                    branch=final_branch,
                    tag=tag,
                    branch_tag_mapping=branch_tag_mapping,
                    git_ref_type=final_ref_type,
                    git_ref_name=final_ref_name,
                )
                task_config["username"] = username
                task_config["cache_off"] = bool(request and request.cache_off)
                task_id = build_manager._trigger_task_from_config(task_config)
                task_ids.append(task_id)

            queue_length = manager.get_queue_length(pipeline_id)

            OperationLogger.log(
                username,
                "pipeline_run_queued",
                {
                    "pipeline_id": pipeline_id,
                    "pipeline_name": pipeline.get("name"),
                    "task_ids": task_ids if len(task_ids) > 1 else None,
                    "task_id": task_ids[0] if task_ids else None,
                    "queue_length": queue_length,
                    "branch": final_branch,
                    "ref_type": final_ref_type,
                    "ref_name": final_ref_name,
                    "trigger_source": trigger_source,
                    "reason": "debounce",
                },
            )

            if len(task_ids) > 1:
                return JSONResponse(
                    {
                        "message": f"触发过于频繁，已创建 {len(task_ids)} 个任务并加入队列",
                        "status": "queued",
                        "task_id": task_ids[0] if task_ids else None,
                        "task_ids": task_ids if len(task_ids) > 1 else None,
                        "queue_length": queue_length,
                        "pipeline": pipeline.get("name"),
                        "branch": final_branch,
                        "ref_type": final_ref_type,
                        "ref_name": final_ref_name,
                    }
                )
            else:
                return JSONResponse(
                    {
                        "message": "触发过于频繁，任务已加入队列",
                        "status": "queued",
                        "task_id": task_ids[0] if task_ids else None,
                        "queue_length": queue_length,
                        "pipeline": pipeline.get("name"),
                        "branch": final_branch,
                        "ref_type": final_ref_type,
                        "ref_name": final_ref_name,
                    }
                )

        # 处理分支标签映射（与webhook使用相同的逻辑）
        branch_tag_mapping = pipeline.get("branch_tag_mapping", {})
        default_tag = pipeline.get("tag", "latest")  # 默认标签

        # 获取标签列表（支持单个标签或多个标签）
        tags = [final_ref_name] if final_ref_type == "tag" else [default_tag]  # 默认只有一个标签

        if final_ref_type != "tag" and final_branch and branch_tag_mapping:
            mapped_tag_value = get_branch_mapping_value(final_branch, branch_tag_mapping)

            # 处理标签值（支持字符串、数组或逗号分隔的字符串）
            if mapped_tag_value:
                if isinstance(mapped_tag_value, list):
                    # 如果是数组，直接使用
                    tags = mapped_tag_value
                elif isinstance(mapped_tag_value, str):
                    # 如果是字符串，检查是否包含逗号（兼容全角逗号）
                    normalized = mapped_tag_value.replace("，", ",")
                    if "," in normalized:
                        # 逗号分隔的多个标签
                        tags = [
                            t.strip() for t in normalized.split(",") if t.strip()
                        ]
                    else:
                        # 单个标签
                        tags = [normalized]

        # 为每个标签创建任务（与webhook使用相同的逻辑）
        from backend.handlers import pipeline_to_task_config

        build_manager = BuildManager()
        task_ids = []

        for tag in tags:
            print(f"🔍 调用 pipeline_to_task_config:")
            print(f"   - branch 参数: {final_branch}")
            print(f"   - tag 参数: {tag}")
            task_config = pipeline_to_task_config(
                pipeline,
                trigger_source=trigger_source,
                branch=final_branch,
                tag=tag,
                branch_tag_mapping=branch_tag_mapping,
                git_ref_type=final_ref_type,
                git_ref_name=final_ref_name,
            )
            task_config["username"] = username
            task_config["cache_off"] = bool(request and request.cache_off)

            # 检查是否有正在运行的任务
            current_task_id = manager.get_pipeline_running_task(pipeline_id)
            if current_task_id:
                # 检查任务是否真的在运行
                task = build_manager.task_manager.get_task(current_task_id)
                if task and task.get("status") in ["pending", "running"]:
                    # 有任务正在运行，立即创建新任务（状态为 pending，等待执行）
                    task_id = build_manager._trigger_task_from_config(task_config)
                    task_ids.append(task_id)
                else:
                    # 任务已完成或不存在，解绑
                    manager.unbind_task(pipeline_id)
                    # 没有运行中的任务，立即启动构建任务
                    task_id = build_manager._trigger_task_from_config(task_config)
                    task_ids.append(task_id)
            else:
                # 没有运行中的任务，立即启动构建任务
                task_id = build_manager._trigger_task_from_config(task_config)
                task_ids.append(task_id)

        # 如果创建了多个任务，只绑定第一个任务
        if task_ids:
            first_task_id = task_ids[0]
            task_statuses = {
                tid: (build_manager.task_manager.get_task(tid) or {}).get("status")
                for tid in task_ids
            }
            queued_task_ids = [
                tid for tid, status in task_statuses.items() if status == "pending"
            ]

            # 记录触发并绑定任务（手动触发）
            manager.record_trigger(
                pipeline_id,
                first_task_id,
                trigger_source=trigger_source,
                trigger_info={
                    "username": username,
                    "branch": final_branch,
                    "ref_type": final_ref_type,
                    "ref_name": final_ref_name,
                },
            )

            # 记录操作日志
            OperationLogger.log(
                username,
                "pipeline_run_queued" if queued_task_ids else "pipeline_run",
                {
                    "pipeline_id": pipeline_id,
                    "pipeline_name": pipeline.get("name"),
                    "task_id": first_task_id,
                    "task_ids": task_ids if len(task_ids) > 1 else None,
                    "branch": final_branch,
                    "ref_type": final_ref_type,
                    "ref_name": final_ref_name,
                    "trigger_source": trigger_source,
                },
            )

            queue_length = manager.get_queue_length(pipeline_id)
            response_status = "queued" if queued_task_ids else "running"

            if len(task_ids) > 1:
                return JSONResponse(
                    {
                        "message": (
                            f"已创建 {len(task_ids)} 个任务，{len(queued_task_ids)} 个待执行"
                            if queued_task_ids
                            else f"构建任务已启动（共 {len(task_ids)} 个任务）"
                        ),
                        "status": response_status,
                        "task_id": first_task_id,
                        "task_ids": task_ids,
                        "queue_length": queue_length,
                        "pipeline": pipeline.get("name"),
                        "branch": final_branch,
                        "ref_type": final_ref_type,
                        "ref_name": final_ref_name,
                    }
                )
            else:
                return JSONResponse(
                    {
                        "message": (
                            "任务已创建并进入队列"
                            if queued_task_ids
                            else "构建任务已启动"
                        ),
                        "status": response_status,
                        "task_id": first_task_id,
                        "pipeline": pipeline.get("name"),
                        "branch": final_branch,
                        "ref_type": final_ref_type,
                        "ref_name": final_ref_name,
                    }
                )
        else:
            raise HTTPException(status_code=500, detail="未能创建构建任务")
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"执行流水线失败: {str(e)}")


# === Webhook 触发 ===
@router.post("/webhook/{webhook_token}")
async def webhook_trigger(webhook_token: str, request: Request):
    """Webhook 触发端点（支持 GitHub/GitLab/Gitee）"""
    try:
        # Webhook headers may contain credentials. Never log them.

        # 获取请求体（原始字节）
        body = await request.body()
        print(f"📦 请求体大小: {len(body)} bytes")

        # 获取流水线配置
        manager = PipelineManager()
        pipeline = manager.get_pipeline_by_token(webhook_token)

        if not pipeline:
            print("❌ 未找到流水线")
            raise HTTPException(status_code=404, detail="流水线不存在")

        print(
            f"✅ 找到流水线: {pipeline.get('name')} (pipeline_id={pipeline.get('pipeline_id')})"
        )

        if not pipeline.get("enabled", False):
            print(f"❌ 流水线已禁用: {pipeline.get('name')}")
            raise HTTPException(status_code=403, detail="流水线已禁用")

        if pipeline.get("project_type") in ci_runner.TYPES:
            return await ci_routes.webhook(pipeline, body, request.headers, manager)

        # 检查是否是 Gitee ping 事件（测试请求）
        # FastAPI/Starlette 会将 header 名称标准化为小写
        gitee_ping = request.headers.get("x-gitee-ping", "")
        if gitee_ping and gitee_ping.lower() == "true":
            print(f"✅ Gitee Ping 测试请求: pipeline={pipeline.get('name')}")
            return JSONResponse(
                {
                    "message": "Webhook 配置正确",
                    "pipeline": pipeline.get("name"),
                    "status": "ok",
                }
            )

        # 验证 Webhook 签名（可选）
        webhook_secret = pipeline.get("webhook_secret")
        if webhook_secret:
            # 如果配置了 secret，则尝试验证签名
            signature_verified = False
            signature_found = False

            # GitHub: X-Hub-Signature-256 或 X-Hub-Signature
            if "x-hub-signature-256" in request.headers:
                signature = request.headers["x-hub-signature-256"]
                signature_found = True
                signature_verified = manager.verify_webhook_signature(
                    body, signature, webhook_secret, "sha256"
                )
            elif "x-hub-signature" in request.headers:
                signature = request.headers["x-hub-signature"]
                signature_found = True
                signature_verified = manager.verify_webhook_signature(
                    body, signature, webhook_secret, "sha1"
                )
            # GitLab: X-Gitlab-Token
            elif "x-gitlab-token" in request.headers:
                gitlab_token = request.headers["x-gitlab-token"]
                signature_found = True
                signature_verified = gitlab_token == webhook_secret
            # Gitee: X-Gitee-Token
            elif "x-gitee-token" in request.headers:
                import hmac
                signature_found = True
                signature_verified = hmac.compare_digest(
                    request.headers["x-gitee-token"].encode(), webhook_secret.encode()
                )

            if not signature_found and ("x-gitee-event" in request.headers or "x-github-event" in request.headers):
                raise HTTPException(status_code=403, detail="Webhook 缺少签名或密码")

            # 如果提供了签名但验证失败，则拒绝请求
            if signature_found and not signature_verified:
                print(f"❌ Webhook 签名验证失败: pipeline={pipeline.get('name')}")
                raise HTTPException(status_code=403, detail="Webhook 签名验证失败")

            # 如果没有提供签名，警告但允许通过（容错处理）
            if not signature_found:
                print(
                    f"⚠️ Webhook 请求未提供签名，但配置了 secret，允许通过: pipeline={pipeline.get('name')}"
                )
            else:
                print(f"✅ Webhook 签名验证通过: pipeline={pipeline.get('name')}")
        else:
            # 没有配置 secret，直接允许通过
            print(
                f"🔓 Webhook 未配置签名验证，直接允许通过: pipeline={pipeline.get('name')}"
            )

        # 解析 Webhook 负载（尝试解析 JSON）
        try:
            payload = json.loads(body.decode("utf-8"))
        except:
            payload = {}

        webhook_event_meta = get_webhook_event(dict(request.headers))
        webhook_event_name = webhook_event_meta.get("event", "")
        webhook_platform = webhook_event_meta.get("platform", "unknown")
        if not is_build_webhook_event(webhook_event_name):
            print(
                f"⚠️ 忽略非构建类 webhook 事件: platform={webhook_platform}, event={webhook_event_name}, pipeline={pipeline.get('name')}"
            )
            return JSONResponse(
                {
                    "message": "非 Push/Tag Push 事件，已忽略触发",
                    "pipeline": pipeline.get("name"),
                    "event": webhook_event_name,
                    "platform": webhook_platform,
                    "ignored": True,
                }
            )

        # 提取分支信息（不同平台格式不同）
        webhook_branch = None
        webhook_tag = None

        # 首先尝试从 ref 字段提取分支（最可靠的方式）
        if "ref" in payload:
            ref = payload["ref"]
            print(f"🔍 Webhook ref 字段: {ref}")

            # 处理分支引用：refs/heads/branch_name
            if ref.startswith("refs/heads/"):
                webhook_branch = ref.replace("refs/heads/", "")
                print(f"✅ 从 refs/heads/ 提取分支: {webhook_branch}")
            # 处理标签引用：refs/tags/tag_name
            elif ref.startswith("refs/tags/"):
                webhook_tag = ref.replace("refs/tags/", "")
                print(f"✅ 从 refs/tags/ 提取标签: {webhook_tag}")
            # GitLab: ref = main (可能已经是分支名，不包含 refs/ 前缀)
            elif not ref.startswith("refs/"):
                webhook_branch = ref
                print(f"✅ 从 ref 直接提取分支（GitLab格式）: {webhook_branch}")

        # 如果从 ref 字段提取失败，尝试从合并请求/拉取请求中提取目标分支
        if not webhook_branch:
            # Gitee/GitHub: 从 pull_request 字段提取目标分支
            if "pull_request" in payload:
                pr = payload["pull_request"]
                # Gitee/GitHub: base.ref 是目标分支
                if "base" in pr and "ref" in pr["base"]:
                    webhook_branch = pr["base"]["ref"]
                    print(f"✅ 从 pull_request.base.ref 提取目标分支: {webhook_branch}")
            # GitLab: 从 merge_request 字段提取目标分支
            elif "merge_request" in payload:
                mr = payload["merge_request"]
                # GitLab: target_branch 是目标分支
                if "target_branch" in mr:
                    webhook_branch = mr["target_branch"]
                    print(
                        f"✅ 从 merge_request.target_branch 提取目标分支: {webhook_branch}"
                    )

        # 记录提取结果
        if webhook_branch:
            print(f"📌 成功提取的 webhook_branch: {webhook_branch}")
        else:
            print(f"⚠️ 未能从 payload 中提取分支信息")
            print(f"   可用的 payload 字段: {list(payload.keys())}")

        if webhook_tag:
            if not pipeline.get("tag_build_enabled", False):
                return JSONResponse(
                    {
                        "message": "标签推送事件，流水线未启用 Tag 构建，已忽略触发",
                        "pipeline": pipeline.get("name"),
                        "ref": payload.get("ref"),
                        "tag": webhook_tag,
                        "ignored": True,
                    }
                )

            _require_valid_git_tag_for_image(webhook_tag)

            from backend.handlers import pipeline_to_task_config

            build_manager = BuildManager()
            pipeline_id = pipeline["pipeline_id"]
            branch = webhook_tag
            tags = [webhook_tag]
            webhook_dedupe = build_webhook_dedupe_key(
                pipeline_id,
                payload.get("ref") or f"refs/tags/{webhook_tag}",
                payload,
                dict(request.headers),
            )
            delivery_result = manager.reserve_webhook_delivery(
                webhook_dedupe["dedupe_key"],
                pipeline_id,
                event=webhook_dedupe.get("event"),
                platform=webhook_dedupe.get("platform"),
                ref=webhook_dedupe.get("ref"),
                commit_sha=webhook_dedupe.get("commit_sha"),
                delivery_id=webhook_dedupe.get("delivery_id"),
            )
            if delivery_result.get("duplicate"):
                print(
                    f"🚫 重复 webhook 已忽略: pipeline={pipeline.get('name')}, ref={webhook_dedupe.get('ref')}, task_id={delivery_result.get('task_id')}"
                )
                return JSONResponse(
                    {
                        "message": "重复 Webhook 已忽略",
                        "status": "duplicate",
                        "pipeline": pipeline.get("name"),
                        "task_id": delivery_result.get("task_id"),
                        "tag": webhook_tag,
                        "ref_type": "tag",
                        "ref_name": webhook_tag,
                    }
                )
            task_config = pipeline_to_task_config(
                pipeline,
                trigger_source="webhook",
                branch=branch,
                tag=webhook_tag,
                webhook_branch=None,
                branch_tag_mapping={},
                git_ref_type="tag",
                git_ref_name=webhook_tag,
            )
            duplicate_result = manager.check_duplicate_task(
                pipeline_id, task_config, debounce_seconds=3
            )
            if duplicate_result == "debounced":
                return JSONResponse(
                    {
                        "message": "触发过于频繁，相同标签的触发已被屏蔽（3秒内）",
                        "status": "debounced",
                        "pipeline": pipeline.get("name"),
                        "tag": webhook_tag,
                        "ref_type": "tag",
                        "ref_name": webhook_tag,
                    }
                )

            task_id = build_manager._trigger_task_from_config(task_config)
            manager.complete_webhook_delivery(
                webhook_dedupe["dedupe_key"], task_id, status="created"
            )
            task_snapshot = build_manager.task_manager.get_task(task_id)
            is_queued = task_snapshot.get("status") == "pending"
            queue_length = manager.get_queue_length(pipeline_id)
            webhook_info = {
                "branch": branch,
                "tag": webhook_tag,
                "tags": tags,
                "ref_type": "tag",
                "ref_name": webhook_tag,
                "event": request.headers.get("x-gitee-event")
                or request.headers.get("x-gitlab-event")
                or request.headers.get("x-github-event", "unknown"),
                "platform": (
                    "gitee"
                    if "x-gitee-event" in request.headers
                    else ("gitlab" if "x-gitlab-event" in request.headers else "github")
                ),
            }
            if payload.get("repository"):
                webhook_info["repository"] = payload["repository"].get("name", "")

            manager.record_trigger(
                pipeline_id,
                task_id,
                trigger_source="webhook",
                trigger_info=webhook_info,
            )
            OperationLogger.log(
                "webhook",
                "pipeline_trigger",
                {
                    "pipeline_id": pipeline_id,
                    "pipeline_name": pipeline.get("name"),
                    "task_id": task_id,
                    "tag": webhook_tag,
                    "tags": tags,
                    "branch": branch,
                    "ref_type": "tag",
                    "ref_name": webhook_tag,
                    "trigger_source": "webhook",
                    "webhook_info": webhook_info,
                },
            )
            return JSONResponse(
                {
                    "message": (
                        "任务已创建并进入队列"
                        if is_queued
                        else "构建任务已启动"
                    ),
                    "status": "queued" if is_queued else "started",
                    "task_id": task_id,
                    "queue_length": queue_length,
                    "pipeline": pipeline.get("name"),
                    "branch": branch,
                    "tag": webhook_tag,
                    "tags": tags,
                    "ref_type": "tag",
                    "ref_name": webhook_tag,
                }
            )

        # 统一分支策略处理（与手动触发保持一致）
        # 支持新的webhook_branch_strategy字段，同时兼容旧的webhook_branch_filter和webhook_use_push_branch字段
        webhook_branch_strategy = pipeline.get("webhook_branch_strategy")
        webhook_allowed_branches = pipeline.get("webhook_allowed_branches", [])
        webhook_branch_filter = pipeline.get("webhook_branch_filter", False)
        webhook_use_push_branch = pipeline.get("webhook_use_push_branch", True)
        configured_branch = pipeline.get("branch")
        branch_tag_mapping = pipeline.get("branch_tag_mapping", {}) or {}
        mapped_branch_rules = (
            list(branch_tag_mapping.keys())
            if isinstance(branch_tag_mapping, dict)
            else []
        )
        effective_allowed_branches = (
            webhook_allowed_branches
            if webhook_allowed_branches and len(webhook_allowed_branches) > 0
            else mapped_branch_rules
        )

        # 如果没有新策略字段，根据旧字段推断策略
        if not webhook_branch_strategy:
            if webhook_allowed_branches and len(webhook_allowed_branches) > 0:
                webhook_branch_strategy = (
                    "select_branches"
                    if webhook_use_push_branch
                    else "select_configured"
                )
            elif webhook_branch_filter:
                webhook_branch_strategy = (
                    "select_branches" if mapped_branch_rules else "filter_match"
                )
            elif webhook_use_push_branch:
                webhook_branch_strategy = "use_push"
            else:
                webhook_branch_strategy = "use_configured"

        # 调试信息：输出配置值
        print(f"🔍 Webhook 分支配置:")
        print(f"   - webhook_branch_strategy: {webhook_branch_strategy}")
        print(f"   - webhook_allowed_branches: {webhook_allowed_branches}")
        print(f"   - branch_tag_mapping_rules: {mapped_branch_rules}")
        print(f"   - effective_allowed_branches: {effective_allowed_branches}")
        print(f"   - configured_branch: {configured_branch}")
        print(f"   - webhook_branch: {webhook_branch}")

        branch_resolution = resolve_pipeline_webhook_branch(
            webhook_branch_strategy,
            webhook_branch,
            configured_branch,
            effective_allowed_branches,
        )

        if branch_resolution.get("error"):
            print(
                f"❌ {webhook_branch_strategy} 策略要求 webhook 提供分支信息，但提取失败"
            )
            return JSONResponse(
                {
                    "message": f"无法触发构建：{webhook_branch_strategy} 策略要求 webhook 提供分支信息",
                    "pipeline": pipeline.get("name"),
                    "error": branch_resolution["error"],
                    "strategy": webhook_branch_strategy,
                },
                status_code=400,
            )

        if branch_resolution.get("ignored"):
            reason_messages = {
                "branch_not_allowed": "分支不匹配允许规则",
                "branch_not_matched": "分支不匹配配置分支规则",
                "not_configured_branch": "推送分支不是配置分支",
            }
            ignore_message = reason_messages.get(
                branch_resolution.get("reason"), "分支不匹配"
            )
            print(
                f"⚠️ {ignore_message}，忽略触发: webhook_branch={webhook_branch}, configured={configured_branch}, allowed={webhook_allowed_branches}"
            )
            return JSONResponse(
                {
                    "message": f"{ignore_message}，已忽略触发（推送分支: {webhook_branch}, 配置分支: {configured_branch}）",
                    "pipeline": pipeline.get("name"),
                    "webhook_branch": webhook_branch,
                    "configured_branch": configured_branch,
                    "allowed_branches": effective_allowed_branches,
                    "ignored": True,
                }
            )

        branch = branch_resolution.get("branch")
        if webhook_branch_strategy == "use_configured":
            print(f"✅ 推送分支匹配配置分支，使用配置分支构建: {branch}")
        elif webhook_branch_strategy == "select_configured":
            print(f"✅ 分支匹配允许规则，使用配置分支构建: {branch}")
        elif webhook_branch_strategy == "select_branches":
            print(f"✅ 分支匹配允许规则，使用推送分支: {branch}")
        elif webhook_branch_strategy == "filter_match":
            print(f"✅ 分支匹配配置规则，使用推送分支: {branch}")
        else:
            print(f"✅ 使用推送分支构建: {branch}")

        # 如果最终没有确定分支，报错
        if not branch:
            print(f"❌ 无法触发构建: pipeline={pipeline.get('name')}, 无法确定分支")
            return JSONResponse(
                {
                    "message": "无法触发构建：无法确定分支",
                    "pipeline": pipeline.get("name"),
                    "error": "missing_branch",
                },
                status_code=400,
            )

        # 调试信息：输出最终确定的分支（详细总结）
        print(f"📊 分支确定总结:")
        print(f"   - 原始 ref 字段: {payload.get('ref', 'N/A')}")
        print(f"   - 提取的 webhook_branch: {webhook_branch}")
        print(f"   - 配置的 configured_branch: {configured_branch}")
        print(f"   - 分支策略: {webhook_branch_strategy}")
        print(f"   - 最终使用的 branch: {branch}")
        if webhook_branch and branch != webhook_branch:
            print(
                f"   ⚠️ 警告：最终使用的分支 ({branch}) 与 webhook 推送的分支 ({webhook_branch}) 不一致！"
            )
        elif webhook_branch and branch == webhook_branch:
            print(f"   ✅ 确认：最终使用的分支与 webhook 推送的分支一致")

        # 使用webhook推送的分支来查找标签映射（如果有的话）
        branch_for_tag_mapping = webhook_branch if webhook_branch else branch

        # 获取标签列表（支持单个标签或多个标签）
        tags = resolve_branch_tags(branch_for_tag_mapping, branch_tag_mapping)

        webhook_dedupe = build_webhook_dedupe_key(
            pipeline["pipeline_id"],
            payload.get("ref") or f"refs/heads/{branch}",
            payload,
            dict(request.headers),
        )
        delivery_result = manager.reserve_webhook_delivery(
            webhook_dedupe["dedupe_key"],
            pipeline["pipeline_id"],
            event=webhook_dedupe.get("event"),
            platform=webhook_dedupe.get("platform"),
            ref=webhook_dedupe.get("ref"),
            commit_sha=webhook_dedupe.get("commit_sha"),
            delivery_id=webhook_dedupe.get("delivery_id"),
        )
        if delivery_result.get("duplicate"):
            print(
                f"🚫 重复 webhook 已忽略: pipeline={pipeline.get('name')}, ref={webhook_dedupe.get('ref')}, task_id={delivery_result.get('task_id')}"
            )
            return JSONResponse(
                {
                    "message": "重复 Webhook 已忽略",
                    "status": "duplicate",
                    "pipeline": pipeline.get("name"),
                    "task_id": delivery_result.get("task_id"),
                    "branch": branch,
                    "tags": tags,
                }
            )

        # 为每个标签创建任务
        from backend.handlers import pipeline_to_task_config

        build_manager = BuildManager()
        pipeline_id = pipeline["pipeline_id"]

        # 生成第一个标签的任务配置（用于综合检查）
        # 如果多个标签，使用第一个标签的配置进行检查
        first_tag = tags[0] if tags else None
        if first_tag:
            print(
                f"🔍 [Webhook触发] 开始综合检查: pipeline={pipeline.get('name')}, branch={branch}, tag={first_tag}"
            )
            first_task_config = pipeline_to_task_config(
                pipeline,
                trigger_source="webhook",
                branch=branch,
                tag=first_tag,
                webhook_branch=webhook_branch,
                branch_tag_mapping=branch_tag_mapping,
                git_ref_type="branch",
                git_ref_name=branch,
            )
            print(
                f"🔍 [Webhook触发] 任务配置已生成: pipeline_id={pipeline_id[:8]}..., branch={first_task_config.get('branch')}, tag={first_task_config.get('tag')}"
            )

            # 使用综合检查方法统一检查防抖、运行中任务和队列
            duplicate_result = manager.check_duplicate_task(
                pipeline_id, first_task_config, debounce_seconds=3
            )

            if duplicate_result == "debounced":
                # 防抖时间内的相同配置，直接屏蔽
                print(
                    f"🚫 流水线 {pipeline.get('name')} 触发被屏蔽（3秒内相同信息）: branch={branch}, tag={first_tag}"
                )
                return JSONResponse(
                    {
                        "message": "触发过于频繁，相同信息的触发已被屏蔽（3秒内）",
                        "status": "debounced",
                        "pipeline": pipeline.get("name"),
                        "branch": branch,
                        "tag": first_tag,
                    }
                )

            # 相同配置正在运行或已在队列：仍创建任务并强制排队，不丢弃 webhook 触发
            webhook_force_queue = duplicate_result in (
                "running_same_config",
                "queued_same_config",
            )
            if webhook_force_queue:
                print(
                    f"📋 流水线 {pipeline.get('name')} webhook 将排队（{duplicate_result}）: branch={branch}, tag={first_tag}"
                )
        else:
            webhook_force_queue = False

        # 基于统一队列创建任务；同流水线串行由调度器保证
        print(
            f"🔍 [Webhook触发] 开始创建流水线任务: pipeline={pipeline.get('name')}, branch={branch}, tags={tags}"
        )

        all_task_ids = []
        queued_task_ids = []
        started_task_ids = []
        
        # 为每个标签创建任务
        for tag in tags:
            print(f"🔍 调用 pipeline_to_task_config:")
            print(f"   - branch 参数: {branch}")
            print(f"   - webhook_branch 参数: {webhook_branch}")
            print(f"   - tag 参数: {tag}")
            task_config = pipeline_to_task_config(
                pipeline,
                trigger_source="webhook",
                branch=branch,
                tag=tag,
                webhook_branch=webhook_branch,
                branch_tag_mapping=branch_tag_mapping,
                git_ref_type="branch",
                git_ref_name=branch,
            )
            print(
                f"🔍 pipeline_to_task_config 返回的 task_config.branch: {task_config.get('branch')}"
            )
            
            # 创建任务：先落库为 pending，再由统一调度器决定是否启动
            task_id = build_manager._trigger_task_from_config(task_config)
            all_task_ids.append(task_id)
            task_snapshot = build_manager.task_manager.get_task(task_id)
            if task_snapshot.get("status") == "running":
                started_task_ids.append(task_id)
                print(
                    f"✅ [任务创建] 已创建并启动任务: task_id={task_id[:8]}..., branch={branch}, tag={tag}"
                )
            else:
                queued_task_ids.append(task_id)
                print(
                    f"✅ [任务创建] 已创建排队任务: task_id={task_id[:8]}..., branch={branch}, tag={tag}"
                )
        
        # 提取 webhook 相关信息
        if all_task_ids:
            manager.complete_webhook_delivery(
                webhook_dedupe["dedupe_key"], all_task_ids[0], status="created"
            )
        else:
            manager.release_webhook_delivery(webhook_dedupe["dedupe_key"])

        webhook_info = {
            "branch": branch,
            "tags": tags,  # 添加标签列表信息
            "ref_type": "branch",
            "ref_name": branch,
            "event": request.headers.get("x-gitee-event")
            or request.headers.get("x-gitlab-event")
            or request.headers.get("x-github-event", "unknown"),
            "platform": (
                "gitee"
                if "x-gitee-event" in request.headers
                else ("gitlab" if "x-gitlab-event" in request.headers else "github")
            ),
        }

        # 尝试从 payload 中提取更多信息
        if payload:
            if "commits" in payload and payload["commits"]:
                webhook_info["commit_count"] = len(payload["commits"])
                webhook_info["last_commit"] = (
                    payload["commits"][0].get("message", "")[:100]
                    if payload["commits"]
                    else ""
                )
            if "repository" in payload:
                webhook_info["repository"] = payload["repository"].get("name", "")

        # 根据任务状态返回不同的响应
        if queued_task_ids:
            # 有排队任务
            task_id = all_task_ids[0] if all_task_ids else queued_task_ids[0]
            queue_length = manager.get_queue_length(pipeline_id)
            
            # 记录触发并绑定任务（webhook 触发，只绑定第一个任务）
            manager.record_trigger(
                pipeline["pipeline_id"],
                task_id,
                trigger_source="webhook",
                trigger_info=webhook_info,
            )

            # 记录操作日志
            OperationLogger.log(
                "webhook",
                "pipeline_trigger",
                {
                    "pipeline_id": pipeline["pipeline_id"],
                    "pipeline_name": pipeline.get("name"),
                    "task_id": task_id,
                    "task_ids": all_task_ids if len(all_task_ids) > 1 else None,
                    "tags": tags,
                    "branch": branch,
                    "trigger_source": "webhook",
                    "webhook_info": webhook_info,
                },
            )
            
            if len(tags) > 1:
                print(
                    f"🔔 Webhook 触发，已创建 {len(all_task_ids)} 个任务，{len(queued_task_ids)} 个待执行: pipeline={pipeline.get('name')}, branch={branch}, tags={tags}"
                )
            else:
                print(
                    f"🔔 Webhook 触发，已创建任务并加入队列: pipeline={pipeline.get('name')}, branch={branch}, tag={tags[0]}"
                )
            
            return JSONResponse(
                {
                    "message": (
                        f"已创建 {len(all_task_ids)} 个任务，{len(queued_task_ids)} 个待执行"
                        if len(tags) > 1
                        else "任务已创建并进入队列"
                    ),
                    "status": "queued",
                    "task_id": task_id,
                    "task_ids": all_task_ids if len(all_task_ids) > 1 else None,
                    "queue_length": queue_length,
                    "pipeline": pipeline.get("name"),
                    "branch": branch,
                    "tags": tags,
                }
            )
        else:
            # 所有任务都立即启动
            task_id = started_task_ids[0] if started_task_ids else None
            
            # 记录触发并绑定任务（webhook 触发，只绑定第一个任务）
            manager.record_trigger(
                pipeline["pipeline_id"],
                task_id,
                trigger_source="webhook",
                trigger_info=webhook_info,
            )

            # 记录操作日志
            OperationLogger.log(
                "webhook",
                "pipeline_trigger",
                {
                    "pipeline_id": pipeline["pipeline_id"],
                    "pipeline_name": pipeline.get("name"),
                    "task_id": task_id,
                    "task_ids": started_task_ids if len(started_task_ids) > 1 else None,
                    "tags": tags,
                    "branch": branch,
                    "trigger_source": "webhook",
                    "webhook_info": webhook_info,
                },
            )
            
            if len(tags) > 1:
                print(
                    f"🔔 Webhook 触发，已启动 {len(started_task_ids)} 个构建任务: pipeline={pipeline.get('name')}, branch={branch}, tags={tags}"
                )
            else:
                print(
                    f"🔔 Webhook 触发，已启动构建任务: pipeline={pipeline.get('name')}, branch={branch}, tag={tags[0]}"
                )

            return JSONResponse(
                {
                    "message": (
                        f"已启动 {len(started_task_ids)} 个构建任务"
                        if len(tags) > 1
                        else "构建任务已启动"
                    ),
                    "status": "started",
                    "task_id": task_id,
                    "task_ids": started_task_ids if len(started_task_ids) > 1 else None,
                    "tags": tags,
                    "pipeline": pipeline.get("name"),
                    "branch": branch,
                }
            )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Webhook 处理失败: {str(e)}")


# === 部署配置 Webhook 触发 ===
@router.post("/webhook/deploy/{webhook_token}")
async def deploy_webhook_trigger(webhook_token: str, request: Request):
    """部署配置 Webhook 触发端点（支持 GitHub/GitLab/Gitee）"""
    try:
        # 获取请求体（原始字节）
        body = await request.body()

        client_ip = (
            (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
            or (request.client.host if request.client else "")
        )
        ua = (request.headers.get("user-agent") or "")[:120]
        print(
            f"📥 [部署Webhook] 收到请求 token={webhook_token[:8]}... "
            f"client={client_ip} body_len={len(body)} ua={ua!r}"
        )

        # 从 DeployConfig 表查询部署配置
        from backend.database import get_db_session
        from backend.models import DeployConfig

        db = get_db_session()
        try:
            deploy_config = (
                db.query(DeployConfig)
                .filter(DeployConfig.webhook_token == webhook_token)
                .first()
            )

            if not deploy_config:
                print(f"❌ 未找到部署配置: webhook_token={webhook_token}")
                raise HTTPException(status_code=404, detail="部署配置不存在")

            print(f"✅ 找到部署配置: config_id={deploy_config.config_id[:8]}, app_name={deploy_config.app_name}")
        finally:
            db.close()

        # 验证 Webhook 签名（可选）
        webhook_secret = deploy_config.webhook_secret
        if webhook_secret:
            signature_verified = False
            signature_found = False

            # GitHub: X-Hub-Signature-256 或 X-Hub-Signature
            if "x-hub-signature-256" in request.headers:
                signature = request.headers["x-hub-signature-256"]
                signature_found = True
                from backend.pipeline_manager import PipelineManager

                manager = PipelineManager()
                signature_verified = manager.verify_webhook_signature(
                    body, signature, webhook_secret, "sha256"
                )
            elif "x-hub-signature" in request.headers:
                signature = request.headers["x-hub-signature"]
                signature_found = True
                from backend.pipeline_manager import PipelineManager

                manager = PipelineManager()
                signature_verified = manager.verify_webhook_signature(
                    body, signature, webhook_secret, "sha1"
                )
            # GitLab: X-Gitlab-Token
            elif "x-gitlab-token" in request.headers:
                gitlab_token = request.headers["x-gitlab-token"]
                signature_found = True
                signature_verified = gitlab_token == webhook_secret
            # Gitee: X-Gitee-Token
            elif "x-gitee-token" in request.headers:
                gitee_token = request.headers["x-gitee-token"]
                if gitee_token and gitee_token.strip():
                    signature_found = True
                    signature_verified = gitee_token == webhook_secret

            # 如果提供了签名但验证失败，则拒绝请求
            if signature_found and not signature_verified:
                print(
                    f"❌ Webhook 签名验证失败: config_id={deploy_config.config_id[:8]}"
                )
                raise HTTPException(status_code=403, detail="Webhook 签名验证失败")

        # 解析 Webhook 负载（尝试解析 JSON）
        try:
            payload = json.loads(body.decode("utf-8"))
        except:
            payload = {}

        # 提取分支信息（不同平台格式不同）
        webhook_branch = None
        # GitHub: ref = refs/heads/main
        if "ref" in payload:
            ref = payload["ref"]
            if ref.startswith("refs/heads/"):
                webhook_branch = ref.replace("refs/heads/", "")
        # GitLab: ref = main (可能已经是分支名)
        if not webhook_branch and "ref" in payload:
            ref = payload["ref"]
            if not ref.startswith("refs/"):
                webhook_branch = ref

        # 应用分支策略
        webhook_branch_strategy = deploy_config.webhook_branch_strategy or "use_push"
        webhook_allowed_branches = deploy_config.webhook_allowed_branches or []
        configured_branch = None  # 部署配置没有配置分支的概念，所以这里为None

        # 根据分支策略决定是否触发
        should_trigger = True
        if webhook_branch_strategy == "select_branches":
            # 选择分支触发策略：只允许匹配的分支触发
            if webhook_branch:
                if not matches_any_branch_rule(webhook_branch, webhook_allowed_branches):
                    should_trigger = False
                    print(
                        f"⚠️ 分支不匹配允许规则，忽略触发: webhook_branch={webhook_branch}, allowed={webhook_allowed_branches}"
                    )
        elif webhook_branch_strategy == "filter_match":
            # 只允许匹配分支触发：部署配置没有配置分支，所以这个策略不适用
            # 如果配置了这个策略但没有配置分支，则允许所有分支触发
            pass
        elif webhook_branch_strategy == "use_configured":
            # 使用配置分支构建：部署配置没有配置分支，所以这个策略不适用
            # 如果配置了这个策略，则允许所有分支触发
            pass
        # use_push: 使用推送分支构建，允许所有分支触发

        if not should_trigger:
            return JSONResponse(
                {
                    "message": f"分支不在允许列表中，已忽略触发（推送分支: {webhook_branch}）",
                    "webhook_branch": webhook_branch,
                    "allowed_branches": webhook_allowed_branches,
                    "ignored": True,
                }
            )

        # 触发部署配置（标记为 webhook 来源）
        build_manager = BuildTaskManager()
        config_id = deploy_config.config_id
        print(
            f"📥 [部署Webhook] 即将执行: config_id={config_id[:8]} "
            f"app={deploy_config.app_name!r} strategy={webhook_branch_strategy} "
            f"parsed_branch={webhook_branch!r}"
        )
        result_task_id = build_manager.execute_deploy_task(
            config_id, trigger_source="webhook"
        )

        print(
            f"🔔 部署配置 Webhook 触发，已启动部署任务: config_id={config_id[:8]}, task_id={result_task_id[:8]}（trigger_source=webhook）"
        )

        # 写入任务日志，便于在「任务管理」中查看触发来源与分支信息
        try:
            allowed_txt = (
                ", ".join(webhook_allowed_branches)
                if webhook_allowed_branches
                else "(未限制)"
            )
            build_manager.add_log(
                result_task_id,
                (
                    f"📥 由 Webhook 触发部署\n"
                    f"  应用: {deploy_config.app_name or '-'}\n"
                    f"  配置 ID: {config_id}\n"
                    f"  解析分支: {webhook_branch or '(请求体中无 ref/分支，构建后推送等场景常见)'}\n"
                    f"  分支策略: {webhook_branch_strategy}\n"
                    f"  允许分支: {allowed_txt}\n"
                ),
            )
        except Exception as log_err:
            print(f"⚠️ [部署Webhook] 写入任务触发日志失败: {log_err}")

        return JSONResponse(
            {
                "message": "部署任务已启动",
                "status": "started",
                "task_id": result_task_id,
                "deploy_config_id": config_id,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Webhook 处理失败: {str(e)}")


# === Git 数据源管理 ===


class CreateGitSourceRequest(BaseModel):
    team_id: str
    name: str
    git_url: str
    description: str = ""
    branches: list = []
    tags: list = []
    default_branch: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    dockerfiles: Optional[dict] = None  # Dockerfile 字典
    scope: str = "personal"  # personal | team
    visibility: str = "private"  # private | team_public


class UpdateGitSourceRequest(BaseModel):
    name: Optional[str] = None
    git_url: Optional[str] = None
    description: Optional[str] = None
    branches: Optional[list] = None
    tags: Optional[list] = None
    default_branch: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    dockerfiles: Optional[dict] = None  # Dockerfile 字典
    scope: Optional[str] = None
    visibility: Optional[str] = None


@router.get("/git-sources")
async def list_git_sources(
    http_request: Request,
    query: Optional[str] = Query(None, description="模糊搜索关键词，匹配名称、URL、描述"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取所有 Git 数据源，支持模糊查询"""
    try:
        user_id = _resolve_user_id(http_request)
        manager = GitSourceManager()
        sources = manager.list_sources(query=query)
        from backend.database import get_db_session
        from backend.models import GitSource

        db = get_db_session()
        try:
            filtered = []
            for s in sources:
                sid = s.get("source_id")
                row = db.query(GitSource).filter(GitSource.source_id == sid).first()
                if not row:
                    continue
                if team_id and row.team_id != team_id:
                    continue
                if user_can_access_resource(db, user_id, "git_source", row):
                    s["my_permission"] = get_effective_permission(
                        db, user_id, "git_source", sid
                    )
                    filtered.append(s)
            sources = filtered
        finally:
            db.close()
        return JSONResponse({"sources": sources, "total": len(sources)})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取数据源列表失败: {str(e)}")


@router.get("/git-sources/{source_id}")
async def get_git_source(source_id: str, http_request: Request):
    """获取 Git 数据源详情"""
    try:
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "git_source", source_id, "view")
        finally:
            db.close()
        manager = GitSourceManager()
        source = manager.get_source(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="数据源不存在")
        return JSONResponse(source)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取数据源失败: {str(e)}")


@router.post("/git-sources")
async def create_git_source(request: CreateGitSourceRequest, http_request: Request):
    """创建 Git 数据源"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        scope = (request.scope or "personal").strip().lower()
        visibility = (request.visibility or "private").strip().lower()
        if scope not in ("personal", "team"):
            raise HTTPException(status_code=400, detail="scope 必须是 personal 或 team")
        if visibility not in ("private", "team_public"):
            raise HTTPException(
                status_code=400, detail="visibility 必须是 private 或 team_public"
            )

        db = get_db_session()
        try:
            require_team_member(db, request.team_id, user_id)
            if scope == "team":
                require_team_admin(db, request.team_id, user_id)
            else:
                visibility = "private"
        finally:
            db.close()

        manager = GitSourceManager()
        source_updated = False

        if scope == "personal":
            existing = manager.get_personal_source_by_url(
                request.team_id, user_id, request.git_url
            )
            if existing:
                manager.update_source(
                    source_id=existing["source_id"],
                    name=request.name,
                    description=request.description,
                    branches=request.branches,
                    tags=request.tags,
                    default_branch=request.default_branch,
                    username=request.username,
                    password=request.password,
                )
                if request.dockerfiles:
                    for dockerfile_path, content in request.dockerfiles.items():
                        manager.update_dockerfile(
                            existing["source_id"], dockerfile_path, content
                        )
                source_id = existing["source_id"]
                source_updated = True
            else:
                source_id = manager.create_source(
                    name=request.name,
                    git_url=request.git_url,
                    description=request.description,
                    branches=request.branches,
                    tags=request.tags,
                    default_branch=request.default_branch,
                    username=request.username,
                    password=request.password,
                    dockerfiles=request.dockerfiles or {},
                    team_id=request.team_id,
                    created_by=user_id,
                    scope=scope,
                    visibility=visibility,
                )
        else:
            source_id = manager.create_source(
                name=request.name,
                git_url=request.git_url,
                description=request.description,
                branches=request.branches,
                tags=request.tags,
                default_branch=request.default_branch,
                username=request.username,
                password=request.password,
                dockerfiles=request.dockerfiles or {},
                team_id=request.team_id,
                created_by=user_id,
                scope=scope,
                visibility=visibility,
            )

        if not source_updated:
            db = get_db_session()
            try:
                grant_creator_admin(db, "git_source", source_id, user_id)
            finally:
                db.close()

        # 记录操作日志
        OperationLogger.log(
            username,
            "git_source_create" if not source_updated else "git_source_update",
            {
                "source_id": source_id,
                "name": request.name,
                "git_url": request.git_url,
                "scope": scope,
                "visibility": visibility,
            },
        )

        return JSONResponse(
            {
                "source_id": source_id,
                "message": "数据源更新成功" if source_updated else "数据源创建成功",
                "source_updated": source_updated,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建数据源失败: {str(e)}")


@router.put("/git-sources/{source_id}")
async def update_git_source(
    source_id: str, request: UpdateGitSourceRequest, http_request: Request
):
    """更新 Git 数据源"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session
        from backend.models import GitSource

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "git_source", source_id, "edit")
            row = (
                db.query(GitSource).filter(GitSource.source_id == source_id).first()
            )
            if not row:
                raise HTTPException(status_code=404, detail="数据源不存在")

            scope_update = request.scope
            visibility_update = request.visibility
            if scope_update is not None or visibility_update is not None:
                if not row.team_id:
                    raise HTTPException(
                        status_code=400, detail="无团队归属的数据源不可修改范围"
                    )
                require_team_admin(db, row.team_id, user_id)
                if scope_update is not None:
                    s = (scope_update or "personal").strip().lower()
                    if s not in ("personal", "team"):
                        raise HTTPException(
                            status_code=400, detail="scope 必须是 personal 或 team"
                        )
                if visibility_update is not None:
                    v = (visibility_update or "private").strip().lower()
                    if v not in ("private", "team_public"):
                        raise HTTPException(
                            status_code=400,
                            detail="visibility 必须是 private 或 team_public",
                        )
                effective_scope = (
                    (scope_update or row.scope or "personal").strip().lower()
                )
                if effective_scope == "personal":
                    visibility_update = "private"
        finally:
            db.close()
        manager = GitSourceManager()

        success = manager.update_source(
            source_id=source_id,
            name=request.name,
            git_url=request.git_url,
            description=request.description,
            branches=request.branches,
            tags=request.tags,
            default_branch=request.default_branch,
            username=request.username,
            password=request.password,
            scope=request.scope,
            visibility=request.visibility,
        )

        if not success:
            raise HTTPException(status_code=404, detail="数据源不存在")

        # 更新 Dockerfile（如果有）
        if request.dockerfiles is not None:
            source = manager.get_source(source_id, include_password=True)
            if source:
                # 先清空现有的 Dockerfile（如果需要完全替换）
                # 这里我们只更新提供的 Dockerfile，不删除其他的
                for dockerfile_path, content in request.dockerfiles.items():
                    manager.update_dockerfile(source_id, dockerfile_path, content)

        # 记录操作日志
        OperationLogger.log(username, "git_source_update", {"source_id": source_id})

        return JSONResponse({"message": "数据源更新成功"})
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新数据源失败: {str(e)}")


@router.delete("/git-sources/{source_id}")
async def delete_git_source(source_id: str, http_request: Request):
    """删除 Git 数据源"""
    try:
        username = require_auth(http_request)
        user_id = _resolve_user_id(http_request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "git_source", source_id, "admin")
        finally:
            db.close()
        manager = GitSourceManager()

        success = manager.delete_source(source_id)
        if not success:
            raise HTTPException(status_code=404, detail="数据源不存在")

        # 记录操作日志
        OperationLogger.log(username, "git_source_delete", {"source_id": source_id})

        return JSONResponse({"message": "数据源已删除"})
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"删除数据源失败: {str(e)}")


@router.get("/git-sources/{source_id}/dockerfiles")
async def get_dockerfiles(source_id: str, http_request: Request):
    """获取数据源的所有 Dockerfile"""
    try:
        get_current_username(http_request)  # 验证登录
        manager = GitSourceManager()
        source = manager.get_source(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="数据源不存在")

        dockerfiles = source.get("dockerfiles", {})
        return JSONResponse(
            {"dockerfiles": dockerfiles, "dockerfile_paths": list(dockerfiles.keys())}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"获取 Dockerfile 列表失败: {str(e)}"
        )


@router.post("/git-sources/scan-dockerfiles")
async def scan_dockerfiles(
    git_url: str = Body(..., embed=True, description="Git 仓库地址"),
    branch: str = Body(..., embed=True, description="分支名称"),
    source_id: Optional[str] = Body(
        None, embed=True, description="数据源 ID（如果提供，将使用数据源的认证信息）"
    ),
    username: Optional[str] = Body(None, embed=True, description="Git 用户名（可选）"),
    password: Optional[str] = Body(None, embed=True, description="Git 密码（可选）"),
    http_request: Request = None,
):
    """扫描 Git 仓库指定分支的 Dockerfile"""
    import subprocess
    import tempfile
    import shutil
    import os
    from urllib.parse import urlparse, urlunparse, quote

    try:
        get_current_username(http_request)  # 验证登录

        # 如果提供了 source_id，从数据源获取认证信息
        if source_id:
            source_manager = GitSourceManager()
            source = source_manager.get_source(source_id, include_password=False)
            if source:
                auth_config = source_manager.get_auth_config(source_id)
                if auth_config.get("username"):
                    username = username or auth_config.get("username")
                if auth_config.get("password"):
                    password = password or auth_config.get("password")

        # 如果提供了用户名和密码，嵌入到 URL 中
        clone_url = git_url
        if username and password and git_url.startswith("https://"):
            parsed = urlparse(git_url)
            # 对用户名和密码进行URL编码，避免特殊字符（如@）导致URL格式错误
            encoded_username = quote(username, safe="")
            encoded_password = quote(password, safe="")
            clone_url = urlunparse(
                (
                    parsed.scheme,
                    f"{encoded_username}:{encoded_password}@{parsed.netloc}",
                    parsed.path,
                    parsed.params,
                    parsed.query,
                    parsed.fragment,
                )
            )

        # 临时克隆仓库以扫描 Dockerfile
        temp_dir = tempfile.mkdtemp()
        dockerfiles = {}

        try:
            # 准备克隆命令
            clone_cmd = [
                "git",
                "clone",
                "--depth",
                "1",
                "--branch",
                branch,
                clone_url,
                temp_dir,
            ]

            clone_result = subprocess.run(
                clone_cmd, capture_output=True, text=True, timeout=60
            )

            if clone_result.returncode == 0:
                # 扫描 Dockerfile（递归查找）
                for root, dirs, files in os.walk(temp_dir):
                    # 跳过 .git 目录
                    if ".git" in root.split(os.sep):
                        continue

                    for file in files:
                        # 检查是否是 Dockerfile（不区分大小写，支持多种命名）
                        file_lower = file.lower()
                        if file_lower.startswith("dockerfile") or file_lower.endswith(
                            ".dockerfile"
                        ):
                            file_path = os.path.join(root, file)
                            relative_path = os.path.relpath(file_path, temp_dir)

                            try:
                                with open(file_path, "r", encoding="utf-8") as f:
                                    dockerfiles[relative_path] = (
                                        file  # 只保存文件名，不保存内容
                                    )
                                    print(f"✅ 扫描到 Dockerfile: {relative_path}")
                            except Exception as e:
                                print(f"⚠️ 读取 Dockerfile 失败 {relative_path}: {e}")
            else:
                error_msg = clone_result.stderr.strip()
                if (
                    "Authentication failed" in error_msg
                    or "Permission denied" in error_msg
                    or "fatal: could not read Username" in error_msg
                ):
                    raise HTTPException(
                        status_code=403,
                        detail="仓库访问被拒绝，请检查认证信息是否正确",
                    )
                elif (
                    "not found" in error_msg.lower()
                    or "does not exist" in error_msg.lower()
                ):
                    raise HTTPException(
                        status_code=404,
                        detail=f"分支 '{branch}' 不存在或仓库不存在",
                    )
                else:
                    raise HTTPException(
                        status_code=400, detail=f"无法克隆仓库: {error_msg}"
                    )
        finally:
            # 清理临时目录
            shutil.rmtree(temp_dir, ignore_errors=True)

        # 返回 Dockerfile 文件名列表（按路径排序）
        dockerfile_paths = sorted(dockerfiles.keys())
        return JSONResponse(
            {
                "dockerfiles": dockerfile_paths,
                "dockerfile_map": dockerfiles,  # 路径到文件名的映射
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"扫描 Dockerfile 失败: {str(e)}")


@router.get("/git-sources/{source_id}/dockerfiles/{dockerfile_path:path}")
async def get_dockerfile(source_id: str, dockerfile_path: str, http_request: Request):
    """获取指定 Dockerfile 的内容"""
    try:
        get_current_username(http_request)  # 验证登录
        manager = GitSourceManager()
        content = manager.get_dockerfile(source_id, dockerfile_path)
        if content is None:
            raise HTTPException(status_code=404, detail="Dockerfile 不存在")

        return JSONResponse({"dockerfile_path": dockerfile_path, "content": content})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取 Dockerfile 失败: {str(e)}")


@router.put("/git-sources/{source_id}/dockerfiles/{dockerfile_path:path}")
async def update_dockerfile(
    source_id: str,
    dockerfile_path: str,
    content: str = Body(..., embed=True, description="Dockerfile 内容"),
    http_request: Request = None,
):
    """更新或创建 Dockerfile"""
    try:
        get_current_username(http_request)  # 验证登录
        manager = GitSourceManager()

        success = manager.update_dockerfile(source_id, dockerfile_path, content)
        if not success:
            raise HTTPException(status_code=404, detail="数据源不存在")

        return JSONResponse(
            {"message": "Dockerfile 已保存", "dockerfile_path": dockerfile_path}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"保存 Dockerfile 失败: {str(e)}")


@router.delete("/git-sources/{source_id}/dockerfiles/{dockerfile_path:path}")
async def delete_dockerfile(
    source_id: str, dockerfile_path: str, http_request: Request
):
    """删除 Dockerfile"""
    try:
        get_current_username(http_request)  # 验证登录
        manager = GitSourceManager()

        success = manager.delete_dockerfile(source_id, dockerfile_path)
        if not success:
            raise HTTPException(status_code=404, detail="Dockerfile 不存在")

        return JSONResponse(
            {"message": "Dockerfile 已删除", "dockerfile_path": dockerfile_path}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除 Dockerfile 失败: {str(e)}")


@router.post("/git-sources/{source_id}/dockerfiles/{dockerfile_path:path}/commit")
async def commit_dockerfile(
    source_id: str,
    dockerfile_path: str,
    branch: str = Body(..., embed=True, description="目标分支"),
    commit_message: str = Body(None, embed=True, description="提交信息（可选）"),
    http_request: Request = None,
):
    """提交 Dockerfile 到 Git 仓库"""
    import subprocess
    import tempfile
    import shutil
    from urllib.parse import urlparse, urlunparse, quote

    try:
        username = get_current_username(http_request)  # 验证登录
        manager = GitSourceManager()

        # 获取数据源信息
        source = manager.get_source(source_id, include_password=True)
        if not source:
            raise HTTPException(status_code=404, detail="数据源不存在")

        # 获取 Dockerfile 内容
        dockerfile_content = manager.get_dockerfile(source_id, dockerfile_path)
        if not dockerfile_content:
            raise HTTPException(status_code=404, detail="Dockerfile 不存在")

        # 获取认证信息
        auth_config = manager.get_auth_config(source_id)
        git_url = source["git_url"]
        username_auth = auth_config.get("username")
        password_auth = auth_config.get("password")

        # 构建带认证信息的 URL
        verify_url = git_url
        if username_auth and password_auth and git_url.startswith("https://"):
            parsed = urlparse(git_url)
            # 对用户名和密码进行URL编码，避免特殊字符（如@）导致URL格式错误
            encoded_username = quote(username_auth, safe="")
            encoded_password = quote(password_auth, safe="")
            verify_url = urlunparse(
                (
                    parsed.scheme,
                    f"{encoded_username}:{encoded_password}@{parsed.netloc}",
                    parsed.path,
                    parsed.params,
                    parsed.query,
                    parsed.fragment,
                )
            )

        # 创建临时目录
        temp_dir = tempfile.mkdtemp()

        try:
            # 克隆仓库
            clone_cmd = [
                "git",
                "clone",
                "--depth",
                "1",
                "--branch",
                branch,
                verify_url,
                temp_dir,
            ]
            clone_result = subprocess.run(
                clone_cmd, capture_output=True, text=True, timeout=60
            )

            if clone_result.returncode != 0:
                # 如果分支不存在，尝试克隆默认分支然后切换
                if (
                    "not found" in clone_result.stderr.lower()
                    or "does not exist" in clone_result.stderr.lower()
                ):
                    # 先克隆默认分支
                    default_branch = source.get("default_branch") or "main"
                    clone_cmd_default = [
                        "git",
                        "clone",
                        "--depth",
                        "1",
                        "--branch",
                        default_branch,
                        verify_url,
                        temp_dir,
                    ]
                    clone_result_default = subprocess.run(
                        clone_cmd_default, capture_output=True, text=True, timeout=60
                    )

                    if clone_result_default.returncode != 0:
                        raise HTTPException(
                            status_code=400,
                            detail=f"无法克隆仓库: {clone_result_default.stderr.strip()}",
                        )

                    # 切换到目标分支（如果不存在则创建）
                    checkout_cmd = ["git", "checkout", "-b", branch]
                    checkout_result = subprocess.run(
                        checkout_cmd,
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )

                    # 如果分支已存在，直接切换
                    if checkout_result.returncode != 0:
                        checkout_cmd = ["git", "checkout", branch]
                        checkout_result = subprocess.run(
                            checkout_cmd,
                            cwd=temp_dir,
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        if checkout_result.returncode != 0:
                            raise HTTPException(
                                status_code=400,
                                detail=f"无法切换到分支 {branch}: {checkout_result.stderr.strip()}",
                            )
                else:
                    raise HTTPException(
                        status_code=400,
                        detail=f"无法克隆仓库: {clone_result.stderr.strip()}",
                    )

            # 先拉取最新更改，确保与远程同步
            fetch_cmd = ["git", "fetch", "origin", branch]
            fetch_result = subprocess.run(
                fetch_cmd, cwd=temp_dir, capture_output=True, text=True, timeout=30
            )

            # 尝试合并远程更改
            merge_cmd = ["git", "merge", f"origin/{branch}", "--no-edit"]
            merge_result = subprocess.run(
                merge_cmd, cwd=temp_dir, capture_output=True, text=True, timeout=30
            )

            # 如果有冲突，使用本地版本（ours）
            if merge_result.returncode != 0:
                # 检查是否有冲突
                status_cmd = ["git", "status", "--porcelain"]
                status_result = subprocess.run(
                    status_cmd, cwd=temp_dir, capture_output=True, text=True, timeout=10
                )

                if "UU" in status_result.stdout or "AA" in status_result.stdout:
                    # 有冲突，使用本地版本
                    checkout_ours_cmd = ["git", "checkout", "--ours", dockerfile_path]
                    subprocess.run(
                        checkout_ours_cmd,
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    # 添加解决冲突的文件
                    add_cmd = ["git", "add", dockerfile_path]
                    subprocess.run(
                        add_cmd,
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    # 继续合并
                    continue_cmd = ["git", "merge", "--continue", "--no-edit"]
                    subprocess.run(
                        continue_cmd,
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                else:
                    # 其他错误，重置合并
                    abort_cmd = ["git", "merge", "--abort"]
                    subprocess.run(
                        abort_cmd,
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )

            # 写入 Dockerfile
            dockerfile_full_path = os.path.join(temp_dir, dockerfile_path)
            os.makedirs(os.path.dirname(dockerfile_full_path), exist_ok=True)

            with open(dockerfile_full_path, "w", encoding="utf-8") as f:
                f.write(dockerfile_content)

            # 配置 Git 用户信息（如果没有配置）
            config_cmd = ["git", "config", "user.name"]
            config_result = subprocess.run(
                config_cmd, cwd=temp_dir, capture_output=True, text=True, timeout=10
            )
            if config_result.returncode != 0 or not config_result.stdout.strip():
                subprocess.run(
                    ["git", "config", "user.name", "app2docker"],
                    cwd=temp_dir,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                subprocess.run(
                    ["git", "config", "user.email", "app2docker@localhost"],
                    cwd=temp_dir,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )

            # 添加文件
            add_cmd = ["git", "add", dockerfile_path]
            add_result = subprocess.run(
                add_cmd, cwd=temp_dir, capture_output=True, text=True, timeout=10
            )

            if add_result.returncode != 0:
                raise HTTPException(
                    status_code=500,
                    detail=f"添加文件到 Git 失败: {add_result.stderr.strip()}",
                )

            # 提交
            commit_msg = commit_message or f"Update {dockerfile_path} via app2docker"
            commit_cmd = ["git", "commit", "-m", commit_msg]
            commit_result = subprocess.run(
                commit_cmd, cwd=temp_dir, capture_output=True, text=True, timeout=30
            )

            if commit_result.returncode != 0:
                # 检查是否没有更改
                if "nothing to commit" in commit_result.stdout.lower():
                    return JSONResponse(
                        {
                            "success": True,
                            "message": "没有更改需要提交",
                            "no_changes": True,
                        }
                    )
                raise HTTPException(
                    status_code=500, detail=f"提交失败: {commit_result.stderr.strip()}"
                )

            # 推送到远程
            push_cmd = ["git", "push", "origin", branch]
            push_result = subprocess.run(
                push_cmd, cwd=temp_dir, capture_output=True, text=True, timeout=60
            )

            if push_result.returncode != 0:
                raise HTTPException(
                    status_code=500, detail=f"推送失败: {push_result.stderr.strip()}"
                )

            # 记录操作日志
            OperationLogger.log(
                username,
                "commit_dockerfile",
                {
                    "source_id": source_id,
                    "dockerfile_path": dockerfile_path,
                    "branch": branch,
                    "commit_message": commit_msg,
                },
            )

            return JSONResponse(
                {
                    "success": True,
                    "message": f"Dockerfile 已成功提交并推送到分支 {branch}",
                    "branch": branch,
                    "commit_message": commit_msg,
                }
            )

        finally:
            # 清理临时目录
            shutil.rmtree(temp_dir, ignore_errors=True)

    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"提交 Dockerfile 失败: {str(e)}")


# ==================== 资源包管理 API ====================


@router.post("/resource-packages/upload")
async def upload_resource_package(
    request: Request,
    package_file: UploadFile = File(...),
    description: str = Form(""),
    extract: bool = Form(True),
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
    team_id_form: Optional[str] = Form(None, description="当前团队 ID（Form 字段，与 query 二选一）"),
):
    """上传资源包"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        effective_team_id = (team_id or team_id_form or "").strip() or None
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope_from_request(db, username, effective_team_id)
        finally:
            db.close()

        # 读取文件数据
        file_data = await package_file.read()

        if not file_data:
            raise HTTPException(status_code=400, detail="文件为空")

        # 上传资源包
        manager = ResourcePackageManager()
        package_info = manager.upload_package(
            file_data=file_data,
            filename=package_file.filename,
            description=description,
            extract=extract,
            team_id=scoped_team_id,
            created_by=user_id,
        )

        db2 = get_db_session()
        try:
            grant_creator_admin(
                db2, "resource_package", package_info["package_id"], user_id
            )
        finally:
            db2.close()

        # 记录操作日志
        OperationLogger.log(
            username,
            "resource_package_upload",
            {
                "package_id": package_info["package_id"],
                "filename": package_file.filename,
                "size": package_info["size"],
            },
        )

        return JSONResponse(
            {
                "success": True,
                "package": package_info,
                "message": "资源包上传成功",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"上传资源包失败: {str(e)}")


@router.get("/resource-packages")
async def list_resource_packages(
    request: Request,
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取资源包列表"""
    try:
        from backend.database import get_db_session
        from backend.models import ResourcePackage

        user_id = _resolve_user_id(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
        finally:
            db.close()
        manager = ResourcePackageManager()
        packages = manager.list_packages(team_id=scoped_team_id)

        db = get_db_session()
        try:
            filtered = []
            for pkg in packages:
                pid = pkg.get("package_id")
                row = (
                    db.query(ResourcePackage)
                    .filter(ResourcePackage.package_id == pid)
                    .first()
                )
                if row and user_can_access_resource(
                    db, user_id, "resource_package", row
                ):
                    pkg["my_permission"] = get_effective_permission(
                        db, user_id, "resource_package", pid
                    )
                    filtered.append(pkg)
            packages = filtered
        finally:
            db.close()

        return JSONResponse(
            {
                "success": True,
                "packages": packages,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取资源包列表失败: {str(e)}")


@router.get("/resource-packages/{package_id}")
async def get_resource_package(
    request: Request,
    package_id: str,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """获取资源包信息"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            require_resource_permission(
                db, user_id, "resource_package", package_id, "view"
            )
        finally:
            db.close()
        manager = ResourcePackageManager()
        package_info = manager.get_package(package_id)

        if not package_info:
            raise HTTPException(status_code=404, detail="资源包不存在")

        return JSONResponse(
            {
                "success": True,
                "package": package_info,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取资源包信息失败: {str(e)}")


@router.delete("/resource-packages/{package_id}")
async def delete_resource_package(
    request: Request,
    package_id: str,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """删除资源包"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            require_resource_permission(
                db, user_id, "resource_package", package_id, "admin"
            )
        finally:
            db.close()

        manager = ResourcePackageManager()
        success = manager.delete_package(package_id)

        if not success:
            raise HTTPException(status_code=404, detail="资源包不存在")

        # 记录操作日志
        OperationLogger.log(
            username,
            "resource_package_delete",
            {
                "package_id": package_id,
            },
        )

        return JSONResponse(
            {
                "success": True,
                "message": "资源包已删除",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"删除资源包失败: {str(e)}")


@router.get("/resource-packages/{package_id}/content")
async def get_resource_package_content(
    request: Request,
    package_id: str,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """获取资源包文件内容（仅文本文件）"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            require_resource_permission(
                db, user_id, "resource_package", package_id, "view"
            )
        finally:
            db.close()
        manager = ResourcePackageManager()
        package_info = manager.get_package(package_id)

        if not package_info:
            raise HTTPException(status_code=404, detail="资源包不存在")

        # 检查是否为文本文件
        filename = package_info.get("filename", "")
        text_extensions = [
            ".txt",
            ".json",
            ".yaml",
            ".yml",
            ".xml",
            ".properties",
            ".conf",
            ".config",
            ".ini",
            ".env",
            ".sh",
            ".bash",
            ".py",
            ".js",
            ".ts",
            ".java",
            ".go",
            ".rs",
            ".md",
            ".log",
            ".sql",
            ".csv",
            ".html",
            ".css",
            ".scss",
            ".less",
            ".vue",
            ".tsx",
            ".jsx",
            ".dockerfile",
            ".gitignore",
            ".gitattributes",
            ".editorconfig",
        ]

        filename_lower = filename.lower()
        is_text_file = any(filename_lower.endswith(ext) for ext in text_extensions)

        if not is_text_file:
            raise HTTPException(
                status_code=400, detail="该文件不是文本文件，无法在线编辑"
            )

        # 读取文件内容
        package_dir = os.path.join("data/resource_packages", package_id)
        file_path = os.path.join(package_dir, filename)

        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="文件不存在")

        # 检查文件大小（限制为1MB）
        file_size = os.path.getsize(file_path)
        if file_size > 1024 * 1024:
            raise HTTPException(
                status_code=400, detail="文件过大（超过1MB），无法在线编辑"
            )

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
        except UnicodeDecodeError:
            # 尝试其他编码
            try:
                with open(file_path, "r", encoding="gbk") as f:
                    content = f.read()
            except:
                raise HTTPException(
                    status_code=400, detail="文件编码不支持，无法在线编辑"
                )

        return JSONResponse(
            {
                "success": True,
                "content": content,
                "filename": filename,
                "encoding": "utf-8",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取资源包内容失败: {str(e)}")


@router.put("/resource-packages/{package_id}/content")
async def update_resource_package_content(
    request: Request,
    package_id: str,
    content: str = Body(..., embed=True, description="文件内容"),
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """更新资源包文件内容（仅文本文件）"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            require_resource_permission(
                db, user_id, "resource_package", package_id, "edit"
            )
        finally:
            db.close()

        manager = ResourcePackageManager()
        package_info = manager.get_package(package_id)

        if not package_info:
            raise HTTPException(status_code=404, detail="资源包不存在")

        # 检查是否为文本文件
        filename = package_info.get("filename", "")
        text_extensions = [
            ".txt",
            ".json",
            ".yaml",
            ".yml",
            ".xml",
            ".properties",
            ".conf",
            ".config",
            ".ini",
            ".env",
            ".sh",
            ".bash",
            ".py",
            ".js",
            ".ts",
            ".java",
            ".go",
            ".rs",
            ".md",
            ".log",
            ".sql",
            ".csv",
            ".html",
            ".css",
            ".scss",
            ".less",
            ".vue",
            ".tsx",
            ".jsx",
            ".dockerfile",
            ".gitignore",
            ".gitattributes",
            ".editorconfig",
        ]

        filename_lower = filename.lower()
        is_text_file = any(filename_lower.endswith(ext) for ext in text_extensions)

        if not is_text_file:
            raise HTTPException(
                status_code=400, detail="该文件不是文本文件，无法在线编辑"
            )

        # 保存文件内容
        package_dir = os.path.join("data/resource_packages", package_id)
        file_path = os.path.join(package_dir, filename)

        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="文件不存在")

        # 备份原文件
        backup_path = file_path + ".bak"
        try:
            import shutil

            shutil.copy2(file_path, backup_path)
        except:
            pass

        try:
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)

            # 更新文件大小
            new_size = len(content.encode("utf-8"))
            if not manager.update_package_size(package_id, new_size):
                raise HTTPException(status_code=404, detail="资源包不存在")

            # 删除备份文件
            if os.path.exists(backup_path):
                os.remove(backup_path)

            # 记录操作日志
            OperationLogger.log(
                username,
                "resource_package_edit",
                {
                    "package_id": package_id,
                    "filename": filename,
                },
            )

            return JSONResponse(
                {
                    "success": True,
                    "message": "文件已保存",
                }
            )
        except Exception as e:
            # 恢复备份
            if os.path.exists(backup_path):
                shutil.copy2(backup_path, file_path)
            raise e

    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新资源包内容失败: {str(e)}")


# === 主机资源管理 ===
class HostRequest(BaseModel):
    name: str
    host: str
    port: int = 22
    username: str = ""
    password: Optional[str] = None
    private_key: Optional[str] = None
    key_password: Optional[str] = None
    description: str = ""
    team_id: str


class HostUpdateRequest(BaseModel):
    name: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    password: Optional[str] = None
    private_key: Optional[str] = None
    key_password: Optional[str] = None
    docker_enabled: Optional[bool] = None
    docker_version: Optional[str] = None
    description: Optional[str] = None


class SSHTestRequest(BaseModel):
    host: str
    port: int = 22
    username: str = ""
    password: Optional[str] = None
    private_key: Optional[str] = None
    key_password: Optional[str] = None


@router.post("/hosts/test-ssh")
async def test_ssh_connection(request: Request, ssh_test: SSHTestRequest):
    """测试SSH连接"""
    try:
        username = get_current_username(request)
        manager = HostManager()

        result = manager.test_ssh_connection(
            host=ssh_test.host,
            port=ssh_test.port,
            username=ssh_test.username,
            password=ssh_test.password,
            private_key=ssh_test.private_key,
            key_password=ssh_test.key_password,
        )

        # 记录操作日志
        OperationLogger.log(
            username,
            "host_test_ssh",
            {"host": ssh_test.host, "success": result.get("success", False)},
        )

        return JSONResponse(result)
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"测试SSH连接失败: {str(e)}")


@router.post("/hosts/{host_id}/test-ssh")
def test_host_ssh_connection(
    request: Request,
    host_id: str,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """使用已保存的配置测试SSH连接"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_host_in_team(db, user_id, host_id, scoped_team_id)
        finally:
            db.close()
        manager = HostManager()

        # 获取完整的主机信息（包含密码/私钥）
        host_info = manager.get_host_full(host_id)
        if not host_info:
            raise HTTPException(status_code=404, detail="主机不存在")

        # 使用已保存的配置进行测试
        result = manager.test_ssh_connection(
            host=host_info["host"],
            port=host_info["port"],
            username=host_info["username"],
            password=host_info.get("password"),
            private_key=host_info.get("private_key"),
            key_password=host_info.get("key_password"),
            relay_agent_id=host_info.get("relay_agent_id"),
        )

        # 如果测试成功且检测到Docker版本，更新主机信息
        if result.get("success") and result.get("docker_version"):
            manager.update_host(
                host_id=host_id, docker_version=result.get("docker_version")
            )

        # 记录操作日志
        OperationLogger.log(
            username,
            "host_test_ssh",
            {
                "host_id": host_id,
                "host": host_info["host"],
                "success": result.get("success", False),
                "docker_available": result.get("docker_available", False),
            },
        )

        return JSONResponse(result)
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"测试SSH连接失败: {str(e)}")


@router.get("/hosts")
async def list_hosts(
    request: Request,
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取主机列表"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
        finally:
            db.close()
        manager = HostManager()
        hosts = manager.list_hosts(team_id=scoped_team_id)
        return JSONResponse({"hosts": hosts})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取主机列表失败: {str(e)}")


@router.get("/hosts/{host_id}")
async def get_host(
    request: Request,
    host_id: str,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """获取主机详情"""
    try:
        from backend.database import get_db_session

        db = get_db_session()
        try:
            user_id = _resolve_user_id(request)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_host_in_team(db, user_id, host_id, scoped_team_id)
        finally:
            db.close()
        manager = HostManager()
        host = manager.get_host(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        return JSONResponse(host)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取主机详情失败: {str(e)}")


@router.post("/hosts")
async def add_host(request: Request, host_req: HostRequest):
    """添加主机"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(
                db, user_id, host_req.team_id or None
            )
        finally:
            db.close()
        manager = HostManager()

        host_info = manager.add_host(
            name=host_req.name,
            host=host_req.host,
            port=host_req.port,
            username=host_req.username,
            password=host_req.password,
            private_key=host_req.private_key,
            key_password=host_req.key_password,
            docker_enabled=False,  # 默认不支持，通过检测后自动更新
            description=host_req.description,
            team_id=scoped_team_id,
            created_by=user_id,
        )

        # 记录操作日志
        OperationLogger.log(
            username,
            "host_add",
            {
                "host_id": host_info["host_id"],
                "name": host_info["name"],
                "host": host_info["host"],
            },
        )

        return JSONResponse({"success": True, "host": host_info})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"添加主机失败: {str(e)}")


@router.put("/hosts/{host_id}")
async def update_host(
    request: Request,
    host_id: str,
    host_req: HostUpdateRequest,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """更新主机"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_host_in_team(db, user_id, host_id, scoped_team_id)
        finally:
            db.close()
        manager = HostManager()

        host_info = manager.update_host(
            host_id=host_id,
            name=host_req.name,
            host=host_req.host,
            port=host_req.port,
            username=host_req.username,
            password=host_req.password,
            private_key=host_req.private_key,
            key_password=host_req.key_password,
            docker_enabled=host_req.docker_enabled,
            docker_version=host_req.docker_version,
            description=host_req.description,
        )

        if not host_info:
            raise HTTPException(status_code=404, detail="主机不存在")

        # 记录操作日志
        OperationLogger.log(
            username, "host_update", {"host_id": host_id, "name": host_info.get("name")}
        )

        return JSONResponse({"success": True, "host": host_info})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新主机失败: {str(e)}")


@router.delete("/hosts/{host_id}")
async def delete_host(
    request: Request,
    host_id: str,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """删除主机"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_host_in_team(db, user_id, host_id, scoped_team_id)
        finally:
            db.close()
        manager = HostManager()

        success = manager.delete_host(host_id)
        if not success:
            raise HTTPException(status_code=404, detail="主机不存在")

        # 记录操作日志
        OperationLogger.log(username, "host_delete", {"host_id": host_id})

        return JSONResponse({"success": True, "message": "主机已删除"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除主机失败: {str(e)}")


# ==================== Agent主机管理 ====================


class AgentHostRequest(BaseModel):
    team_id: str
    group_id: Optional[str] = None
    name: str
    host_type: str = "agent"  # agent 或 portainer
    description: str = ""
    portainer_url: Optional[str] = None
    portainer_auth_mode: Optional[str] = "apiKey"  # apiKey | password
    portainer_api_key: Optional[str] = None
    portainer_username: Optional[str] = None
    portainer_password: Optional[str] = None
    portainer_endpoint_id: Optional[int] = None


class AgentHostUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    portainer_url: Optional[str] = None
    portainer_auth_mode: Optional[str] = None
    portainer_api_key: Optional[str] = None
    portainer_username: Optional[str] = None
    portainer_password: Optional[str] = None
    portainer_endpoint_id: Optional[int] = None


class PendingHostApproveRequest(BaseModel):
    name: str  # 主机名称（必需）
    description: str = ""  # 描述（可选）


class AgentSecretRequest(BaseModel):
    name: str = ""  # 密钥名称/描述


class PortainerTestRequest(BaseModel):
    portainer_url: str
    endpoint_id: int
    auth_mode: str = "apiKey"  # apiKey | password
    api_key: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None


class PortainerTestByHostRequest(BaseModel):
    portainer_url: Optional[str] = None
    endpoint_id: Optional[int] = None


class PortainerListEndpointsRequest(BaseModel):
    portainer_url: str
    endpoint_id: int = 0
    auth_mode: str = "apiKey"
    api_key: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None


class PortainerListEndpointsByHostRequest(BaseModel):
    portainer_url: Optional[str] = None


class DeployTaskCreateRequest(BaseModel):
    team_id: str
    config_content: str
    registry: Optional[str] = None
    tag: Optional[str] = None
    webhook_token: Optional[str] = None  # Webhook token（如果为空则自动生成）
    webhook_secret: Optional[str] = None  # Webhook 密钥
    webhook_branch_strategy: Optional[str] = None  # 分支策略
    webhook_allowed_branches: Optional[List[str]] = None  # 允许触发的分支列表


class DeployTaskExecuteRequest(BaseModel):
    target_names: Optional[List[str]] = None
    trigger_source: Optional[str] = None


@router.post("/agent-hosts/test-portainer")
async def test_portainer_connection(request: Request, test_req: PortainerTestRequest):
    """测试 Portainer 连接"""
    try:
        manager = AgentHostManager()
        result = manager.test_portainer_connection(
            test_req.portainer_url,
            test_req.endpoint_id,
            api_key=test_req.api_key,
            auth_mode=test_req.auth_mode or "apiKey",
            username=test_req.username,
            password=test_req.password,
        )
        return JSONResponse(result)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"测试连接失败: {str(e)}")


@router.post("/agent-hosts/{host_id}/test-portainer")
def test_portainer_connection_by_host(
    request: Request, host_id: str, test_req: PortainerTestByHostRequest
):
    """使用已保存的 API Key 测试指定 Portainer 主机连接"""
    try:
        manager = AgentHostManager()
        host = manager.get_agent_host(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        if host.get("host_type") != "portainer":
            raise HTTPException(status_code=400, detail="该主机不是 Portainer 类型")

        from backend.database import get_db_session
        from backend.models import AgentHost

        db = get_db_session()
        try:
            from backend.agent_host_manager import _portainer_credentials_configured

            host_obj = db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
            if not host_obj or not _portainer_credentials_configured(host_obj):
                raise HTTPException(
                    status_code=400, detail="Portainer 认证凭据未配置"
                )

            portainer_url = test_req.portainer_url or host_obj.portainer_url
            endpoint_id = (
                test_req.endpoint_id
                if test_req.endpoint_id is not None
                else host_obj.portainer_endpoint_id
            )

            if not portainer_url:
                raise HTTPException(status_code=400, detail="Portainer URL 未配置")
            if endpoint_id is None:
                raise HTTPException(status_code=400, detail="Portainer Endpoint 未配置")

            if host_obj.relay_agent_id and portainer_url != host_obj.portainer_url:
                raise HTTPException(400, "代理服务地址必须与已保存的目标一致")
            mode = host_obj.portainer_auth_mode or "apiKey"
            if mode == "password":
                result = manager.test_portainer_connection(
                    str(portainer_url),
                    int(endpoint_id),
                    relay_agent_id=host_obj.relay_agent_id,
                    auth_mode="password",
                    username=host_obj.portainer_username,
                    password=host_obj.portainer_password,
                )
            else:
                from backend.agent_host_manager import portainer_key

                result = manager.test_portainer_connection(
                    str(portainer_url),
                    int(endpoint_id),
                    relay_agent_id=host_obj.relay_agent_id,
                    api_key=portainer_key(host_obj),
                    auth_mode="apiKey",
                )
            return JSONResponse(result)
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"测试连接失败: {str(e)}")


@router.post("/agent-hosts/list-portainer-endpoints")
async def list_portainer_endpoints(
    request: Request, test_req: PortainerListEndpointsRequest
):
    """获取 Portainer Endpoints 列表"""
    try:
        from backend.portainer_client import PortainerClient

        client = PortainerClient.from_host_credentials(
            test_req.portainer_url,
            0,
            api_key=test_req.api_key,
            username=test_req.username,
            password=test_req.password,
            auth_mode=test_req.auth_mode or "apiKey",
        )

        # 获取所有 endpoints
        endpoints = client._request("GET", "/endpoints", timeout=5)

        return JSONResponse(
            {
                "success": True,
                "endpoints": [
                    {"id": ep.get("Id"), "name": ep.get("Name"), "type": ep.get("Type")}
                    for ep in endpoints
                ],
            }
        )
    except Exception as e:
        import traceback

        traceback.print_exc()
        return JSONResponse(
            {
                "success": False,
                "message": f"获取 Endpoints 列表失败: {str(e)}",
                "endpoints": [],
            }
        )


@router.post("/agent-hosts/{host_id}/list-portainer-endpoints")
def list_portainer_endpoints_by_host(
    request: Request, host_id: str, req: PortainerListEndpointsByHostRequest
):
    """使用已保存的 API Key 获取指定 Portainer 主机的 Endpoints 列表"""
    try:
        manager = AgentHostManager()
        host = manager.get_agent_host(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        if host.get("host_type") != "portainer":
            raise HTTPException(status_code=400, detail="该主机不是 Portainer 类型")

        from backend.database import get_db_session
        from backend.models import AgentHost
        from backend.agent_host_manager import (
            _portainer_credentials_configured,
            create_portainer_client_from_host,
        )

        db = get_db_session()
        try:
            host_obj = db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
            if not host_obj or not _portainer_credentials_configured(host_obj):
                raise HTTPException(
                    status_code=400, detail="Portainer 认证凭据未配置"
                )

            portainer_url = req.portainer_url or host_obj.portainer_url
            if not portainer_url:
                raise HTTPException(status_code=400, detail="Portainer URL 未配置")

            client = create_portainer_client_from_host(host_obj, endpoint_id=0)
            endpoints = client._request("GET", "/endpoints", timeout=5)

            return JSONResponse(
                {
                    "success": True,
                    "endpoints": [
                        {
                            "id": ep.get("Id"),
                            "name": ep.get("Name"),
                            "type": ep.get("Type"),
                        }
                        for ep in endpoints
                    ],
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        return JSONResponse(
            {
                "success": False,
                "message": f"获取 Endpoints 列表失败: {str(e)}",
                "endpoints": [],
            }
        )


@router.get("/agent-hosts/{host_id}/stacks")
def get_portainer_stacks(request: Request, host_id: str):
    """获取 Portainer 主机的 Stack 列表"""
    try:
        manager = AgentHostManager()
        host = manager.get_agent_host(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        if host.get("host_type") != "portainer":
            raise HTTPException(status_code=400, detail="该主机不是 Portainer 类型")

        from backend.database import get_db_session
        from backend.models import AgentHost
        from backend.agent_host_manager import (
            _portainer_credentials_configured,
            create_portainer_client_from_host,
        )

        db = get_db_session()
        try:
            host_obj = db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
            if not host_obj or not _portainer_credentials_configured(host_obj):
                raise HTTPException(
                    status_code=400, detail="Portainer 认证凭据未配置"
                )

            client = create_portainer_client_from_host(host_obj)
            stacks = client.list_stacks()
            return JSONResponse(
                {
                    "success": True,
                    "stacks": [
                        {
                            "id": s.get("Id"),
                            "name": s.get("Name"),
                            "status": s.get("Status"),
                            "created_at": s.get("CreationDate"),
                            "updated_at": s.get("UpdateDate"),
                            "endpoint_id": s.get("EndpointId", s.get("EndpointID")),
                        }
                        for s in stacks
                    ],
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取 Stack 列表失败: {str(e)}")


@router.get("/agent-hosts/{host_id}/stacks/{stack_id}")
def get_portainer_stack_details(request: Request, host_id: str, stack_id: int):
    """获取 Portainer 主机指定 Stack 详情"""
    try:
        manager = AgentHostManager()
        host = manager.get_agent_host(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        if host.get("host_type") != "portainer":
            raise HTTPException(status_code=400, detail="该主机不是 Portainer 类型")

        from backend.database import get_db_session
        from backend.models import AgentHost
        from backend.agent_host_manager import (
            _portainer_credentials_configured,
            create_portainer_client_from_host,
        )

        db = get_db_session()
        try:
            host_obj = db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
            if not host_obj or not _portainer_credentials_configured(host_obj):
                raise HTTPException(
                    status_code=400, detail="Portainer 认证凭据未配置"
                )

            client = create_portainer_client_from_host(host_obj)
            stack = client.get_stack(stack_id)
            stack_file = client._request(
                "GET",
                f"/stacks/{stack_id}/file",
                params={"endpointId": int(host_obj.portainer_endpoint_id)},
            )
            return JSONResponse(
                {
                    "success": True,
                    "stack": {
                        "id": stack.get("Id"),
                        "name": stack.get("Name"),
                        "status": stack.get("Status"),
                        "created_at": stack.get("CreationDate"),
                        "updated_at": stack.get("UpdateDate"),
                        "compose_content": stack_file.get("StackFileContent", ""),
                    },
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取 Stack 详情失败: {str(e)}")


@router.post("/agent-hosts")
def add_agent_host(request: Request, host_req: AgentHostRequest):
    """创建主机（支持 Agent 和 Portainer 类型）"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_team_member(db, host_req.team_id, user_id)
        finally:
            db.close()
        manager = AgentHostManager()

        host_info = manager.add_agent_host(
            name=host_req.name,
            host_type=host_req.host_type,
            description=host_req.description,
            portainer_url=host_req.portainer_url,
            portainer_auth_mode=host_req.portainer_auth_mode,
            portainer_api_key=host_req.portainer_api_key,
            portainer_username=host_req.portainer_username,
            portainer_password=host_req.portainer_password,
            portainer_endpoint_id=host_req.portainer_endpoint_id,
            team_id=host_req.team_id,
            group_id=host_req.group_id,
            created_by=user_id,
        )

        db = get_db_session()
        try:
            grant_creator_admin(db, "agent_host", host_info["host_id"], user_id)
        finally:
            db.close()

        # 如果是 Portainer 类型，创建后立即更新状态
        if host_req.host_type == "portainer" and host_info:
            try:
                updated_info = manager.update_portainer_host_status(
                    host_info["host_id"]
                )
                if updated_info:
                    host_info = updated_info
            except Exception as e:
                # 状态更新失败不影响创建，记录日志即可
                import logging

                logging.warning(f"创建 Portainer 主机后更新状态失败: {e}")

        # 记录操作日志
        OperationLogger.log(
            username,
            "agent_host_add",
            {
                "host_id": host_info["host_id"],
                "name": host_info["name"],
            },
        )

        return JSONResponse({"success": True, "host": host_info})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建Agent主机失败: {str(e)}")


@router.get("/agent-hosts")
async def list_agent_hosts(
    request: Request,
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """获取Agent主机列表"""
    try:
        user_id = _resolve_user_id(request)
        manager = AgentHostManager()
        hosts = manager.list_agent_hosts()
        from backend.local_agent import admin_summary
        from backend.build_workers import worker_state
        from backend.agent_control import peers, is_deploying
        from backend.handlers import docker_builder as local_builder
        from backend.auth import check_role

        local_status = admin_summary(
            hosts, is_admin=bool(team_id) and check_role(get_current_username(request), "admin")
        )
        from backend.database import get_db_session
        from backend.models import AgentHost

        db = get_db_session()
        try:
            def add_agent_state(target, key, scope):
                peer = peers.get(key)
                target["managed"] = peer is not None
                target["deploying"] = is_deploying(key)
                target["service_count"] = len(peer.services) if peer else 0
                if peer:
                    local = {url for url in peer.local_services if url.startswith(("http:", "https:"))}
                    if local:
                        joined = {item.portainer_url for item in db.query(AgentHost).filter_by(
                            team_id=scope, relay_agent_id=key, host_type="portainer")}
                        target["local_portainer"] = "joined" if local & joined else "found"

            if local_status is not None:
                from backend.local_agent import registered_id
                from backend.team_permissions import get_team_member
                member = get_team_member(db, team_id, user_id)
                if registered_id and member and member.role in ("owner", "admin"):
                    local_status["host_id"] = registered_id
                    add_agent_state(local_status, registered_id, team_id)
            filtered = []
            for h in hosts:
                hid = h.get("host_id")
                row = db.query(AgentHost).filter(AgentHost.host_id == hid).first()
                if not row:
                    continue
                if team_id and row.team_id != team_id:
                    continue
                if user_can_access_resource(db, user_id, "agent_host", row):
                    h["my_permission"] = get_effective_permission(
                        db, user_id, "agent_host", hid
                    )
                    if h.get("host_type") == "agent":
                        add_agent_state(h, hid, row.team_id)
                    if h.get("purpose") == "build":
                        h["worker_state"] = worker_state(hid)
                    filtered.append(h)
            hosts = filtered
        finally:
            db.close()
        result = {"hosts": hosts}
        if local_status is not None:
            local_status["local_builder"] = bool(local_builder and local_builder.is_available())
            result["local_agent"] = local_status
        return JSONResponse(result)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取Agent主机列表失败: {str(e)}")


# ==================== 待加入主机管理 ====================
# 注意：这些路由必须在 /agent-hosts/{host_id} 之前定义，避免路径参数冲突


@router.get("/agent-hosts/pending")
async def list_pending_hosts(request: Request):
    """获取待加入主机列表"""
    try:
        username = get_current_username(request)
        from backend.pending_host_manager import pending_host_manager

        pending_hosts = pending_host_manager.list_pending_hosts()
        return JSONResponse({"hosts": pending_hosts})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取待加入主机列表失败: {str(e)}")


@router.post("/agent-hosts/pending/{agent_token}/approve")
async def approve_pending_host(
    request: Request, agent_token: str, host_req: PendingHostApproveRequest
):
    """批准待加入主机，正式加入系统"""
    try:
        username = require_auth(request)
        manager = AgentHostManager()
        from backend.pending_host_manager import pending_host_manager
        from backend.websocket_handler import active_connections

        # 获取待加入主机信息
        pending_host = pending_host_manager.get_pending_host(agent_token)
        if not pending_host:
            raise HTTPException(status_code=404, detail="待加入主机不存在")

        # 获取WebSocket连接
        websocket = pending_host_manager.get_pending_connection(agent_token)
        if not websocket:
            raise HTTPException(
                status_code=400, detail="待加入主机的WebSocket连接不存在"
            )

        # 批准主机（创建数据库记录）
        host_info = manager.approve_pending_host(
            agent_token=agent_token,
            name=host_req.name,
            description=host_req.description,
        )

        host_id = host_info["host_id"]

        # 更新WebSocket连接关联
        # 将连接从待加入列表转移到正式连接列表
        if host_id in active_connections:
            # 如果已有连接，先关闭旧连接
            try:
                old_ws = active_connections[host_id]
                del active_connections[host_id]
                await old_ws.close(code=1000, reason="Replaced by approved host")
            except Exception as e:
                import logging

                logger = logging.getLogger(__name__)
                logger.debug(f"[Routes] 关闭旧连接时出错（可忽略）: {e}")

        # 将WebSocket连接关联到新的host_id
        active_connections[host_id] = websocket

        # 发送批准消息给Agent
        try:
            await websocket.send_json(
                {
                    "type": "approved",
                    "message": "主机已批准加入系统",
                    "host_id": host_id,
                    "name": host_req.name,
                }
            )
        except Exception as e:
            import logging

            logger = logging.getLogger(__name__)
            logger.warning(f"[Routes] 发送批准消息失败: {e}，但主机已创建")

        # 记录操作日志
        OperationLogger.log(
            username,
            "agent_host_approve",
            {
                "host_id": host_id,
                "name": host_req.name,
                "agent_token": agent_token[:16] + "..." if agent_token else "None",
            },
        )

        return JSONResponse(
            {
                "success": True,
                "message": "主机已批准加入系统",
                "host": host_info,
            }
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"批准待加入主机失败: {str(e)}")


@router.delete("/agent-hosts/pending/{agent_token}")
async def reject_pending_host(request: Request, agent_token: str):
    """拒绝待加入主机，关闭连接"""
    try:
        username = require_auth(request)
        from backend.pending_host_manager import pending_host_manager

        # 获取待加入主机信息
        pending_host = pending_host_manager.get_pending_host(agent_token)
        if not pending_host:
            raise HTTPException(status_code=404, detail="待加入主机不存在")

        # 获取WebSocket连接并关闭
        websocket = pending_host_manager.get_pending_connection(agent_token)
        if websocket:
            try:
                await websocket.close(code=1008, reason="Rejected by administrator")
            except Exception as e:
                import logging

                logger = logging.getLogger(__name__)
                logger.debug(f"[Routes] 关闭连接时出错（可忽略）: {e}")

        # 从待加入列表中移除
        pending_host_manager.remove_pending_host(agent_token)

        # 记录操作日志
        OperationLogger.log(
            username,
            "agent_host_reject",
            {"agent_token": agent_token[:16] + "..." if agent_token else "None"},
        )

        return JSONResponse({"success": True, "message": "待加入主机已拒绝"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拒绝待加入主机失败: {str(e)}")


# ==================== Agent主机详情和管理 ====================


@router.get("/agent-hosts/{host_id}")
async def get_agent_host(request: Request, host_id: str):
    """获取Agent主机详情"""
    try:
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "agent_host", host_id, "view")
        finally:
            db.close()
        manager = AgentHostManager()
        host = manager.get_agent_host(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="Agent主机不存在")
        return JSONResponse(host)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取Agent主机详情失败: {str(e)}")


@router.put("/agent-hosts/{host_id}")
def update_agent_host(
    request: Request, host_id: str, host_req: AgentHostUpdateRequest
):
    """更新Agent主机信息"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "agent_host", host_id, "edit")
        finally:
            db.close()
        manager = AgentHostManager()

        host_info = manager.update_host_info(
            host_id=host_id,
            name=host_req.name,
            description=host_req.description,
            portainer_url=host_req.portainer_url,
            portainer_auth_mode=host_req.portainer_auth_mode,
            portainer_api_key=host_req.portainer_api_key,
            portainer_username=host_req.portainer_username,
            portainer_password=host_req.portainer_password,
            portainer_endpoint_id=host_req.portainer_endpoint_id,
        )

        if not host_info:
            raise HTTPException(status_code=404, detail="Agent主机不存在")

        # 如果是 Portainer 类型，更新后立即刷新状态
        if host_info.get("host_type") == "portainer":
            try:
                updated_info = manager.update_portainer_host_status(host_id)
                if updated_info:
                    host_info = updated_info
            except Exception as e:
                # 状态更新失败不影响更新，记录日志即可
                import logging

                logging.warning(f"更新 Portainer 主机后刷新状态失败: {e}")

        # 记录操作日志
        OperationLogger.log(
            username,
            "agent_host_update",
            {"host_id": host_id, "name": host_info.get("name")},
        )

        return JSONResponse({"success": True, "host": host_info})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新Agent主机失败: {str(e)}")


@router.post("/agent-hosts/{host_id}/refresh-status")
def refresh_agent_host_status(request: Request, host_id: str):
    """刷新Agent主机状态"""
    try:
        from backend.database import get_db_session
        user_id = _resolve_user_id(request)
        with get_db_session() as db:
            require_resource_permission(db, user_id, "agent_host", host_id, "view")
        manager = AgentHostManager()
        host = manager.get_agent_host(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="Agent主机不存在")

        # 根据主机类型刷新状态
        if host.get("host_type") == "portainer":
            updated_info = manager.update_portainer_host_status(host_id)
            if updated_info:
                return JSONResponse({"success": True, "host": updated_info})
            else:
                return JSONResponse({"success": False, "message": "状态更新失败"})
        else:
            # Agent 类型的主机状态通过 WebSocket 心跳更新
            return JSONResponse(
                {
                    "success": True,
                    "host": host,
                    "message": "Agent 类型主机状态通过 WebSocket 心跳更新",
                }
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"刷新状态失败: {str(e)}")


@router.delete("/agent-hosts/{host_id}")
async def delete_agent_host(request: Request, host_id: str):
    """删除Agent主机"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(db, user_id, "agent_host", host_id, "admin")
        finally:
            db.close()
        manager = AgentHostManager()

        success = manager.delete_agent_host(host_id)
        if not success:
            raise HTTPException(status_code=404, detail="Agent主机不存在")

        # 记录操作日志
        OperationLogger.log(username, "agent_host_delete", {"host_id": host_id})

        return JSONResponse({"success": True, "message": "Agent主机已删除"})
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除Agent主机失败: {str(e)}")


@router.get("/agent-hosts/{host_id}/deploy-command")
async def get_deploy_command(
    request: Request,
    host_id: str,
    type: str = Query("run", description="部署类型: run 或 stack"),
    agent_image: str = Query(
        "local/app2docker-agent:3.3.0",
        description="Agent镜像",
    ),
    server_url: Optional[str] = Query(None, description="服务器URL（可选）"),
):
    """获取Agent部署命令"""
    try:
        username = get_current_username(request)
        manager = AgentHostManager()

        if type not in ["run", "stack"]:
            raise HTTPException(
                status_code=400, detail="部署类型必须是 'run' 或 'stack'"
            )

        result = manager.generate_deploy_command(
            host_id=host_id,
            deploy_type=type,
            agent_image=agent_image,
            server_url=server_url,
        )

        return JSONResponse(result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"生成部署命令失败: {str(e)}")


# ==================== Agent密钥管理 ====================


@router.get("/agent-secrets")
async def list_agent_secrets(request: Request):
    """获取所有密钥列表"""
    try:
        username = get_current_username(request)
        secret_manager = AgentSecretManager()
        secrets = secret_manager.list_secrets()
        return JSONResponse({"secrets": secrets})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取密钥列表失败: {str(e)}")


@router.post("/agent-secrets")
async def create_agent_secret(request: Request, secret_req: AgentSecretRequest):
    """生成新密钥"""
    try:
        username = require_auth(request)
        secret_manager = AgentSecretManager()

        secret_info = secret_manager.generate_secret(name=secret_req.name)

        OperationLogger.log(
            username,
            "agent_secret_create",
            {"secret_id": secret_info["secret_id"], "name": secret_req.name},
        )

        return JSONResponse(
            {"success": True, "message": "密钥生成成功", "secret": secret_info}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"生成密钥失败: {str(e)}")


@router.put("/agent-secrets/{secret_id}/enable")
async def enable_agent_secret(request: Request, secret_id: str):
    """启用密钥"""
    try:
        username = require_auth(request)
        secret_manager = AgentSecretManager()

        secret_info = secret_manager.enable_secret(secret_id)
        if not secret_info:
            raise HTTPException(status_code=404, detail="密钥不存在")

        OperationLogger.log(username, "agent_secret_enable", {"secret_id": secret_id})

        return JSONResponse(
            {"success": True, "message": "密钥已启用", "secret": secret_info}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"启用密钥失败: {str(e)}")


@router.put("/agent-secrets/{secret_id}/disable")
async def disable_agent_secret(request: Request, secret_id: str):
    """禁用密钥"""
    try:
        username = require_auth(request)
        secret_manager = AgentSecretManager()

        secret_info = secret_manager.disable_secret(secret_id)
        if not secret_info:
            raise HTTPException(status_code=404, detail="密钥不存在")

        OperationLogger.log(username, "agent_secret_disable", {"secret_id": secret_id})

        return JSONResponse(
            {"success": True, "message": "密钥已禁用", "secret": secret_info}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"禁用密钥失败: {str(e)}")


@router.delete("/agent-secrets/{secret_id}")
async def delete_agent_secret(request: Request, secret_id: str):
    """删除密钥"""
    try:
        username = require_auth(request)
        secret_manager = AgentSecretManager()

        success = secret_manager.delete_secret(secret_id)
        if not success:
            raise HTTPException(status_code=404, detail="密钥不存在")

        OperationLogger.log(username, "agent_secret_delete", {"secret_id": secret_id})

        return JSONResponse({"success": True, "message": "密钥已删除"})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除密钥失败: {str(e)}")


@router.put("/agent-secrets/{secret_id}")
async def update_agent_secret(
    request: Request, secret_id: str, secret_req: AgentSecretRequest
):
    """更新密钥信息"""
    try:
        username = require_auth(request)
        secret_manager = AgentSecretManager()

        secret_info = secret_manager.update_secret(secret_id, name=secret_req.name)
        if not secret_info:
            raise HTTPException(status_code=404, detail="密钥不存在")

        OperationLogger.log(username, "agent_secret_update", {"secret_id": secret_id})

        return JSONResponse(
            {"success": True, "message": "密钥已更新", "secret": secret_info}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新密钥失败: {str(e)}")


# ==================== WebSocket连接 ====================


@router.websocket("/ws/agent")
async def websocket_agent_endpoint(
    websocket: WebSocket,
    secret_key: Optional[str] = Query(None),
    agent_token: Optional[str] = Query(None),
    token: Optional[str] = Query(None),  # 向后兼容
):
    """Agent WebSocket连接端点

    新方式：通过查询参数传递 secret_key 和 agent_token（可选）
    旧方式（向后兼容）：通过查询参数传递 token
    """
    await handle_agent_websocket(
        websocket,
        secret_key=websocket.headers.get("x-app2docker-secret") or secret_key,
        agent_token=websocket.headers.get("x-app2docker-agent") or agent_token,
        token=websocket.headers.get("x-app2docker-token") or token,
    )


# ==================== 部署任务管理 ====================


@router.post("/deploy-tasks")
async def create_deploy_task(request: Request, task_req: DeployTaskCreateRequest):
    """创建部署配置（配置触发后会在任务管理中生成任务）"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_team_member(db, task_req.team_id, user_id)
        finally:
            db.close()
        build_manager = BuildTaskManager()

        config_id = build_manager.create_deploy_task(
            config_content=task_req.config_content,
            registry=task_req.registry,
            tag=task_req.tag,
            webhook_token=task_req.webhook_token,
            webhook_secret=task_req.webhook_secret,
            webhook_branch_strategy=task_req.webhook_branch_strategy,
            webhook_allowed_branches=task_req.webhook_allowed_branches,
            trigger_source="manual",
            source="手动部署",
            team_id=task_req.team_id,
            created_by=user_id,
        )

        db = get_db_session()
        try:
            grant_creator_admin(db, "deploy_config", config_id, user_id)
        finally:
            db.close()

        task_id = config_id

        # 获取任务信息
        task = build_manager.get_task(task_id)

        # 记录操作日志
        OperationLogger.log(username, "deploy_task_create", {"task_id": task_id})

        return JSONResponse(
            {
                "success": True,
                "task": {
                    "task_id": task_id,
                    "status": task.get("status"),
                    "config": task.get("task_config", {}).get("config"),
                    "config_content": task.get("task_config", {}).get("config_content"),
                },
            }
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"创建部署任务失败: {str(e)}")


@router.get("/deploy-tasks")
async def list_deploy_tasks(
    request: Request,
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    task_type_filter: Optional[str] = Query(None, description="部署类型过滤: agent, ssh, portainer"),
    team_id: Optional[str] = Query(None, description="按团队过滤"),
):
    """列出所有部署配置（支持分页和类型过滤）"""
    try:
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session
        from backend.models import DeployConfig, Task
        from sqlalchemy import func

        db = get_db_session()
        try:
            # 查询部署配置（带过滤）
            query = db.query(DeployConfig).order_by(DeployConfig.created_at.desc())
            deploy_configs = [
                c
                for c in query.all()
                if (not team_id or c.team_id == team_id)
                and user_can_access_resource(db, user_id, "deploy_config", c)
            ]

            # 如果有过滤条件，先过滤配置
            if task_type_filter and task_type_filter != "all":
                filtered_configs = []
                filtered_configs = []
                for config in deploy_configs:
                    config_json = config.config_json or {}
                    deploy_channel = config_json.get("deploy", {}).get("channel", "agent")
                    targets = config_json.get("targets", [])
                    first_target_type = targets[0].get("host_type") if targets else None

                    if task_type_filter == "agent" and deploy_channel == "agent":
                        filtered_configs.append(config)
                    elif task_type_filter == "ssh" and deploy_channel == "ssh":
                        filtered_configs.append(config)
                    elif task_type_filter == "portainer" and (
                        deploy_channel == "portainer" or first_target_type == "portainer"
                    ):
                        filtered_configs.append(config)
                deploy_configs = filtered_configs

            total = len(deploy_configs)

            # 内存分页
            start = (page - 1) * page_size
            end = start + page_size
            paginated_configs = deploy_configs[start:end]

            # 使用 SQL 聚合查询执行任务统计（避免全量加载）
            config_ids = [c.config_id for c in paginated_configs]
            execution_stats = (
                db.query(
                    Task.deploy_config_id,
                    func.count(Task.task_id).label("execution_count"),
                    func.max(Task.created_at).label("last_executed_at"),
                )
                .filter(Task.task_type == "deploy", Task.deploy_config_id.in_(config_ids))
                .group_by(Task.deploy_config_id)
                .all()
            )
            stats_map = {stat.deploy_config_id: stat for stat in execution_stats}

            # 获取每个配置的最新执行任务（状态、触发来源）
            latest_tasks_subq = (
                db.query(
                    Task.deploy_config_id,
                    Task.task_id,
                    Task.status,
                    Task.trigger_source,
                    Task.created_at,
                )
                .filter(Task.task_type == "deploy", Task.deploy_config_id.in_(config_ids))
                .order_by(Task.deploy_config_id, Task.created_at.desc())
                .distinct(Task.deploy_config_id)
                .all()
            )
            latest_task_map = {t.deploy_config_id: t for t in latest_tasks_subq}

            # 转换为前端期望的格式
            formatted_tasks = []
            for config in paginated_configs:
                stats = stats_map.get(config.config_id)
                latest_task = latest_task_map.get(config.config_id)

                execution_count = stats.execution_count if stats else 0
                if config.execution_count and config.execution_count > execution_count:
                    execution_count = config.execution_count

                last_executed_at = None
                if latest_task and latest_task.created_at:
                    last_executed_at = latest_task.created_at.isoformat()
                elif config.last_executed_at:
                    last_executed_at = config.last_executed_at.isoformat()

                latest_execution_status = latest_task.status if latest_task else "pending"
                latest_trigger_source = latest_task.trigger_source if latest_task else "manual"

                formatted_tasks.append(
                    {
                        "task_id": config.config_id,
                        "created_at": (
                            config.created_at.isoformat()
                            if config.created_at
                            else None
                        ),
                        "status": {
                            "task_id": config.config_id,
                            "status": latest_execution_status,
                            "created_at": (
                                config.created_at.isoformat()
                                if config.created_at
                                else None
                            ),
                            "registry": config.registry,
                            "tag": config.tag,
                            "targets": [],
                            "trigger_source": latest_trigger_source,
                        },
                        "config": config.config_json or {},
                        "config_content": config.config_content or "",
                        "execution_count": execution_count,
                        "last_executed_at": last_executed_at,
                        "latest_execution_task_id": latest_task.task_id if latest_task else None,
                        "webhook_token": config.webhook_token,
                        "webhook_secret": config.webhook_secret,
                        "webhook_branch_strategy": config.webhook_branch_strategy,
                        "webhook_allowed_branches": config.webhook_allowed_branches or [],
                        "app_name": config.app_name,
                    }
                )

            return JSONResponse({
                "success": True,
                "tasks": formatted_tasks,
                "total": total,
                "page": page,
                "page_size": page_size,
            })
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取部署任务列表失败: {str(e)}")


@router.get("/deploy-tasks/{config_id}/history")
async def get_deploy_history(
    request: Request, config_id: str, team_id: Optional[str] = Query(None),
    page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
):
    from backend.database import get_db_session
    from backend.deployment_history import deployment_history
    from backend.models import DeployConfig

    user_id = _resolve_user_id(request)
    db = get_db_session()
    try:
        scoped = resolve_team_scope(db, user_id, team_id)
        member = require_team_member(db, scoped, user_id)
        config = db.query(DeployConfig).filter_by(config_id=config_id, team_id=scoped).first()
        if not config:
            raise HTTPException(status_code=404, detail="部署配置不存在")
        require_resource_permission(db, user_id, "deploy_config", config_id, "view")
        return deployment_history(db, config, user_id, member.role, page, page_size)
    finally:
        db.close()


@router.get("/deploy-tasks/{config_id}")
async def get_deploy_task(request: Request, config_id: str):
    """获取部署配置详情（从 DeployConfig 表查询）"""
    try:
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session
        from backend.models import DeployConfig, Task

        db = get_db_session()
        try:
            # 先尝试作为配置ID查询
            deploy_config = db.query(DeployConfig).filter(DeployConfig.config_id == config_id).first()
            
            if deploy_config:
                require_resource_permission(
                    db, user_id, "deploy_config", config_id, "view"
                )
                from backend.pipeline_flow import sources_for_config
                # 先读取所有需要的属性值（避免延迟加载导致的会话分离问题）
                config_json = deploy_config.config_json or {}
                config_content = deploy_config.config_content or ""
                registry = deploy_config.registry
                tag = deploy_config.tag
                webhook_token = deploy_config.webhook_token
                webhook_secret = deploy_config.webhook_secret
                webhook_branch_strategy = deploy_config.webhook_branch_strategy
                webhook_allowed_branches = deploy_config.webhook_allowed_branches or []
                app_name = deploy_config.app_name
                created_at = (
                    deploy_config.created_at.isoformat()
                    if deploy_config.created_at
                    else None
                )
                
                return JSONResponse(
                    {
                        "success": True,
                        "task": {
                            "task_id": deploy_config.config_id,
                            "flow_sources": sources_for_config(db, deploy_config, user_id),
                            "status": {
                                "task_id": deploy_config.config_id,
                                "status": "pending",  # 配置本身没有状态
                                "created_at": created_at,
                                "started_at": None,
                                "completed_at": None,
                                "registry": registry,
                                "tag": tag,
                                "targets": [],
                            },
                            "config": config_json,
                            "config_content": config_content,
                            "webhook_token": webhook_token,
                            "webhook_secret": webhook_secret,
                            "webhook_branch_strategy": webhook_branch_strategy,
                            "webhook_allowed_branches": webhook_allowed_branches,
                            "app_name": app_name,
                        },
                    }
                )
            
            # 如果不是配置，尝试作为执行任务查询
            task = db.query(Task).filter(Task.task_id == config_id, Task.task_type == "deploy").first()
            if task:
                task_team_id = get_effective_team_id_for_task(db, task)
                if not task_team_id or not task_visible_to_user(
                    db, user_id, task, task_team_id
                ):
                    raise HTTPException(status_code=403, detail="无权访问该任务")
                task_config = task.task_config or {}
                return JSONResponse(
                    {
                        "success": True,
                        "task": {
                            "task_id": task.task_id,
                            "status": {
                                "task_id": task.task_id,
                                "status": task.status,
                                "created_at": (
                                    task.created_at.isoformat()
                                    if task.created_at
                                    else None
                                ),
                                "started_at": (
                                    task.started_at.isoformat()
                                    if task.started_at
                                    else None
                                ),
                                "completed_at": (
                                    task.completed_at.isoformat()
                                    if task.completed_at
                                    else None
                                ),
                                "registry": task_config.get("registry"),
                                "tag": task_config.get("tag"),
                                "targets": [],
                            },
                            "config": task_config.get("config", {}),
                            "config_content": task_config.get("config_content", ""),
                            "deploy_config_id": task.deploy_config_id,  # 关联的配置ID
                        },
                    }
                )
            
            raise HTTPException(status_code=404, detail="部署任务不存在")
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"获取部署任务失败: {str(e)}")


@router.put("/deploy-tasks/{config_id}")
async def update_deploy_task(
    request: Request, config_id: str, task_req: DeployTaskCreateRequest
):
    """更新部署配置（DeployConfig）"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(
                db, user_id, "deploy_config", config_id, "edit"
            )
        finally:
            db.close()
        build_manager = BuildTaskManager()

        success = build_manager.update_deploy_task(
            config_id=config_id,
            config_content=task_req.config_content,
            registry=task_req.registry,
            tag=task_req.tag,
            webhook_token=task_req.webhook_token,
            webhook_secret=task_req.webhook_secret,
            webhook_branch_strategy=task_req.webhook_branch_strategy,
            webhook_allowed_branches=task_req.webhook_allowed_branches,
        )

        if not success:
            raise HTTPException(status_code=404, detail="部署配置不存在或无法更新")

        # 获取配置信息
        from backend.database import get_db_session
        from backend.models import DeployConfig

        db = get_db_session()
        try:
            deploy_config = db.query(DeployConfig).filter(DeployConfig.config_id == config_id).first()
            if not deploy_config:
                raise HTTPException(status_code=404, detail="部署配置不存在")

            # 先读取所有需要的属性值（避免延迟加载导致的会话分离问题）
            config_json = deploy_config.config_json or {}
            config_content = deploy_config.config_content or ""

            # 记录操作日志
            OperationLogger.log(username, "deploy_task_update", {"config_id": config_id})

            return JSONResponse(
                {
                    "success": True,
                    "task": {
                        "task_id": config_id,
                        "status": {"status": "pending"},
                        "config": config_json,
                        "config_content": config_content,
                    },
                }
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"更新部署任务失败: {str(e)}")


@router.post("/deploy-tasks/{config_id}/execute")
async def execute_deploy_task(
    request: Request,
    config_id: str,
    execute_req: Optional[DeployTaskExecuteRequest] = None,
):
    """触发部署配置（基于 DeployConfig 创建执行任务）"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session

        db = get_db_session()
        try:
            require_resource_permission(
                db, user_id, "deploy_config", config_id, "run"
            )
        finally:
            db.close()
        build_manager = BuildTaskManager()

        target_names = None
        if execute_req and execute_req.target_names:
            target_names = execute_req.target_names

        trigger_source = (
            "cli"
            if execute_req and execute_req.trigger_source == "cli"
            else "manual"
        )
        result_task_id = build_manager.execute_deploy_task(
            config_id,
            target_names=target_names,
            trigger_source=trigger_source,
            created_by=user_id,
        )

        # 记录操作日志
        OperationLogger.log(
            username,
            "deploy_task_execute",
            {
                "config_id": config_id,
                "task_id": result_task_id,
                "target_names": target_names,
                "trigger_source": trigger_source,
            },
        )

        return JSONResponse(
            {
                "success": True,
                "task_id": result_task_id,
                "message": "部署任务已启动，正在后台执行",
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"执行部署任务失败: {str(e)}")


@router.post("/deploy-tasks/{task_id}/retry")
async def retry_deploy_task(
    task_id: str,
    request: Request,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """重试部署任务（失败或停止的任务可以重试）"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope(db, user_id, team_id)
            require_task_in_team(db, user_id, task_id, scoped_team_id)
        finally:
            db.close()
        build_manager = BuildTaskManager()

        # 检查任务是否存在
        task = build_manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="部署任务不存在")

        if task.get("task_type") != "deploy":
            raise HTTPException(status_code=400, detail="任务类型不是部署任务")

        # 检查任务状态
        if task.get("status") in ["pending", "running"]:
            raise HTTPException(status_code=400, detail="任务正在运行中，无法重试")

        # 重试部署任务（在原任务上重试，不创建新任务）
        if build_manager.retry_deploy_task(task_id, created_by=user_id):
            OperationLogger.log(username, "retry_deploy_task", {"task_id": task_id})
            return JSONResponse(
                {
                    "success": True,
                    "message": "任务已重新启动",
                    "task_id": task_id,
                }
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="任务不存在或无法重试（只有失败或停止的任务才能重试）",
            )
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"重试部署任务失败: {str(e)}")


@router.post("/deploy-tasks/import")
async def import_deploy_task(
    request: Request,
    file: UploadFile = File(...),
    team_id: Optional[str] = Form(None),
):
    """导入部署任务（从YAML文件）"""
    try:
        from backend.database import get_db_session

        username = require_auth(request)
        db = get_db_session()
        try:
            user_id = get_user_id_by_username(db, username)
            scoped_team_id = resolve_team_scope_from_request(db, username, team_id)
        finally:
            db.close()

        # 读取文件内容
        content = await file.read()
        config_content = content.decode("utf-8")

        build_manager = BuildTaskManager()
        config_id = build_manager.create_deploy_task(
            config_content=config_content,
            team_id=scoped_team_id,
            created_by=user_id,
        )

        # 获取配置信息
        from backend.database import get_db_session
        from backend.models import DeployConfig

        db = get_db_session()
        try:
            deploy_config = db.query(DeployConfig).filter(DeployConfig.config_id == config_id).first()
            if not deploy_config:
                raise HTTPException(status_code=404, detail="部署配置不存在")

            # 先读取所有需要的属性值（避免延迟加载导致的会话分离问题）
            config_json = deploy_config.config_json or {}
            config_content = deploy_config.config_content or ""
            registry = deploy_config.registry
            tag = deploy_config.tag
            created_at = (
                deploy_config.created_at.isoformat()
                if deploy_config.created_at
                else None
            )

            # 记录操作日志
            OperationLogger.log(
                username,
                "deploy_task_import",
                {"config_id": config_id, "filename": file.filename},
            )

            return JSONResponse(
                {
                    "success": True,
                    "task": {
                        "task_id": config_id,
                        "status": {
                            "task_id": config_id,
                            "status": "pending",
                            "created_at": created_at,
                            "registry": registry,
                            "tag": tag,
                            "targets": [],
                        },
                        "config": config_json,
                        "config_content": config_content,
                    },
                }
            )
        finally:
            db.close()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"导入部署任务失败: {str(e)}")


@router.get("/deploy-tasks/{config_id}/export")
async def export_deploy_task(
    request: Request,
    config_id: str,
    team_id: Optional[str] = Query(None, description="当前团队 ID"),
):
    """导出部署配置（YAML格式）"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session
        from backend.models import DeployConfig

        db = get_db_session()
        try:
            require_resource_permission(
                db, user_id, "deploy_config", config_id, "view"
            )
            deploy_config = db.query(DeployConfig).filter(DeployConfig.config_id == config_id).first()
            if not deploy_config:
                raise HTTPException(status_code=404, detail="部署配置不存在")

            # 先读取配置内容（避免延迟加载导致的会话分离问题）
            config_content = deploy_config.config_content or ""

            return PlainTextResponse(
                content=config_content,
                media_type="application/x-yaml",
                headers={
                    "Content-Disposition": f'attachment; filename="deploy-config-{config_id}.yaml"'
                },
            )
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"导出部署任务失败: {str(e)}")


@router.delete("/deploy-tasks/{config_id}")
async def delete_deploy_task(request: Request, config_id: str):
    """删除部署配置（DeployConfig）"""
    try:
        username = require_auth(request)
        user_id = _resolve_user_id(request)
        from backend.database import get_db_session
        from backend.models import DeployConfig, Task

        db = get_db_session()
        try:
            require_resource_permission(
                db, user_id, "deploy_config", config_id, "admin"
            )
            # 检查配置是否存在
            deploy_config = db.query(DeployConfig).filter(DeployConfig.config_id == config_id).first()
            if not deploy_config:
                raise HTTPException(status_code=404, detail="部署配置不存在")

            # 检查是否有正在运行的执行任务
            running_tasks = (
                db.query(Task)
                .filter(
                    Task.deploy_config_id == config_id,
                    Task.task_type == "deploy",
                    Task.status.in_(["pending", "running"]),
                )
                .all()
            )

            if running_tasks:
                raise HTTPException(
                    status_code=400,
                    detail=f"无法删除配置：有 {len(running_tasks)} 个正在运行或等待中的执行任务。请先停止或等待任务完成。",
                )

            # 删除配置（可选：级联删除关联的执行任务）
            # 这里只删除配置，保留执行历史
            db.delete(deploy_config)
            db.commit()

            # 记录操作日志
            OperationLogger.log(username, "deploy_task_delete", {"config_id": config_id})

            return JSONResponse({"success": True, "message": "部署配置已删除"})
        except HTTPException:
            db.rollback()
            raise
        except Exception as e:
            db.rollback()
            raise
        finally:
            db.close()
    except HTTPException:
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"删除部署任务失败: {str(e)}")
