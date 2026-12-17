# backend/agent_host_manager.py
"""
Agent主机资源管理模块
用于管理通过WebSocket连接的Agent主机
"""
import os
import uuid
import hashlib
import threading
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any
from backend.database import get_db_session, init_db
from backend.models import AgentHost, relay_agent_name
from backend.config import load_config
from backend.portainer_client import PortainerClient

logger = logging.getLogger(__name__)


def enrollment_digest(token: str) -> str:
    # Distinguish one-command credentials from older plaintext Agent tokens.
    return "j:" + hashlib.sha256(token.encode()).hexdigest()[:62]


def portainer_key(host: AgentHost) -> str:
    """Read encrypted API keys and retain compatibility with existing host records."""
    from backend.crypto_utils import decrypt_password

    value = host.portainer_api_key or ""
    return decrypt_password(value[7:]) if value.startswith("enc:v1:") else value


def _portainer_auth_mode(host_obj: AgentHost) -> str:
    return getattr(host_obj, "portainer_auth_mode", None) or "apiKey"


def _portainer_credentials_configured(host_obj: AgentHost) -> bool:
    if _portainer_auth_mode(host_obj) == "password":
        return bool(host_obj.portainer_username and host_obj.portainer_password)
    return bool(host_obj.portainer_api_key)


def create_portainer_client_from_host(
    host_obj: AgentHost, endpoint_id: Optional[int] = None
) -> PortainerClient:
    """根据主机记录创建 Portainer 客户端。"""
    eid = (
        endpoint_id
        if endpoint_id is not None
        else host_obj.portainer_endpoint_id
    )
    if eid is None:
        eid = 0
    mode = _portainer_auth_mode(host_obj)
    if mode == "password":
        if not host_obj.portainer_username or not host_obj.portainer_password:
            raise ValueError("Portainer 账号密码未配置")
        return PortainerClient.from_host_credentials(
            host_obj.portainer_url,
            int(eid),
            username=host_obj.portainer_username,
            password=host_obj.portainer_password,
            relay_agent_id=host_obj.relay_agent_id,
            auth_mode="password",
        )
    if not host_obj.portainer_api_key:
        raise ValueError("Portainer API Key 未配置")
    return PortainerClient(
        host_obj.portainer_url, portainer_key(host_obj), int(eid), relay_agent_id=host_obj.relay_agent_id
    )


# 确保数据库已初始化
try:
    init_db()
except:
    pass


class AgentHostManager:
    """Agent主机资源管理器"""

    _instance = None
    _lock = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._lock = threading.Lock()
            cls._instance._init()
        return cls._instance

    def _init(self):
        """初始化Agent主机管理器"""
        pass

    def _generate_token(self) -> str:
        """生成唯一token"""
        # 使用UUID + 时间戳 + 随机数生成唯一token
        token_data = f"{uuid.uuid4()}{datetime.now().timestamp()}{os.urandom(16).hex()}"
        token = hashlib.sha256(token_data.encode()).hexdigest()[:32]
        return token

    def _to_dict(self, host: AgentHost) -> Optional[Dict]:
        """将数据库模型转换为字典"""
        if not host:
            return None

        return {
            "host_id": host.host_id,
            "relay_agent_id": host.relay_agent_id,
            "relay_agent_name": relay_agent_name(host),
            "name": host.name,
            "host_type": host.host_type or "agent",
            "token": None if (host.token or "").startswith("j:") else host.token,
            "purpose": host.purpose or "deploy",
            "quick_join": (host.token or "").startswith("j:"),
            "agent_unique_id": host.agent_unique_id,
            "portainer_url": host.portainer_url,
            "portainer_auth_mode": _portainer_auth_mode(host),
            "portainer_endpoint_id": host.portainer_endpoint_id,
            "status": host.status,
            "last_heartbeat": (
                host.last_heartbeat.isoformat() if host.last_heartbeat else None
            ),
            "host_info": host.host_info or {},
            "docker_info": host.docker_info or {},
            "description": host.description,
            "created_at": host.created_at.isoformat() if host.created_at else None,
            "updated_at": host.updated_at.isoformat() if host.updated_at else None,
            "team_id": host.team_id,
            "group_id": host.group_id,
            "created_by": host.created_by,
        }

    def add_agent_host(
        self,
        name: str,
        host_type: str = "agent",
        description: str = "",
        portainer_url: str = None,
        portainer_auth_mode: str = "apiKey",
        portainer_api_key: str = None,
        portainer_username: str = None,
        portainer_password: str = None,
        portainer_endpoint_id: int = None,
        team_id: str = None,
        group_id: str = None,
        created_by: str = None,
    ) -> Dict:
        """
        添加主机（支持 Agent 和 Portainer 类型）

        Args:
            name: 主机名称
            host_type: 主机类型（agent 或 portainer）
            description: 描述
            portainer_url: Portainer API URL（Portainer 类型必需）
            portainer_api_key: Portainer API Key（Portainer 类型必需）
            portainer_endpoint_id: Portainer Endpoint ID（Portainer 类型必需）
        """
        with self._lock:
            db = get_db_session()
            try:
                # 检查名称是否已存在
                existing = db.query(AgentHost).filter(AgentHost.name == name).first()
                if existing:
                    raise ValueError(f"主机名称 '{name}' 已存在")

                host_id = str(uuid.uuid4())
                token = None

                if host_type == "agent":
                    # Agent 类型：生成 token
                    token = self._generate_token()
                    # 确保token唯一
                    while db.query(AgentHost).filter(AgentHost.token == token).first():
                        token = self._generate_token()
                elif host_type == "portainer":
                    auth_mode = portainer_auth_mode or "apiKey"
                    if not portainer_url or portainer_endpoint_id is None:
                        raise ValueError(
                            "Portainer 类型主机需要提供 portainer_url 和 portainer_endpoint_id"
                        )
                    if auth_mode == "password":
                        if not portainer_username or not portainer_password:
                            raise ValueError(
                                "账号密码模式需要提供 portainer_username 和 portainer_password"
                            )
                    elif not portainer_api_key:
                        raise ValueError(
                            "API Key 模式需要提供 portainer_api_key"
                        )
                    token = None

                # 构建创建参数，对于 Portainer 类型，token 为 None
                create_params = {
                    "host_id": host_id,
                    "name": name,
                    "host_type": host_type,
                    "status": "offline",
                    "host_info": {},
                    "docker_info": {},
                    "description": description,
                    "team_id": team_id,
                    "group_id": group_id,
                    "created_by": created_by,
                }

                # 根据主机类型设置不同的字段
                if host_type == "agent":
                    create_params["token"] = token
                elif host_type == "portainer":
                    create_params["token"] = None
                    create_params["portainer_url"] = portainer_url
                    create_params["portainer_auth_mode"] = portainer_auth_mode or "apiKey"
                    create_params["portainer_endpoint_id"] = portainer_endpoint_id
                    if (portainer_auth_mode or "apiKey") == "password":
                        create_params["portainer_username"] = portainer_username
                        create_params["portainer_password"] = portainer_password
                        create_params["portainer_api_key"] = None
                    else:
                        create_params["portainer_api_key"] = portainer_api_key
                        create_params["portainer_username"] = None
                        create_params["portainer_password"] = None

                host_obj = AgentHost(**create_params)

                db.add(host_obj)
                db.commit()

                print(f"✅ 主机添加成功: {host_id} ({name}, 类型: {host_type})")
                return self._to_dict(host_obj)
            except Exception as e:
                db.rollback()
                raise
            finally:
                db.close()

    def get_agent_host_by_token(self, token: str) -> Optional[Dict]:
        """根据token查找主机"""
        db = get_db_session()
        try:
            if not token or token.startswith("j:"):
                return None
            if token.startswith("join_"):
                token = enrollment_digest(token)
            host = db.query(AgentHost).filter(AgentHost.token == token).first()
            return self._to_dict(host) if host else None
        finally:
            db.close()

    def get_agent_host_by_unique_id(self, unique_id: str) -> Optional[Dict]:
        """根据唯一标识查找主机"""
        db = get_db_session()
        try:
            host = (
                db.query(AgentHost)
                .filter(AgentHost.agent_unique_id == unique_id)
                .first()
            )
            return self._to_dict(host) if host else None
        finally:
            db.close()

    def update_host_status(
        self,
        host_id: str,
        status: str,
        host_info: Optional[Dict] = None,
        docker_info: Optional[Dict] = None,
    ) -> Optional[Dict]:
        """更新主机状态和信息"""
        with self._lock:
            db = get_db_session()
            try:
                host_obj = (
                    db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
                )
                if not host_obj:
                    return None

                host_obj.status = status
                host_obj.last_heartbeat = datetime.now()

                if host_info is not None:
                    # Assign a new object so SQLAlchemy detects updates to JSON columns.
                    host_obj.host_info = {**(host_obj.host_info or {}), **host_info}

                if docker_info is not None:
                    host_obj.docker_info = {**(host_obj.docker_info or {}), **docker_info}

                host_obj.updated_at = datetime.now()
                db.commit()

                return self._to_dict(host_obj)
            except Exception as e:
                db.rollback()
                raise
            finally:
                db.close()

    def update_host_info(
        self,
        host_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        portainer_url: Optional[str] = None,
        portainer_auth_mode: Optional[str] = None,
        portainer_api_key: Optional[str] = None,
        portainer_username: Optional[str] = None,
        portainer_password: Optional[str] = None,
        portainer_endpoint_id: Optional[int] = None,
    ) -> Optional[Dict]:
        """更新主机基本信息"""
        with self._lock:
            db = get_db_session()
            try:
                host_obj = (
                    db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
                )
                if not host_obj:
                    return None

                if name and name != host_obj.name:
                    existing = (
                        db.query(AgentHost)
                        .filter(AgentHost.name == name, AgentHost.host_id != host_id)
                        .first()
                    )
                    if existing:
                        raise ValueError(f"Agent主机名称 '{name}' 已存在")
                    host_obj.name = name

                if description is not None:
                    host_obj.description = description

                # 更新 Portainer 相关字段（如果是 Portainer 类型）
                if host_obj.host_type == "portainer":
                    if portainer_url is not None:
                        if host_obj.relay_agent_id and portainer_url != host_obj.portainer_url:
                            raise ValueError("经 Agent 接入的主机不能更改地址，请重新接入")
                        host_obj.portainer_url = portainer_url
                    if portainer_auth_mode is not None:
                        host_obj.portainer_auth_mode = portainer_auth_mode
                        if portainer_auth_mode == "password":
                            host_obj.portainer_api_key = None
                        elif portainer_auth_mode == "apiKey":
                            host_obj.portainer_username = None
                            host_obj.portainer_password = None
                    if portainer_api_key is not None:
                        if host_obj.relay_agent_id and portainer_api_key:
                            from backend.crypto_utils import encrypt_password
                            portainer_api_key = "enc:v1:" + encrypt_password(portainer_api_key)
                        host_obj.portainer_api_key = portainer_api_key
                    if portainer_username is not None:
                        host_obj.portainer_username = portainer_username
                    if portainer_password is not None:
                        host_obj.portainer_password = portainer_password
                    if portainer_endpoint_id is not None:
                        host_obj.portainer_endpoint_id = portainer_endpoint_id

                host_obj.updated_at = datetime.now()
                db.commit()

                return self._to_dict(host_obj)
            except Exception as e:
                db.rollback()
                raise
            finally:
                db.close()

    def test_portainer_connection(
        self,
        portainer_url: str,
        endpoint_id: int,
        *,
        api_key: Optional[str] = None,
        auth_mode: str = "apiKey",
        username: Optional[str] = None,
        password: Optional[str] = None,
        relay_agent_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        测试 Portainer 连接

        Args:
            portainer_url: Portainer API URL
            endpoint_id: Portainer Endpoint ID
            api_key: API Key（apiKey 模式）
            auth_mode: apiKey | password
            username: 用户名（password 模式）
            password: 密码（password 模式）

        Returns:
            测试结果
        """
        try:
            client = PortainerClient.from_host_credentials(
                portainer_url,
                endpoint_id,
                api_key=api_key,
                username=username,
                password=password,
                auth_mode=auth_mode,
                relay_agent_id=relay_agent_id,
            )
            result = client.test_connection()

            if result.get("success"):
                # 获取 Docker 信息
                try:
                    docker_info_raw = client.get_docker_info()

                    # 构建结构化的 docker_info
                    docker_info_structured = {
                        "version": docker_info_raw.get("ServerVersion", ""),
                        "containers": docker_info_raw.get("Containers", 0),
                        "images": docker_info_raw.get("Images", 0),
                    }

                    # 从 Docker info 中提取 Swarm 状态
                    swarm_info = docker_info_raw.get("Swarm", {})
                    if isinstance(swarm_info, dict):
                        swarm_state = swarm_info.get("LocalNodeState", "")
                        docker_info_structured["stack_supported"] = (
                            swarm_state == "active"
                        )
                        docker_info_structured["swarm_mode"] = swarm_state
                    else:
                        docker_info_structured["stack_supported"] = False
                        docker_info_structured["swarm_mode"] = "unknown"

                    # Portainer API 可能不支持直接检测 docker-compose，标记为未知
                    docker_info_structured["compose_supported"] = None  # None 表示未知
                    docker_info_structured["compose_version"] = None

                    result["docker_info"] = docker_info_structured
                except:
                    pass

            return result
        except Exception as e:
            return {"success": False, "message": f"连接测试失败: {str(e)}"}

    def update_portainer_host_status(
        self, host_id: str, retry_count: int = 3
    ) -> Optional[Dict]:
        """
        更新 Portainer 主机状态（通过 API 获取最新信息）
        使用重试机制，避免网络波动导致的误判

        Args:
            host_id: 主机ID
            retry_count: 重试次数（默认3次）

        Returns:
            更新后的主机信息
        """
        db = get_db_session()
        try:
            host_obj = db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
            if not host_obj or host_obj.host_type != "portainer":
                return None

            if (
                not host_obj.portainer_url
                or not _portainer_credentials_configured(host_obj)
                or host_obj.portainer_endpoint_id is None
            ):
                return None

            # 重试机制：只有在多次失败后才标记为离线
            last_error = None
            success = False

            for attempt in range(retry_count):
                try:
                    client = create_portainer_client_from_host(host_obj)

                    # 测试连接（使用较短的超时时间，避免长时间等待）
                    test_result = client.test_connection()
                    if test_result.get("success"):
                        success = True
                        host_obj.status = "online"

                        # 获取 Docker 信息
                        try:
                            docker_info = client.get_docker_info()

                            # 构建完整的 docker_info 字典
                            updated_docker_info = {
                                "version": docker_info.get("ServerVersion", ""),
                                "containers": docker_info.get("Containers", 0),
                                "images": docker_info.get("Images", 0),
                            }

                            # 从 Docker info 中提取 Swarm 状态
                            swarm_info = docker_info.get("Swarm", {})
                            if isinstance(swarm_info, dict):
                                swarm_state = swarm_info.get("LocalNodeState", "")
                                updated_docker_info["stack_supported"] = (
                                    swarm_state == "active"
                                )
                                updated_docker_info["swarm_mode"] = swarm_state
                            else:
                                updated_docker_info["stack_supported"] = False
                                updated_docker_info["swarm_mode"] = "unknown"

                            # Portainer API 可能不支持直接检测 docker-compose，标记为未知
                            updated_docker_info["compose_supported"] = (
                                None  # None 表示未知
                            )
                            updated_docker_info["compose_version"] = None

                            # 合并到现有的 docker_info 中（保留之前的 compose_supported 等字段）
                            current_docker_info = host_obj.docker_info or {}
                            current_docker_info.update(updated_docker_info)
                            host_obj.docker_info = current_docker_info
                        except Exception as docker_e:
                            # Docker 信息获取失败不影响在线状态
                            logger.warning(f"获取 Docker 信息失败: {docker_e}")

                        host_obj.last_heartbeat = datetime.now()
                        db.commit()

                        if attempt > 0:
                            logger.info(
                                f"Portainer 主机 {host_obj.name} 在第 {attempt + 1} 次尝试后成功连接"
                            )

                        return self._to_dict(host_obj)
                    else:
                        last_error = test_result.get("message", "连接测试失败")
                        if attempt < retry_count - 1:
                            # 等待后重试（指数退避）
                            import time

                            wait_time = (attempt + 1) * 0.5  # 0.5秒, 1秒, 1.5秒
                            time.sleep(wait_time)
                            logger.debug(
                                f"Portainer 主机 {host_obj.name} 连接失败，{wait_time}秒后重试 ({attempt + 1}/{retry_count})"
                            )

                except Exception as e:
                    last_error = str(e)
                    if attempt < retry_count - 1:
                        # 等待后重试（指数退避）
                        import time

                        wait_time = (attempt + 1) * 0.5
                        time.sleep(wait_time)
                        logger.debug(
                            f"Portainer 主机 {host_obj.name} 连接异常，{wait_time}秒后重试 ({attempt + 1}/{retry_count}): {e}"
                        )

            # 所有重试都失败，但只有在之前是在线状态时才标记为离线
            # 如果之前就是离线状态，保持离线（避免频繁切换）
            if host_obj.status == "online":
                logger.warning(
                    f"Portainer 主机 {host_obj.name} 连接失败（{retry_count}次重试），标记为离线: {last_error}"
                )
                host_obj.status = "offline"
            else:
                # 如果之前就是离线，不更新状态，避免频繁检测
                logger.debug(f"Portainer 主机 {host_obj.name} 仍然离线: {last_error}")

            host_obj.last_heartbeat = datetime.now()
            db.commit()

            return self._to_dict(host_obj)

        except Exception as e:
            logger.exception(f"更新 Portainer 主机状态失败: {e}")
            # 发生异常时，不改变状态，避免误判
            return self._to_dict(host_obj) if host_obj else None
        finally:
            db.close()

    def list_agent_hosts(self) -> List[Dict]:
        """列出所有Agent主机"""
        db = get_db_session()
        try:
            hosts = db.query(AgentHost).order_by(AgentHost.created_at.desc()).all()
            return [self._to_dict(h) for h in hosts]
        finally:
            db.close()

    def get_agent_host(self, host_id: str) -> Optional[Dict]:
        """获取Agent主机信息"""
        db = get_db_session()
        try:
            host = db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
            return self._to_dict(host) if host else None
        finally:
            db.close()

    def delete_agent_host(self, host_id: str) -> bool:
        """删除Agent主机"""
        with self._lock:
            db = get_db_session()
            try:
                host = db.query(AgentHost).filter(AgentHost.host_id == host_id).first()
                if not host:
                    return False

                from backend.models import Host
                if (db.query(Host).filter_by(relay_agent_id=host_id).first()
                        or db.query(AgentHost).filter_by(relay_agent_id=host_id).first()):
                    raise ValueError("此 Agent 正在代理其他主机，请先切换连接方式")
                db.delete(host)
                db.commit()

                print(f"✅ Agent主机已删除: {host_id}")
                return True
            except Exception as e:
                db.rollback()
                raise
            finally:
                db.close()

    def generate_deploy_command(
        self,
        host_id: str,
        deploy_type: str = "run",
        agent_image: str = "local/app2docker-agent:3.3.0",
        server_url: Optional[str] = None,
    ) -> Dict:
        """生成部署命令

        Args:
            host_id: 主机ID
            deploy_type: 部署类型，'run' 或 'stack'
            agent_image: Agent镜像名称
            server_url: 服务器URL（如果为None，则从配置中获取）

        Returns:
            包含部署命令的字典
        """
        host = self.get_agent_host(host_id)
        if not host:
            raise ValueError(f"Agent主机不存在: {host_id}")

        if host.get("quick_join"):
            raise ValueError("一键接入的令牌仅在安装时下发，无法再次显示")
        token = host["token"]

        # 获取服务器URL
        if server_url is None:
            config = load_config()
            server_config = config.get("server", {})
            host_addr = server_config.get("host", "0.0.0.0")
            port = server_config.get("port", 8000)

            # 如果是0.0.0.0，尝试获取实际IP
            if host_addr == "0.0.0.0":
                import socket

                try:
                    # 连接到外部地址以获取本机IP
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s.connect(("8.8.8.8", 80))
                    host_addr = s.getsockname()[0]
                    s.close()
                except:
                    host_addr = "localhost"

            # 构建WebSocket URL
            ws_protocol = "ws"
            if port == 443:
                ws_protocol = "wss"
            server_url = f"{ws_protocol}://{host_addr}:{port}"

        if deploy_type == "run":
            # Docker Run方式
            command = f"""docker run -d \\
  --name app2docker-agent \\
  --restart=always \\
  -e AGENT_AUTH_HEADERS=1 -e AGENT_ALLOW_DEPLOY=0 -e AGENT_TOKEN={token} \\
  -e SERVER_URL={server_url} \\
  -v /var/run/docker.sock:/var/run/docker.sock \\
  -v /proc:/host/proc:ro \\
  -v /sys:/host/sys:ro \\
  {agent_image}"""

            return {
                "type": "run",
                "command": command,
                "description": "使用docker run命令部署Agent",
            }

        elif deploy_type == "stack":
            # Docker Stack方式（Docker Compose v2 不再需要 version 字段）
            compose_content = f"""services:
  agent:
    image: {agent_image}
    container_name: app2docker-agent
    restart: always
    environment:
      - AGENT_AUTH_HEADERS=1
      - AGENT_ALLOW_DEPLOY=0
      - AGENT_TOKEN={token}
      - SERVER_URL={server_url}
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /proc:/host/proc:ro
      - /sys:/host/sys:ro
    networks:
      - agent-network

networks:
  agent-network:
    driver: bridge"""

            deploy_command = f"""# 1. 创建docker-compose.yml文件
cat > docker-compose.yml << 'EOF'
{compose_content}
EOF

# 2. 部署stack
docker stack deploy -c docker-compose.yml app2docker-agent

# 或者使用docker-compose（如果使用docker-compose而不是swarm）
# docker-compose up -d"""

            return {
                "type": "stack",
                "command": deploy_command,
                "compose_content": compose_content,
                "description": "使用docker stack deploy命令部署Agent",
            }

        else:
            raise ValueError(f"不支持的部署类型: {deploy_type}")

    def check_offline_hosts(self, timeout_seconds: int = 60):
        """
        检查并更新离线主机（心跳超时）
        注意：只检查 Agent 类型的主机，Portainer 类型的主机通过 API 检测，不依赖心跳
        """
        db = get_db_session()
        try:
            timeout_threshold = datetime.now() - timedelta(seconds=timeout_seconds)
            # 只检查 Agent 类型的主机（Portainer 类型不依赖心跳）
            hosts = (
                db.query(AgentHost)
                .filter(
                    AgentHost.host_type == "agent",  # 只检查 Agent 类型
                    AgentHost.status == "online",
                    AgentHost.last_heartbeat < timeout_threshold,
                )
                .all()
            )

            for host in hosts:
                host.status = "offline"
                host.updated_at = datetime.now()

            if hosts:
                db.commit()
                print(f"✅ 更新了 {len(hosts)} 个离线 Agent 主机")
        except Exception as e:
            db.rollback()
            print(f"⚠️ 检查离线主机失败: {e}")
        finally:
            db.close()

    def check_portainer_hosts_status(self):
        """
        定期检查 Portainer 主机状态
        使用重试机制，避免网络波动导致的误判
        """
        db = get_db_session()
        try:
            # 只读取基础字段，避免 scoped_session 在嵌套调用中关闭后出现 detached instance
            portainer_hosts = (
                db.query(AgentHost.host_id, AgentHost.name)
                .filter(AgentHost.host_type == "portainer")
                .all()
            )

            for host_id, host_name in portainer_hosts:
                try:
                    # 更新状态（内部有重试机制）
                    self.update_portainer_host_status(
                        host_id, retry_count=2
                    )  # 定期检测使用较少重试次数
                except Exception as e:
                    logger.warning(f"检查 Portainer 主机 {host_name} 状态失败: {e}")
        finally:
            db.close()

    def approve_pending_host(
        self, agent_token: str, name: str, description: str = ""
    ) -> Dict:
        """
        批准待加入主机，正式加入系统

        Args:
            agent_token: Agent唯一标识
            name: 主机名称
            description: 主机描述

        Returns:
            创建的主机信息字典，包含websocket信息用于后续处理

        Raises:
            ValueError: 如果待加入主机不存在或名称已存在
        """
        from backend.pending_host_manager import pending_host_manager

        with self._lock:
            # 获取待加入主机信息
            pending_host = pending_host_manager.get_pending_host(agent_token)
            if not pending_host:
                raise ValueError(
                    f"待加入主机不存在: agent_token={agent_token[:16] if agent_token else 'None'}..."
                )

            # 获取WebSocket连接（但不在这里处理，返回给调用者）
            websocket = pending_host_manager.get_pending_connection(agent_token)
            if not websocket:
                raise ValueError(
                    f"待加入主机的WebSocket连接不存在: agent_token={agent_token[:16] if agent_token else 'None'}..."
                )

            # 检查名称是否已存在
            db = get_db_session()
            try:
                existing = db.query(AgentHost).filter(AgentHost.name == name).first()
                if existing:
                    raise ValueError(f"主机名称 '{name}' 已存在")

                # 检查唯一标识是否已被使用
                if agent_token:
                    existing_by_unique_id = (
                        db.query(AgentHost)
                        .filter(AgentHost.agent_unique_id == agent_token)
                        .first()
                    )
                    if existing_by_unique_id:
                        raise ValueError(f"唯一标识 '{agent_token[:16]}...' 已被使用")

                # 创建正式主机记录
                host_id = str(uuid.uuid4())
                host_info = pending_host.get("host_info", {})
                docker_info = pending_host.get("docker_info", {})

                # 生成token（用于向后兼容）
                token = self._generate_token()
                while db.query(AgentHost).filter(AgentHost.token == token).first():
                    token = self._generate_token()

                host_obj = AgentHost(
                    host_id=host_id,
                    name=name,
                    host_type="agent",
                    token=token,  # 生成新的token用于向后兼容
                    agent_unique_id=agent_token,  # 使用唯一标识
                    status="online",
                    host_info=host_info,
                    docker_info=docker_info,
                    description=description,
                )

                db.add(host_obj)
                db.commit()

                # 从待加入列表中移除（但保留websocket引用，由调用者处理）
                pending_host_manager.remove_pending_host(agent_token)

                print(
                    f"✅ 待加入主机已批准: agent_token={agent_token[:16] if agent_token else 'None'}... -> host_id={host_id}, name={name}"
                )

                host_dict = self._to_dict(host_obj)
                # 在返回的字典中添加websocket引用，供调用者使用
                # 注意：这里不能直接序列化websocket，所以返回一个标记
                host_dict["_websocket_available"] = True
                return host_dict
            except Exception as e:
                db.rollback()
                raise
            finally:
                db.close()
