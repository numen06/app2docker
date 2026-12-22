# backend/pipeline_manager.py
"""流水线管理器 - 用于管理预配置的 Git 构建流水线（基于数据库）"""
import json
import uuid
import hmac
import hashlib
import threading
from datetime import datetime
from typing import Optional, Dict, List, Tuple, Any
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from backend.database import get_db_session, init_db
from backend.models import (
    Pipeline,
    PipelinePermission,
    PipelineTaskHistory,
    WebhookDelivery,
)

# 确保数据库已初始化
try:
    init_db()
except:
    pass


class PipelineManager:
    """流水线管理器（基于数据库）"""

    def __init__(self):
        self.lock = threading.RLock()
        # 存储每个流水线最后一次触发的配置信息（用于防抖检查）
        # 格式: {pipeline_id: {"config_hash": str, "timestamp": datetime}}
        self._last_trigger_configs = {}

    def _safe_get_json_field(self, pipeline, field_name, default_value):
        """安全地获取 JSON 字段，如果解码失败返回默认值"""
        try:
            value = getattr(pipeline, field_name, None)
            if value is None:
                return default_value
            # 如果已经是字典或列表，直接返回
            if isinstance(value, (dict, list)):
                return value
            # 如果是字符串，尝试解析（虽然 SQLAlchemy 应该已经解析了）
            if isinstance(value, str):
                import json

                return json.loads(value) if value else default_value
            return value
        except Exception as e:
            print(f"⚠️ 获取字段 {field_name} 失败: {e}")
            return default_value

    def _to_dict(self, pipeline: Pipeline) -> Dict:
        """将数据库模型转换为字典"""
        if not pipeline:
            return None

        try:
            return {
                "pipeline_id": pipeline.pipeline_id,
                "name": pipeline.name,
                "description": pipeline.description,
                "enabled": pipeline.enabled,
                "git_url": pipeline.git_url,
                "branch": pipeline.branch,
                "profile": getattr(pipeline, "profile", None),
                "config_source": pipeline.config_source,
                "workflow_path": pipeline.workflow_path,
                "sub_path": pipeline.sub_path,
                "project_type": pipeline.project_type,
                "template": pipeline.template,
                "image_name": pipeline.image_name,
                "tag": pipeline.tag,
                "push": pipeline.push,
                "push_registry": pipeline.push_registry,
                "template_params": self._safe_get_json_field(
                    pipeline, "template_params", {}
                ),
                "use_project_dockerfile": pipeline.use_project_dockerfile,
                "dockerfile_name": pipeline.dockerfile_name,
                "webhook_token": pipeline.webhook_token,
                "webhook_secret": pipeline.webhook_secret,
                "webhook_branch_filter": pipeline.webhook_branch_filter,
                "webhook_use_push_branch": pipeline.webhook_use_push_branch,
                "webhook_allowed_branches": self._safe_get_json_field(
                    pipeline, "webhook_allowed_branches", []
                ),
                "tag_build_enabled": bool(getattr(pipeline, "tag_build_enabled", False)),
                "branch_tag_mapping": self._safe_get_json_field(
                    pipeline, "branch_tag_mapping", {}
                ),
                "source_id": pipeline.source_id,
                "selected_services": self._safe_get_json_field(
                    pipeline, "selected_services", []
                ),
                "service_push_config": self._safe_get_json_field(
                    pipeline, "service_push_config", {}
                ),
                "service_template_params": self._safe_get_json_field(
                    pipeline, "service_template_params", {}
                ),
                "push_mode": pipeline.push_mode,
                "resource_package_configs": self._safe_get_json_field(
                    pipeline, "resource_package_configs", []
                ),
                "cron_expression": pipeline.cron_expression,
                "next_run_time": (
                    pipeline.next_run_time.isoformat()
                    if pipeline.next_run_time
                    else None
                ),
                "flow": pipeline.flow or {},
                "post_build_webhooks": self._safe_get_json_field(
                    pipeline, "post_build_webhooks", []
                ),
                "current_task_id": pipeline.current_task_id,
                "task_queue": self._safe_get_json_field(pipeline, "task_queue", []),
                "created_at": (
                    pipeline.created_at.isoformat() if pipeline.created_at else None
                ),
                "updated_at": (
                    pipeline.updated_at.isoformat() if pipeline.updated_at else None
                ),
                "last_triggered_at": (
                    pipeline.last_triggered_at.isoformat()
                    if pipeline.last_triggered_at
                    else None
                ),
                "trigger_count": pipeline.trigger_count,
                "team_id": pipeline.team_id,
                "group_id": pipeline.group_id,
                "created_by": pipeline.created_by,
            }
        except Exception as e:
            print(
                f"⚠️ 转换流水线 {pipeline.pipeline_id if pipeline else 'None'} 为字典失败: {e}"
            )
            import traceback

            traceback.print_exc()
            # 返回基本信息，避免完全失败
            return {
                "pipeline_id": getattr(pipeline, "pipeline_id", None),
                "name": getattr(pipeline, "name", "Unknown"),
                "enabled": getattr(pipeline, "enabled", False),
                "error": f"转换失败: {str(e)}",
            }

    def create_pipeline(
        self,
        name: str,
        git_url: str,
        branch: str = None,
        profile: str = None,
        project_type: str = "jar",
        template: str = None,
        image_name: str = None,
        tag: str = "latest",
        push: bool = False,
        push_registry: str = None,
        template_params: dict = None,
        sub_path: str = None,
        use_project_dockerfile: bool = True,
        dockerfile_name: str = "Dockerfile",
        webhook_secret: str = None,
        webhook_token: str = None,
        enabled: bool = True,
        description: str = "",
        cron_expression: str = None,
        webhook_branch_filter: bool = False,
        webhook_use_push_branch: bool = True,
        webhook_allowed_branches: list = None,
        tag_build_enabled: bool = False,
        branch_tag_mapping: dict = None,
        source_id: str = None,
        selected_services: list = None,
        service_push_config: dict = None,
        service_template_params: dict = None,
        push_mode: str = "multi",
        resource_package_configs: list = None,
        post_build_webhooks: list = None,
        team_id: str = None,
        group_id: str = None,
        created_by: str = None,
        config_source: str = "native",
        workflow_path: str = None,
        cache: dict = None,
    ) -> str:
        """创建流水线配置"""
        from backend.ci_runner import validate
        validate(project_type, config_source, workflow_path)
        from backend.dependency_cache import validate as validate_cache
        flow = {"cache": validate_cache(cache)} if cache is not None else {}
        pipeline_id = str(uuid.uuid4())

        # 生成 Webhook Token
        if not webhook_token:
            webhook_token = str(uuid.uuid4())

        # 检查 token 是否已被使用
        db = get_db_session()
        try:
            existing = (
                db.query(Pipeline)
                .filter(Pipeline.webhook_token == webhook_token)
                .first()
            )
            if existing:
                raise ValueError(f"Webhook Token '{webhook_token}' 已被其他流水线使用")

            if self.pipeline_name_exists(name, team_id):
                raise ValueError("流水线名称已存在，请使用其他名称")

            # 如果没有提供 webhook_secret，生成一个
            if not webhook_secret:
                webhook_secret = str(uuid.uuid4())

            pm = push_mode or "multi"
            spc = service_push_config or {}
            if pm == "multi" and isinstance(spc, dict):
                any_svc = any(
                    isinstance(v, dict) and v.get("push") for v in spc.values()
                )
                push_resolved = bool(push) or bool(any_svc)
            elif pm == "single" and selected_services and isinstance(spc, dict):
                first = selected_services[0]
                fc = spc.get(first)
                push_resolved = bool(isinstance(fc, dict) and fc.get("push"))
            else:
                push_resolved = bool(push)

            pipeline = Pipeline(
                pipeline_id=pipeline_id,
                name=name,
                description=description,
                enabled=enabled,
                git_url=git_url,
                branch=branch,
                profile=(profile or "").strip() or None,
                config_source=config_source, workflow_path=workflow_path or None, flow=flow,
                sub_path=sub_path,
                project_type=project_type,
                template=template,
                image_name=image_name,
                tag=tag,
                push=push_resolved,
                push_registry=push_registry,
                template_params=template_params or {},
                use_project_dockerfile=use_project_dockerfile,
                dockerfile_name=dockerfile_name,
                webhook_token=webhook_token,
                webhook_secret=webhook_secret,
                webhook_branch_filter=webhook_branch_filter,
                webhook_use_push_branch=webhook_use_push_branch,
                webhook_allowed_branches=webhook_allowed_branches or [],
                tag_build_enabled=bool(tag_build_enabled),
                branch_tag_mapping=branch_tag_mapping or {},
                source_id=source_id,
                selected_services=selected_services or [],
                service_push_config=service_push_config or {},
                service_template_params=service_template_params or {},
                push_mode=push_mode or "multi",
                resource_package_configs=resource_package_configs or [],
                cron_expression=cron_expression,
                post_build_webhooks=post_build_webhooks or [],
                task_queue=[],
                team_id=team_id,
                group_id=group_id,
                created_by=created_by,
            )

            db.add(pipeline)
            db.commit()
            return pipeline_id
        except Exception as e:
            db.rollback()
            raise
        finally:
            db.close()

    def get_pipeline(self, pipeline_id: str) -> Optional[Dict]:
        """获取流水线配置"""
        # 使用原始 SQL 查询来避免 JSON 解码问题（与 list_pipelines 保持一致）
        import sqlite3
        from backend.database import DB_FILE

        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        try:
            # 先尝试参数化查询
            cursor.execute(
                "SELECT * FROM pipelines WHERE pipeline_id = ?", (pipeline_id,)
            )
            row = cursor.fetchone()

            # 如果没找到，尝试获取所有流水线并在内存中匹配（处理可能的编码问题）
            if not row:
                cursor.execute("SELECT * FROM pipelines")
                all_rows = cursor.fetchall()
                for r in all_rows:
                    if r["pipeline_id"] == pipeline_id:
                        row = r
                        break

            if not row:
                return None

            # 手动构建字典，安全处理 JSON 字段（与 list_pipelines 逻辑一致）
            pipeline_dict = {
                "pipeline_id": row["pipeline_id"],
                "team_id": row["team_id"],
                "created_by": row["created_by"],
                "name": row["name"],
                "description": row["description"] or "",
                "enabled": bool(row["enabled"]),
                "git_url": row["git_url"],
                "branch": row["branch"],
                "profile": row["profile"] if "profile" in row.keys() else None,
                "config_source": row["config_source"] if "config_source" in row.keys() else "native",
                "workflow_path": row["workflow_path"] if "workflow_path" in row.keys() else None,
                "sub_path": row["sub_path"],
                "project_type": row["project_type"],
                "template": row["template"],
                "image_name": row["image_name"],
                "tag": row["tag"],
                "push": bool(row["push"]),
                "push_registry": row["push_registry"],
                "template_params": self._safe_parse_json(row["template_params"], {}),
                "use_project_dockerfile": bool(row["use_project_dockerfile"]),
                "dockerfile_name": row["dockerfile_name"],
                "webhook_token": row["webhook_token"],
                "webhook_secret": row["webhook_secret"],
                "webhook_branch_filter": bool(row["webhook_branch_filter"]),
                "webhook_use_push_branch": bool(row["webhook_use_push_branch"]),
                "webhook_allowed_branches": self._safe_parse_json(
                    (
                        row["webhook_allowed_branches"]
                        if "webhook_allowed_branches" in row.keys()
                        else None
                    ),
                    [],
                ),
                "tag_build_enabled": (
                    bool(row["tag_build_enabled"])
                    if "tag_build_enabled" in row.keys()
                    else False
                ),
                "branch_tag_mapping": self._safe_parse_json(
                    row["branch_tag_mapping"], {}
                ),
                "source_id": row["source_id"],
                "selected_services": self._safe_parse_json(
                    row["selected_services"], []
                ),
                "service_push_config": self._safe_parse_json(
                    row["service_push_config"], {}
                ),
                "service_template_params": self._safe_parse_json(
                    row["service_template_params"], {}
                ),
                "push_mode": row["push_mode"],
                "resource_package_configs": self._safe_parse_json(
                    row["resource_package_configs"], []
                ),
                "cron_expression": row["cron_expression"],
                "next_run_time": row["next_run_time"],
                "flow": self._safe_parse_json(row["flow"], {}) if "flow" in row.keys() and row["flow"] else {},
                "post_build_webhooks": self._safe_parse_json(
                    (
                        row["post_build_webhooks"]
                        if "post_build_webhooks" in row.keys()
                        else None
                    ),
                    [],
                ),
                "current_task_id": row["current_task_id"],
                "task_queue": self._safe_parse_json(row["task_queue"], []),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "last_triggered_at": row["last_triggered_at"],
                "trigger_count": row["trigger_count"] or 0,
            }

            # 格式化日期时间
            from datetime import datetime

            for date_field in [
                "created_at",
                "updated_at",
                "last_triggered_at",
                "next_run_time",
            ]:
                if pipeline_dict[date_field]:
                    if isinstance(pipeline_dict[date_field], datetime):
                        pipeline_dict[date_field] = pipeline_dict[
                            date_field
                        ].isoformat()

            return pipeline_dict
        finally:
            conn.close()

    def get_pipeline_by_token(self, webhook_token: str) -> Optional[Dict]:
        """通过 Webhook Token 获取流水线配置"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline)
                .filter(Pipeline.webhook_token == webhook_token)
                .first()
            )
            return self._to_dict(pipeline)
        finally:
            db.close()

    def pipeline_name_exists(
        self,
        name: str,
        team_id: str = None,
        exclude_pipeline_id: str = None,
    ) -> bool:
        """同团队下是否存在同名流水线（名称 trim 后比较）"""
        trimmed = (name or "").strip()
        if not trimmed:
            return False
        db = get_db_session()
        try:
            q = db.query(Pipeline)
            if team_id:
                q = q.filter(Pipeline.team_id == team_id)
            else:
                q = q.filter(Pipeline.team_id.is_(None))
            if exclude_pipeline_id:
                q = q.filter(Pipeline.pipeline_id != exclude_pipeline_id)
            for row in q.all():
                if row.name and row.name.strip() == trimmed:
                    return True
            return False
        finally:
            db.close()

    def _row_to_pipeline_dict(self, row) -> Dict:
        """将 sqlite3.Row 转为流水线字典"""
        pipeline_dict = {
            "pipeline_id": row["pipeline_id"],
            "name": row["name"],
            "description": row["description"] or "",
            "enabled": bool(row["enabled"]),
            "git_url": row["git_url"],
            "branch": row["branch"],
            "profile": row["profile"] if "profile" in row.keys() else None,
            "config_source": row["config_source"] if "config_source" in row.keys() else "native",
            "workflow_path": row["workflow_path"] if "workflow_path" in row.keys() else None,
            "sub_path": row["sub_path"],
            "project_type": row["project_type"],
            "template": row["template"],
            "image_name": row["image_name"],
            "tag": row["tag"],
            "push": bool(row["push"]),
            "push_registry": row["push_registry"],
            "template_params": self._safe_parse_json(row["template_params"], {}),
            "use_project_dockerfile": bool(row["use_project_dockerfile"]),
            "dockerfile_name": row["dockerfile_name"],
            "webhook_token": row["webhook_token"],
            "webhook_secret": row["webhook_secret"],
            "webhook_branch_filter": bool(row["webhook_branch_filter"]),
            "webhook_use_push_branch": bool(row["webhook_use_push_branch"]),
            "webhook_allowed_branches": self._safe_parse_json(
                (
                    row["webhook_allowed_branches"]
                    if "webhook_allowed_branches" in row.keys()
                    else None
                ),
                [],
            ),
            "tag_build_enabled": (
                bool(row["tag_build_enabled"])
                if "tag_build_enabled" in row.keys()
                else False
            ),
            "branch_tag_mapping": self._safe_parse_json(row["branch_tag_mapping"], {}),
            "source_id": row["source_id"],
            "selected_services": self._safe_parse_json(row["selected_services"], []),
            "service_push_config": self._safe_parse_json(
                row["service_push_config"], {}
            ),
            "service_template_params": self._safe_parse_json(
                row["service_template_params"], {}
            ),
            "push_mode": row["push_mode"],
            "resource_package_configs": self._safe_parse_json(
                row["resource_package_configs"], []
            ),
            "cron_expression": row["cron_expression"],
            "next_run_time": row["next_run_time"],
            "flow": self._safe_parse_json(row["flow"], {}) if "flow" in row.keys() and row["flow"] else {},
            "post_build_webhooks": self._safe_parse_json(
                (
                    row["post_build_webhooks"]
                    if "post_build_webhooks" in row.keys()
                    else None
                ),
                [],
            ),
            "current_task_id": row["current_task_id"],
            "task_queue": self._safe_parse_json(row["task_queue"], []),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_triggered_at": row["last_triggered_at"],
            "trigger_count": row["trigger_count"] or 0,
            "team_id": row["team_id"] if "team_id" in row.keys() else None,
            "group_id": row["group_id"] if "group_id" in row.keys() else None,
            "created_by": row["created_by"] if "created_by" in row.keys() else None,
        }
        for date_field in [
            "created_at",
            "updated_at",
            "last_triggered_at",
            "next_run_time",
        ]:
            if pipeline_dict[date_field] and isinstance(
                pipeline_dict[date_field], datetime
            ):
                pipeline_dict[date_field] = pipeline_dict[date_field].isoformat()
        return pipeline_dict

    def list_pipelines(
        self,
        enabled: bool = None,
        query: str = None,
        project_type: str = None,
        team_id: str = None,
        offset: int = None,
        limit: int = None,
    ) -> Tuple[List[Dict], int]:
        """列出流水线配置，支持筛选与分页。返回 (items, total)。"""
        db = get_db_session()
        try:
            import sqlite3
            from backend.database import DB_FILE

            conn = sqlite3.connect(DB_FILE)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            try:
                conditions = []
                params = []

                if enabled is not None:
                    conditions.append("enabled = ?")
                    params.append(enabled)
                if project_type:
                    conditions.append("project_type = ?")
                    params.append(project_type)
                if team_id:
                    conditions.append("team_id = ?")
                    params.append(team_id)
                if query:
                    q = f"%{query.strip()}%"
                    conditions.append("(name LIKE ? OR description LIKE ?)")
                    params.extend([q, q])

                where_sql = ""
                if conditions:
                    where_sql = " WHERE " + " AND ".join(conditions)

                count_sql = f"SELECT COUNT(*) FROM pipelines{where_sql}"
                cursor.execute(count_sql, params)
                total = cursor.fetchone()[0]

                select_sql = (
                    f"SELECT * FROM pipelines{where_sql} ORDER BY (config_source='flow_import'), created_at DESC, pipeline_id"
                )
                if offset is not None and limit is not None:
                    select_sql += " LIMIT ? OFFSET ?"
                    cursor.execute(select_sql, params + [limit, offset])
                else:
                    cursor.execute(select_sql, params)

                rows = cursor.fetchall()
                result = []
                for row in rows:
                    try:
                        result.append(self._row_to_pipeline_dict(row))
                    except Exception as e:
                        pipeline_id = (
                            row["pipeline_id"]
                            if "pipeline_id" in row.keys()
                            else "Unknown"
                        )
                        print(f"⚠️ 跳过流水线 {pipeline_id}: {e}")
                        import traceback

                        traceback.print_exc()

                return result, total
            finally:
                conn.close()
        finally:
            db.close()

    def _safe_parse_json(self, value, default):
        """安全地解析 JSON 值"""
        if value is None or value == "":
            return default
        if isinstance(value, (dict, list)):
            return value
        try:
            import json

            return json.loads(value) if value else default
        except (json.JSONDecodeError, TypeError):
            return default

    def update_pipeline(
        self,
        pipeline_id: str,
        name: str = None,
        git_url: str = None,
        branch: str = None,
        profile: str = None,
        project_type: str = None,
        template: str = None,
        image_name: str = None,
        tag: str = None,
        push: bool = None,
        push_registry: str = None,
        template_params: dict = None,
        sub_path: str = None,
        use_project_dockerfile: bool = None,
        dockerfile_name: str = None,
        webhook_secret: str = None,
        webhook_token: str = None,
        enabled: bool = None,
        description: str = None,
        cron_expression: str = None,
        webhook_branch_filter: bool = None,
        webhook_use_push_branch: bool = None,
        webhook_allowed_branches: list = None,
        tag_build_enabled: bool = None,
        branch_tag_mapping: dict = None,
        source_id: str = None,
        selected_services: list = None,
        service_push_config: dict = None,
        service_template_params: dict = None,
        push_mode: str = None,
        resource_package_configs: list = None,
        post_build_webhooks: list = None,
        config_source: str = None,
        workflow_path: str = None,
        flow: dict = None,
        flow_only: bool = False,
    ) -> bool:
        """更新流水线配置"""
        db = get_db_session()
        try:
            # 先刷新 session，确保获取最新的数据
            db.expire_all()

            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not pipeline:
                return False

            # 刷新对象，确保与数据库同步
            db.refresh(pipeline)
            if pipeline.config_source == "flow_import":
                raise ValueError("云效导入版本仅供核验，不能直接启用或修改")

            if flow_only:
                pipeline.flow = flow
                pipeline.updated_at = datetime.now()
                db.commit()
                return True

            from backend.ci_runner import validate
            if config_source is not None:
                pipeline.config_source = config_source
            if workflow_path is not None or config_source == "native":
                pipeline.workflow_path = workflow_path or None
            validate(project_type if project_type is not None else pipeline.project_type,
                     pipeline.config_source, pipeline.workflow_path)
            # 更新字段
            if name is not None:
                if self.pipeline_name_exists(
                    name, pipeline.team_id, exclude_pipeline_id=pipeline_id
                ):
                    raise ValueError("流水线名称已存在，请使用其他名称")
                pipeline.name = name
            if git_url is not None:
                pipeline.git_url = git_url
            if branch is not None:
                pipeline.branch = branch
            if profile is not None:
                pipeline.profile = profile.strip() or None
            if project_type is not None:
                pipeline.project_type = project_type
            if template is not None:
                pipeline.template = template
            if image_name is not None:
                pipeline.image_name = image_name
            if tag is not None:
                pipeline.tag = tag
            if push is not None:
                pipeline.push = push
            if push_registry is not None:
                pipeline.push_registry = push_registry
            if template_params is not None:
                pipeline.template_params = template_params
            if sub_path is not None:
                pipeline.sub_path = sub_path
            if use_project_dockerfile is not None:
                pipeline.use_project_dockerfile = use_project_dockerfile
            if dockerfile_name is not None:
                pipeline.dockerfile_name = dockerfile_name
            if webhook_secret is not None:
                pipeline.webhook_secret = webhook_secret
            if webhook_token is not None:
                # 检查 token 是否已被其他流水线使用
                existing = (
                    db.query(Pipeline)
                    .filter(
                        Pipeline.webhook_token == webhook_token,
                        Pipeline.pipeline_id != pipeline_id,
                    )
                    .first()
                )
                if existing:
                    raise ValueError(
                        f"Webhook Token '{webhook_token}' 已被其他流水线使用"
                    )
                pipeline.webhook_token = webhook_token
            if enabled is not None:
                pipeline.enabled = enabled
            if description is not None:
                pipeline.description = description
            if cron_expression is not None:
                pipeline.cron_expression = cron_expression
            if webhook_branch_filter is not None:
                pipeline.webhook_branch_filter = webhook_branch_filter
            if webhook_use_push_branch is not None:
                pipeline.webhook_use_push_branch = webhook_use_push_branch
            if webhook_allowed_branches is not None:
                pipeline.webhook_allowed_branches = webhook_allowed_branches
            if tag_build_enabled is not None:
                pipeline.tag_build_enabled = bool(tag_build_enabled)
            if branch_tag_mapping is not None:
                pipeline.branch_tag_mapping = branch_tag_mapping
            if source_id is not None:
                pipeline.source_id = source_id
            if selected_services is not None:
                pipeline.selected_services = selected_services
            if service_push_config is not None:
                pipeline.service_push_config = service_push_config
            if service_template_params is not None:
                pipeline.service_template_params = service_template_params
            if push_mode is not None:
                pipeline.push_mode = push_mode
            if resource_package_configs is not None:
                pipeline.resource_package_configs = resource_package_configs
            if flow is not None:
                pipeline.flow = flow
            if post_build_webhooks is not None:
                pipeline.post_build_webhooks = post_build_webhooks

            # 顶层 push 与分服务配置对齐
            pm = pipeline.push_mode or "multi"
            spc = pipeline.service_push_config or {}
            if pm == "multi" and isinstance(spc, dict):
                any_svc = any(
                    isinstance(v, dict) and v.get("push") for v in spc.values()
                )
                pipeline.push = bool(pipeline.push) or bool(any_svc)
            elif pm == "single" and pipeline.selected_services and isinstance(
                spc, dict
            ):
                first = pipeline.selected_services[0]
                fc = spc.get(first)
                if isinstance(fc, dict):
                    pipeline.push = bool(fc.get("push"))

            pipeline.updated_at = datetime.now()

            # 提交更改
            try:
                db.flush()  # 先 flush，检查是否有错误
                db.commit()
            except Exception as commit_error:
                # 如果 commit 失败，记录错误并回滚
                db.rollback()
                error_msg = str(commit_error)
                print(f"⚠️ 数据库提交失败: {error_msg}")
                print(f"⚠️ 流水线ID: {pipeline_id}")
                # 如果是更新行数不匹配的错误，可能是对象已被删除或并发修改
                if (
                    "expected to update" in error_msg.lower()
                    and "0 were matched" in error_msg.lower()
                ):
                    print(f"⚠️ 流水线可能在更新过程中被删除或并发修改: {pipeline_id}")
                    # 重新查询确认流水线是否还存在
                    db.expire_all()  # 清除缓存
                    check_pipeline = (
                        db.query(Pipeline)
                        .filter(Pipeline.pipeline_id == pipeline_id)
                        .first()
                    )
                    if not check_pipeline:
                        print(f"⚠️ 确认：流水线已被删除: {pipeline_id}")
                        return False
                    else:
                        print(
                            f"⚠️ 确认：流水线仍然存在，可能是并发修改导致: {pipeline_id}"
                        )
                        # 尝试重新更新：重新获取对象并更新
                        try:
                            db.refresh(check_pipeline)
                            # 使用字典收集需要更新的字段，然后批量应用
                            updates = {}
                            if config_source is not None:
                                updates["config_source"] = config_source
                            if workflow_path is not None or config_source == "native":
                                updates["workflow_path"] = workflow_path or None
                            if name is not None:
                                updates["name"] = name
                            if git_url is not None:
                                updates["git_url"] = git_url
                            if branch is not None:
                                updates["branch"] = branch
                            if project_type is not None:
                                updates["project_type"] = project_type
                            if template is not None:
                                updates["template"] = template
                            if image_name is not None:
                                updates["image_name"] = image_name
                            if tag is not None:
                                updates["tag"] = tag
                            if flow is not None:
                                updates["flow"] = flow
                            if push is not None:
                                updates["push"] = push
                            if push_registry is not None:
                                updates["push_registry"] = push_registry
                            if template_params is not None:
                                updates["template_params"] = template_params
                            if sub_path is not None:
                                updates["sub_path"] = sub_path
                            if use_project_dockerfile is not None:
                                updates["use_project_dockerfile"] = (
                                    use_project_dockerfile
                                )
                            if dockerfile_name is not None:
                                updates["dockerfile_name"] = dockerfile_name
                            if webhook_secret is not None:
                                updates["webhook_secret"] = webhook_secret
                            if webhook_token is not None:
                                # 检查 token 是否已被其他流水线使用
                                existing = (
                                    db.query(Pipeline)
                                    .filter(
                                        Pipeline.webhook_token == webhook_token,
                                        Pipeline.pipeline_id != pipeline_id,
                                    )
                                    .first()
                                )
                                if existing:
                                    raise ValueError(
                                        f"Webhook Token '{webhook_token}' 已被其他流水线使用"
                                    )
                                updates["webhook_token"] = webhook_token
                            if enabled is not None:
                                updates["enabled"] = enabled
                            if description is not None:
                                updates["description"] = description
                            if cron_expression is not None:
                                updates["cron_expression"] = cron_expression
                            if webhook_branch_filter is not None:
                                updates["webhook_branch_filter"] = webhook_branch_filter
                            if webhook_use_push_branch is not None:
                                updates["webhook_use_push_branch"] = (
                                    webhook_use_push_branch
                                )
                            if webhook_allowed_branches is not None:
                                updates["webhook_allowed_branches"] = (
                                    webhook_allowed_branches
                                )
                            if tag_build_enabled is not None:
                                updates["tag_build_enabled"] = bool(tag_build_enabled)
                            if branch_tag_mapping is not None:
                                updates["branch_tag_mapping"] = branch_tag_mapping
                            if source_id is not None:
                                updates["source_id"] = source_id
                            if selected_services is not None:
                                updates["selected_services"] = selected_services
                            if service_push_config is not None:
                                updates["service_push_config"] = service_push_config
                            if service_template_params is not None:
                                updates["service_template_params"] = (
                                    service_template_params
                                )
                            if push_mode is not None:
                                updates["push_mode"] = push_mode
                            if resource_package_configs is not None:
                                updates["resource_package_configs"] = (
                                    resource_package_configs
                                )

                            # 批量应用更新
                            for key, value in updates.items():
                                setattr(check_pipeline, key, value)

                            check_pipeline.updated_at = datetime.now()
                            db.commit()
                            print(f"✅ 重试更新成功: {pipeline_id}")
                            return True
                        except Exception as retry_error:
                            db.rollback()
                            print(f"⚠️ 重试更新也失败: {retry_error}")
                            raise ValueError(
                                f"流水线更新失败，可能是并发修改: {error_msg}"
                            )
                raise

            return True
        except Exception as e:
            db.rollback()
            # 如果是字段不存在的错误，尝试迁移数据库
            if (
                "no such column" in str(e).lower()
                or "webhook_allowed_branches" in str(e).lower()
            ):
                try:
                    from backend.database import migrate_add_webhook_allowed_branches

                    migrate_add_webhook_allowed_branches()
                    # 重试更新
                    db.commit()
                    return True
                except Exception as migrate_error:
                    print(f"⚠️ 数据库迁移失败: {migrate_error}")
                    raise ValueError(f"数据库字段缺失，请重启应用以自动迁移: {str(e)}")
            raise
        finally:
            db.close()

    def delete_pipeline(self, pipeline_id: str) -> bool:
        """删除流水线配置"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not pipeline:
                return False

            if pipeline.config_source == "flow_import":
                from backend.models import FlowImport
                db.query(FlowImport).filter_by(pipeline_id=pipeline_id).delete()
            db.delete(pipeline)
            db.commit()
            return True
        except Exception as e:
            db.rollback()
            raise
        finally:
            db.close()

    def _generate_copy_name(self, base_name: str, team_id: str = None) -> str:
        """生成复制流水线的唯一名称，格式：原名(副本)、原名(副本2)..."""
        base = (base_name or "").strip() or "流水线"
        candidate = f"{base}(副本)"
        if not self.pipeline_name_exists(candidate, team_id):
            return candidate
        n = 2
        while n < 1000:
            candidate = f"{base}(副本{n})"
            if not self.pipeline_name_exists(candidate, team_id):
                return candidate
            n += 1
        return f"{base}(副本{uuid.uuid4().hex[:6]})"

    def copy_pipeline(self, pipeline_id: str, created_by: str = None) -> str:
        """复制流水线配置（重新生成 webhook，清空构建后回调与任务状态，复制成员权限）"""
        db = get_db_session()
        try:
            source = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not source:
                raise ValueError("流水线不存在")

            if source.config_source != "native" or source.workflow_path:
                raise ValueError("非原生流水线不能按原生配置复制")
            new_name = self._generate_copy_name(source.name, source.team_id)
            source_perms = (
                db.query(PipelinePermission)
                .filter(PipelinePermission.pipeline_id == pipeline_id)
                .all()
            )
        finally:
            db.close()

        new_id = self.create_pipeline(
            name=new_name,
            git_url=source.git_url,
            branch=source.branch,
            profile=getattr(source, "profile", None),
            project_type=source.project_type or "jar",
            template=source.template,
            image_name=source.image_name,
            tag=source.tag or "latest",
            push=source.push,
            push_registry=source.push_registry,
            template_params=self._safe_get_json_field(source, "template_params", {}),
            sub_path=source.sub_path,
            use_project_dockerfile=source.use_project_dockerfile,
            dockerfile_name=source.dockerfile_name or "Dockerfile",
            webhook_secret=None,
            webhook_token=None,
            enabled=source.enabled,
            description=source.description or "",
            cron_expression=source.cron_expression,
            webhook_branch_filter=source.webhook_branch_filter,
            webhook_use_push_branch=source.webhook_use_push_branch,
            webhook_allowed_branches=self._safe_get_json_field(
                source, "webhook_allowed_branches", []
            ),
            tag_build_enabled=bool(getattr(source, "tag_build_enabled", False)),
            branch_tag_mapping=self._safe_get_json_field(
                source, "branch_tag_mapping", {}
            ),
            source_id=source.source_id,
            selected_services=self._safe_get_json_field(source, "selected_services", []),
            service_push_config=self._safe_get_json_field(
                source, "service_push_config", {}
            ),
            service_template_params=self._safe_get_json_field(
                source, "service_template_params", {}
            ),
            push_mode=source.push_mode or "multi",
            resource_package_configs=self._safe_get_json_field(
                source, "resource_package_configs", []
            ),
            post_build_webhooks=[],
            team_id=source.team_id,
            group_id=source.group_id,
            created_by=created_by,
        )

        if source_perms:
            db = get_db_session()
            try:
                for perm in source_perms:
                    db.add(
                        PipelinePermission(
                            pipeline_id=new_id,
                            user_id=perm.user_id,
                            permission=perm.permission,
                            granted_by=perm.granted_by or created_by,
                        )
                    )
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

        return new_id

    def record_trigger(
        self,
        pipeline_id: str,
        task_id: str = None,
        trigger_source: str = "unknown",
        trigger_info: dict = None,
    ):
        """记录流水线触发"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not pipeline:
                return

            pipeline.last_triggered_at = datetime.now()
            pipeline.trigger_count = (pipeline.trigger_count or 0) + 1

            if task_id:
                pipeline.current_task_id = task_id

                # 记录到任务历史表
                history = PipelineTaskHistory(
                    pipeline_id=pipeline_id,
                    task_id=task_id,
                    trigger_source=trigger_source,
                    trigger_info=trigger_info or {},
                )
                db.add(history)
                # 立即刷新，确保对象已持久化
                db.flush()

            # 提交主操作
            db.commit()

        except Exception as e:
            db.rollback()
            raise
        finally:
            db.close()

        # 限制历史记录数量（保留最近100条）- 使用单独的数据库会话
        if task_id:
            self._cleanup_old_history(pipeline_id)

    def _cleanup_old_history(self, pipeline_id: str):
        """清理旧的历史记录（保留最近100条）"""
        db = get_db_session()
        try:
            history_count = (
                db.query(PipelineTaskHistory)
                .filter(PipelineTaskHistory.pipeline_id == pipeline_id)
                .count()
            )
            if history_count > 100:
                # 查询需要删除的最旧记录
                oldest_records = (
                    db.query(PipelineTaskHistory)
                    .filter(PipelineTaskHistory.pipeline_id == pipeline_id)
                    .order_by(PipelineTaskHistory.triggered_at.asc())
                    .limit(history_count - 100)
                    .all()
                )
                # 删除最旧的记录
                for record in oldest_records:
                    db.delete(record)
                db.commit()
        except Exception as cleanup_error:
            # 清理失败不影响主流程
            print(f"⚠️ 清理历史记录失败: {cleanup_error}")
            try:
                db.rollback()
            except:
                pass
        finally:
            db.close()

    def get_pipeline_running_task(self, pipeline_id: str) -> Optional[str]:
        """获取流水线当前正在执行的任务ID"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            return pipeline.current_task_id if pipeline else None
        finally:
            db.close()

    def unbind_task(self, pipeline_id: str):
        """解绑流水线的任务绑定"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if pipeline:
                pipeline.current_task_id = None
                db.commit()
        except Exception as e:
            db.rollback()
            raise
        finally:
            db.close()

    def add_task_to_queue(self, pipeline_id: str, task_config: dict) -> str:
        """将任务添加到队列"""
        queue_id = str(uuid.uuid4())
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not pipeline:
                raise ValueError(f"流水线不存在: {pipeline_id}")

            queue = pipeline.task_queue or []
            queue.append(
                {
                    "queue_id": queue_id,
                    "task_config": task_config,
                    "created_at": datetime.now().isoformat(),
                }
            )
            pipeline.task_queue = queue
            pipeline.last_triggered_at = datetime.now()
            db.commit()
            return queue_id
        except Exception as e:
            db.rollback()
            raise
        finally:
            db.close()

    def get_queue_length(self, pipeline_id: str) -> int:
        """获取队列长度（pending 任务表为准，task_queue 仅兼容旧数据读取）。"""
        db = get_db_session()
        try:
            from backend.models import Task

            return (
                db.query(Task)
                .filter(Task.status == "pending", Task.pipeline_id == pipeline_id)
                .count()
            )
        except Exception as e:
            print(f"⚠️ 获取队列长度失败: {e}")
            import traceback

            traceback.print_exc()
            # 回退到使用字段的方式
            pipeline = (
                db.query(Pipeline)
                .filter(Pipeline.pipeline_id == pipeline_id)
                .first()
            )
            return len(pipeline.task_queue or []) if pipeline else 0
        finally:
            db.close()

    def get_next_queued_task(self, pipeline_id: str) -> Optional[dict]:
        """获取队列中的下一个任务配置"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if pipeline and pipeline.task_queue:
                return pipeline.task_queue[0]
            return None
        finally:
            db.close()

    def remove_queued_task(self, pipeline_id: str, queue_id: str = None):
        """从队列中移除任务"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not pipeline or not pipeline.task_queue:
                return

            queue = pipeline.task_queue
            if queue_id:
                pipeline.task_queue = [
                    q for q in queue if q.get("queue_id") != queue_id
                ]
            else:
                pipeline.task_queue = queue[1:] if len(queue) > 1 else []

            db.commit()
        except Exception as e:
            db.rollback()
            raise
        finally:
            db.close()

    def find_pipeline_by_task(self, task_id: str) -> Optional[str]:
        """根据任务ID查找绑定的流水线ID"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.current_task_id == task_id).first()
            )
            return pipeline.pipeline_id if pipeline else None
        finally:
            db.close()

    def check_debounce(self, pipeline_id: str, debounce_seconds: int = 3) -> bool:
        """检查是否在防抖时间内"""
        db = get_db_session()
        try:
            pipeline = (
                db.query(Pipeline).filter(Pipeline.pipeline_id == pipeline_id).first()
            )
            if not pipeline or not pipeline.last_triggered_at:
                return False

            elapsed = (datetime.now() - pipeline.last_triggered_at).total_seconds()
            return elapsed < debounce_seconds
        finally:
            db.close()

    def _generate_config_hash(self, task_config: dict) -> str:
        """生成任务配置的哈希值（用于判断是否为相同信息）"""
        import hashlib
        import json

        # 提取关键字段进行比较
        key_fields = {
            "pipeline_id": task_config.get("pipeline_id"),
            "branch": task_config.get("branch"),
            "tag": task_config.get("tag"),
            "selected_services": (
                sorted(task_config.get("selected_services", []))
                if task_config.get("selected_services")
                else None
            ),
        }

        # 生成哈希值
        config_str = json.dumps(key_fields, sort_keys=True, ensure_ascii=False)
        return hashlib.md5(config_str.encode("utf-8")).hexdigest()

    def check_same_trigger_info(
        self, pipeline_id: str, task_config: dict, debounce_seconds: int = 3
    ) -> bool:
        """
        检查是否为相同信息的触发（用于防抖）
        使用预占机制避免并发竞态条件：如果通过检查，立即更新记录（预占）

        Args:
            pipeline_id: 流水线ID
            task_config: 任务配置字典
            debounce_seconds: 防抖时间（秒）

        Returns:
            True 如果是相同信息且在防抖时间内，False 否则
        """
        with self.lock:
            # 生成当前配置的哈希值
            current_hash = self._generate_config_hash(task_config)
            current_time = datetime.now()

            # 获取最后一次触发的配置信息
            last_config = self._last_trigger_configs.get(pipeline_id)

            if not last_config:
                # 没有历史记录，不是相同信息，立即预占（更新记录）
                print(
                    f"🔍 [防抖检查] 流水线 {pipeline_id[:8]} 没有历史记录，预占记录: hash={current_hash[:8]}..."
                )
                self._last_trigger_configs[pipeline_id] = {
                    "config_hash": current_hash,
                    "timestamp": current_time,
                }
                return False

            # 检查时间间隔
            elapsed = (current_time - last_config["timestamp"]).total_seconds()
            if elapsed >= debounce_seconds:
                # 超过防抖时间，不是相同信息，立即预占（更新记录）
                print(
                    f"🔍 [防抖检查] 流水线 {pipeline_id[:8]} 超过防抖时间 ({elapsed:.2f}s >= {debounce_seconds}s)，预占记录: hash={current_hash[:8]}..."
                )
                self._last_trigger_configs[pipeline_id] = {
                    "config_hash": current_hash,
                    "timestamp": current_time,
                }
                return False

            # 检查配置哈希值是否相同
            is_same = last_config["config_hash"] == current_hash
            if is_same:
                print(
                    f"🚫 [防抖检查] 流水线 {pipeline_id[:8]} 检测到相同信息（{elapsed:.2f}s内）: hash={current_hash[:8]}..."
                )
            else:
                # 配置不同，但仍在防抖时间内，预占记录（使用新的配置）
                print(
                    f"🔍 [防抖检查] 流水线 {pipeline_id[:8]} 配置不同但仍在防抖时间内，预占新记录: old_hash={last_config['config_hash'][:8]}..., new_hash={current_hash[:8]}..."
                )
                self._last_trigger_configs[pipeline_id] = {
                    "config_hash": current_hash,
                    "timestamp": current_time,
                }
            return is_same

    def update_last_trigger_config(self, pipeline_id: str, task_config: dict):
        """
        更新最后一次触发的配置信息

        Args:
            pipeline_id: 流水线ID
            task_config: 任务配置字典
        """
        with self.lock:
            config_hash = self._generate_config_hash(task_config)
            self._last_trigger_configs[pipeline_id] = {
                "config_hash": config_hash,
                "timestamp": datetime.now(),
            }

    def reserve_webhook_delivery(
        self,
        dedupe_key: str,
        pipeline_id: str,
        event: str = "",
        platform: str = "",
        ref: str = "",
        commit_sha: str = "",
        delivery_id: str = "",
        stale_seconds: int = 300,
        keep_completed: bool = False,
    ) -> Dict[str, Any]:
        """Reserve a webhook delivery idempotently before creating tasks."""
        if not dedupe_key or not pipeline_id:
            return {"reserved": True, "duplicate": False}

        db = get_db_session()
        now = datetime.now()
        try:
            delivery = WebhookDelivery(
                dedupe_key=dedupe_key,
                pipeline_id=pipeline_id,
                event=event or "",
                platform=platform or "",
                ref=ref or "",
                commit_sha=commit_sha or "",
                delivery_id=delivery_id or "",
                status="reserved",
                created_at=now,
                updated_at=now,
            )
            db.add(delivery)
            db.commit()
            return {"reserved": True, "duplicate": False}
        except IntegrityError:
            db.rollback()
            existing = (
                db.query(WebhookDelivery)
                .filter(WebhookDelivery.dedupe_key == dedupe_key)
                .first()
            )
            if not existing:
                return {"reserved": False, "duplicate": True}

            age = (
                now - (existing.updated_at or existing.created_at or now)
            ).total_seconds()
            if age < stale_seconds or (keep_completed and existing.task_id):
                return {
                    "reserved": False,
                    "duplicate": True,
                    "task_id": existing.task_id,
                    "status": existing.status,
                    "created_at": (
                        existing.created_at.isoformat()
                        if existing.created_at
                        else None
                    ),
                }

            existing.pipeline_id = pipeline_id
            existing.event = event or ""
            existing.platform = platform or ""
            existing.ref = ref or ""
            existing.commit_sha = commit_sha or ""
            existing.delivery_id = delivery_id or ""
            existing.task_id = None
            existing.status = "reserved"
            existing.updated_at = now
            db.commit()
            return {"reserved": True, "duplicate": False, "stale_reused": True}
        except Exception as e:
            db.rollback()
            print(f"⚠️ Webhook delivery 占位失败，继续执行: {e}")
            return {"reserved": True, "duplicate": False, "error": str(e)}
        finally:
            db.close()

    def complete_webhook_delivery(
        self, dedupe_key: str, task_id: str, status: str = "created"
    ) -> None:
        """Attach the created task to a reserved webhook delivery."""
        if not dedupe_key:
            return
        db = get_db_session()
        try:
            delivery = (
                db.query(WebhookDelivery)
                .filter(WebhookDelivery.dedupe_key == dedupe_key)
                .first()
            )
            if not delivery:
                return
            delivery.task_id = task_id
            delivery.status = status
            delivery.updated_at = datetime.now()
            db.commit()
        except Exception as e:
            db.rollback()
            print(f"⚠️ Webhook delivery 回填失败: {e}")
        finally:
            db.close()

    def release_webhook_delivery(self, dedupe_key: str) -> None:
        """Release an unused webhook delivery reservation."""
        if not dedupe_key:
            return
        db = get_db_session()
        try:
            delivery = (
                db.query(WebhookDelivery)
                .filter(WebhookDelivery.dedupe_key == dedupe_key)
                .first()
            )
            if not delivery or delivery.task_id:
                return
            db.delete(delivery)
            db.commit()
        except Exception as e:
            db.rollback()
            print(f"⚠️ Webhook delivery 释放失败: {e}")
        finally:
            db.close()

    def check_running_task_config(self, pipeline_id: str, task_config: dict) -> bool:
        """
        检查运行中的任务是否是相同配置

        Args:
            pipeline_id: 流水线ID
            task_config: 任务配置字典

        Returns:
            True 如果运行中的任务也是相同配置，False 否则
        """
        try:
            # 获取运行中的任务ID
            current_task_id = self.get_pipeline_running_task(pipeline_id)
            if not current_task_id:
                print(f"🔍 [运行中任务检查] 流水线 {pipeline_id[:8]} 没有运行中的任务")
                return False

            # 获取任务信息
            from backend.handlers import BuildManager

            build_manager = BuildManager()
            task = build_manager.task_manager.get_task(current_task_id)
            if not task:
                print(
                    f"🔍 [运行中任务检查] 流水线 {pipeline_id[:8]} 运行中的任务 {current_task_id[:8]}... 不存在"
                )
                return False

            # 检查任务状态
            task_status = task.get("status")
            if task_status not in ["pending", "running"]:
                print(
                    f"🔍 [运行中任务检查] 流水线 {pipeline_id[:8]} 任务 {current_task_id[:8]}... 状态为 {task_status}，不在运行中"
                )
                return False

            # 获取任务配置
            task_config_data = task.get("task_config", {})
            if not task_config_data:
                print(
                    f"🔍 [运行中任务检查] 流水线 {pipeline_id[:8]} 任务 {current_task_id[:8]}... 没有配置信息"
                )
                return False

            # 生成配置哈希值
            current_hash = self._generate_config_hash(task_config)
            task_hash = self._generate_config_hash(task_config_data)

            # 比较哈希值
            if task_hash == current_hash:
                print(
                    f"🔍 [运行中任务检查] 流水线 {pipeline_id[:8]} 运行中的任务 {current_task_id[:8]}... 是相同配置: hash={current_hash[:8]}..."
                )
                return True
            else:
                print(
                    f"🔍 [运行中任务检查] 流水线 {pipeline_id[:8]} 运行中的任务 {current_task_id[:8]}... 配置不同: task_hash={task_hash[:8]}..., current_hash={current_hash[:8]}..."
                )
                return False
        except Exception as e:
            print(f"⚠️ [运行中任务检查] 检查运行中任务失败: {e}")
            import traceback

            traceback.print_exc()
            # 出错时返回 False，允许创建任务（避免阻塞）
            return False

    def check_queued_task_exists(self, pipeline_id: str, task_config: dict) -> bool:
        """
        检查队列中是否已有相同配置的待执行任务

        Args:
            pipeline_id: 流水线ID
            task_config: 任务配置字典

        Returns:
            True 如果队列中已有相同配置的任务，False 否则
        """
        try:
            from backend.handlers import BuildManager

            build_manager = BuildManager()
            # 获取所有待执行的任务（pending 状态）
            pending_tasks = build_manager.task_manager.list_tasks(status="pending")

            # 生成当前配置的哈希值
            current_hash = self._generate_config_hash(task_config)

            # 检查是否有相同配置的任务
            for task in pending_tasks:
                task_config_data = task.get("task_config", {})
                task_pipeline_id = task_config_data.get("pipeline_id")

                # 只检查同一流水线的任务
                if task_pipeline_id == pipeline_id:
                    task_hash = self._generate_config_hash(task_config_data)
                    if task_hash == current_hash:
                        task_id = task.get("task_id", "unknown")
                        print(
                            f"🔍 [队列检查] 流水线 {pipeline_id[:8]} 队列中已存在相同配置的任务: task_id={task_id[:8]}..., hash={current_hash[:8]}..."
                        )
                        return True

            print(
                f"🔍 [队列检查] 流水线 {pipeline_id[:8]} 队列中未找到相同配置的任务: hash={current_hash[:8]}..."
            )
            return False
        except Exception as e:
            print(f"⚠️ [队列检查] 检查队列失败: {e}")
            import traceback

            traceback.print_exc()
            # 出错时返回 False，允许创建任务（避免阻塞）
            return False

    def check_duplicate_task(
        self, pipeline_id: str, task_config: dict, debounce_seconds: int = 3
    ) -> Optional[str]:
        """
        综合检查是否有重复任务（防抖、运行中任务、队列）

        Args:
            pipeline_id: 流水线ID
            task_config: 任务配置字典
            debounce_seconds: 防抖时间（秒）

        Returns:
            "debounced" - 防抖时间内的相同配置（直接屏蔽）
            "running_same_config" - 运行中的任务也是相同配置（需要排队）
            "queued_same_config" - 队列中已有相同配置的任务（需要排队）
            None - 没有重复，可以创建新任务
        """
        print(
            f"🔍 [综合检查] 开始检查重复任务: pipeline_id={pipeline_id[:8]}..., debounce_seconds={debounce_seconds}"
        )

        # 1. 检查防抖时间内的相同配置
        is_same_trigger = self.check_same_trigger_info(
            pipeline_id, task_config, debounce_seconds
        )
        if is_same_trigger:
            print(
                f"🚫 [综合检查] 防抖时间内的相同配置，直接屏蔽: pipeline_id={pipeline_id[:8]}..."
            )
            return "debounced"

        # 2. 检查运行中的任务是否是相同配置
        is_running_same_config = self.check_running_task_config(
            pipeline_id, task_config
        )
        if is_running_same_config:
            print(
                f"🔍 [综合检查] 运行中的任务也是相同配置，需要排队: pipeline_id={pipeline_id[:8]}..."
            )
            return "running_same_config"

        # 3. 检查队列中是否有相同配置的任务
        is_queued_same_config = self.check_queued_task_exists(pipeline_id, task_config)
        if is_queued_same_config:
            print(
                f"🔍 [综合检查] 队列中已有相同配置的任务，需要排队: pipeline_id={pipeline_id[:8]}..."
            )
            return "queued_same_config"

        # 4. 没有重复，可以创建新任务
        print(
            f"✅ [综合检查] 没有重复任务，可以创建新任务: pipeline_id={pipeline_id[:8]}..."
        )
        return None

    def verify_webhook_signature(
        self,
        payload: bytes,
        signature: str,
        secret: str,
        signature_header: str = "sha256",
    ) -> bool:
        """验证 Webhook 签名"""
        try:
            if "=" in signature:
                algo, sig = signature.split("=", 1)
            else:
                algo = signature_header
                sig = signature

            if algo.lower() == "sha1":
                mac = hmac.new(secret.encode(), payload, hashlib.sha1)
            elif algo.lower() == "sha256":
                mac = hmac.new(secret.encode(), payload, hashlib.sha256)
            else:
                print(f"❌ 不支持的签名算法: {algo}")
                return False

            expected_sig = mac.hexdigest()
            result = hmac.compare_digest(expected_sig, sig)

            if not result:
                print(
                    f"❌ 签名不匹配: expected={expected_sig[:8]}..., got={sig[:8]}..., algo={algo}"
                )

            return result
        except Exception as e:
            print(f"❌ Webhook 签名验证异常: {e}")
            import traceback

            traceback.print_exc()
            return False

    def check_same_branch_task_running_or_queued(
        self, pipeline_id: str, branch: str
    ) -> bool:
        """
        检查是否有相同分支的任务正在运行或排队
        
        Args:
            pipeline_id: 流水线ID
            branch: 分支名称
            
        Returns:
            True 如果有相同分支的任务在运行或排队，False 否则
        """
        try:
            from backend.handlers import BuildManager

            build_manager = BuildManager()
            
            # 获取所有运行中或待执行的任务
            running_tasks = build_manager.task_manager.list_tasks(status="running")
            pending_tasks = build_manager.task_manager.list_tasks(status="pending")
            
            # 合并所有活跃任务
            active_tasks = running_tasks + pending_tasks
            
            # 检查是否有相同流水线和相同分支的任务
            for task in active_tasks:
                task_config = task.get("task_config", {})
                task_pipeline_id = task_config.get("pipeline_id")
                task_branch = task_config.get("branch")
                
                # 也检查任务对象本身的 branch 字段（向后兼容）
                if not task_branch:
                    task_branch = task.get("branch")
                
                # 检查是否是同一流水线和同一分支
                if task_pipeline_id == pipeline_id and task_branch == branch:
                    task_id = task.get("task_id", "unknown")
                    task_status = task.get("status", "unknown")
                    print(
                        f"🔍 [分支检查] 流水线 {pipeline_id[:8]}... 分支 {branch} 已有任务在 {task_status}: task_id={task_id[:8]}..."
                    )
                    return True
            
            print(
                f"🔍 [分支检查] 流水线 {pipeline_id[:8]}... 分支 {branch} 没有运行中或排队的任务，可以立即执行"
            )
            return False
        except Exception as e:
            print(f"⚠️ [分支检查] 检查相同分支任务失败: {e}")
            import traceback

            traceback.print_exc()
            # 出错时返回 False，允许创建任务（避免阻塞）
            return False
