# backend/portainer_client.py
"""
Portainer API 客户端
用于连接 Portainer 和 Portainer Agent，执行部署操作
"""
import copy
from backend import deployment_health as health
import base64
import re
import requests
import logging
import time
import json
from typing import Dict, Any, Optional, List, Tuple
import yaml

logger = logging.getLogger(__name__)


class PortainerClient:
    """Portainer API 客户端"""

    @staticmethod
    def _normalize_api_url(url: str) -> str:
        base = url.rstrip("/")
        if not base.endswith("/api"):
            if base.endswith("/"):
                base = f"{base}api"
            else:
                base = f"{base}/api"
        return base

    @classmethod
    def from_host_credentials(
        cls,
        url: str,
        endpoint_id: int,
        *,
        api_key: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        relay_agent_id: Optional[str] = None,
        auth_mode: Optional[str] = None,
    ) -> "PortainerClient":
        """根据认证模式创建客户端。"""
        mode = auth_mode or ("password" if username and password else "apiKey")
        if mode == "password":
            if not username or not password:
                raise ValueError("账号密码模式需要提供 username 和 password")
            return cls(url, "", endpoint_id, username=username, password=password, relay_agent_id=relay_agent_id)
        if not api_key:
            raise ValueError("API Key 模式需要提供 api_key")
        return cls(url, api_key, endpoint_id, relay_agent_id=relay_agent_id)

    @classmethod
    def login_with_password(cls, url: str, username: str, password: str, session=None) -> str:
        """使用用户名密码登录 Portainer，返回 JWT。"""
        api_url = cls._normalize_api_url(url)
        auth_url = f"{api_url}/auth"
        try:
            response = (session or requests).post(
                auth_url,
                json={"Username": username, "Password": password},
                headers={"Content-Type": "application/json"},
                timeout=20,
            )
            if not response.ok:
                try:
                    err = response.json()
                    msg = err.get("message", err.get("details", response.text))
                except Exception:
                    msg = response.text
                raise Exception(f"登录失败 ({response.status_code}): {msg}")
            data = response.json()
            jwt = data.get("jwt") or data.get("Jwt")
            if not jwt:
                raise Exception("登录响应中未包含 JWT")
            return jwt
        except requests.exceptions.Timeout:
            raise Exception("连接超时，请检查 Portainer URL 是否正确")
        except requests.exceptions.ConnectionError as e:
            raise Exception(f"无法连接到 Portainer 服务器: {str(e)}")
        except requests.exceptions.RequestException as e:
            raise Exception(f"登录请求失败: {str(e)}")

    def __init__(
        self,
        url: str,
        api_key: str,
        endpoint_id: int,
        *,
        username: Optional[str] = None,
        password: Optional[str] = None,
        relay_agent_id: Optional[str] = None,
    ):
        """
        初始化 Portainer 客户端

        Args:
            url: Portainer API URL（如：http://portainer.example.com:9000）
            api_key: Portainer API Key 或 JWT
            endpoint_id: Portainer Endpoint ID
            username: 账号密码模式用户名（与 password 同时传入时自动登录）
            password: 账号密码模式密码
        """
        self.url = self._normalize_api_url(url)
        self.endpoint_id = endpoint_id
        from backend.agent_control import portainer_session
        self.session = portainer_session(relay_agent_id, url)
        self.session.headers.update({"Content-Type": "application/json"})

        if username and password:
            self.api_key = self.login_with_password(url, username, password, self.session)
            logger.info(
                f"PortainerClient 初始化(账号密码): URL={self.url}, EndpointID={endpoint_id}"
            )
        else:
            self.api_key = api_key or ""
            logger.info(
                f"PortainerClient 初始化: URL={self.url}, EndpointID={endpoint_id}"
            )

    def _build_auth_headers(self, force_mode: Optional[str] = None) -> Dict[str, str]:
        """根据凭据格式构建鉴权头。"""
        auth_headers: Dict[str, str] = {}
        mode = force_mode
        if not mode:
            if self.api_key.startswith(("ptc_", "ptr_")):
                mode = "x_api_key"
            elif self.api_key.count(".") == 2:
                mode = "bearer"
            else:
                mode = "x_api_key"

        if mode == "bearer":
            auth_headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            auth_headers["X-API-Key"] = self.api_key
        return auth_headers
    
    def _request(self, method: str, endpoint: str, **kwargs) -> Dict[str, Any]:
        """
        发送请求到 Portainer API
        
        Args:
            method: HTTP 方法
            endpoint: API 端点
            **kwargs: 其他请求参数
        
        Returns:
            响应数据
        """
        url = f"{self.url}{endpoint}"
        try:
            # 设置默认超时时间（20秒）
            if 'timeout' not in kwargs:
                kwargs['timeout'] = 20
            logger.debug(f"Portainer API 请求: {method} {url}")
            request_headers = kwargs.pop("headers", {})
            headers = {
                **self._build_auth_headers(),
                **request_headers,
            }
            response = self.session.request(method, url, headers=headers, **kwargs)
            if (
                response.status_code == 401
                and self.api_key
                and self.api_key.count(".") == 2
            ):
                alt_headers = {
                    **self._build_auth_headers(force_mode="x_api_key"),
                    **request_headers,
                }
                response = self.session.request(
                    method, url, headers=alt_headers, **kwargs
                )
            
            # 记录响应状态
            logger.debug(f"Portainer API 响应状态: {response.status_code}")
            
            # 如果状态码不是 2xx，尝试获取错误信息
            if not response.ok:
                try:
                    error_data = response.json()
                    error_msg = error_data.get('message', error_data.get('details', response.text))
                    logger.error(f"Portainer API 错误响应: {response.status_code} - {error_msg}")
                    raise Exception(f"API 错误 ({response.status_code}): {error_msg}")
                except:
                    logger.error(f"Portainer API 错误响应: {response.status_code} - {response.text}")
                    raise Exception(f"API 错误 ({response.status_code}): {response.text}")
            
            response.raise_for_status()
            if response.content:
                return response.json()
            return {}
        except requests.exceptions.Timeout:
            logger.error(f"Portainer API 请求超时: {url}")
            raise Exception("连接超时，请检查 Portainer URL 是否正确")
        except requests.exceptions.ConnectionError as e:
            logger.error(f"Portainer API 连接失败: {e}")
            error_str = str(e)
            # 提供更友好的错误信息
            if "Connection reset" in error_str or "Connection aborted" in error_str:
                raise Exception("连接被重置，可能是 Portainer 服务器不稳定或网络问题，请稍后重试")
            elif "Name or service not known" in error_str:
                raise Exception("无法解析 Portainer 服务器地址，请检查 URL 是否正确")
            elif "Connection refused" in error_str:
                raise Exception("连接被拒绝，请检查 Portainer 服务器是否运行以及端口是否正确")
            else:
                raise Exception(f"无法连接到 Portainer 服务器: {error_str}")
        except requests.exceptions.HTTPError as e:
            logger.error(f"Portainer API HTTP 错误: {e}")
            if e.response is not None:
                try:
                    error_data = e.response.json()
                    error_msg = error_data.get('message', error_data.get('details', str(e)))
                    raise Exception(f"HTTP 错误 ({e.response.status_code}): {error_msg}")
                except:
                    raise Exception(f"HTTP 错误 ({e.response.status_code}): {e.response.text}")
            raise Exception(f"HTTP 错误: {str(e)}")
        except requests.exceptions.RequestException as e:
            logger.error(f"Portainer API 请求失败: {e}")
            raise Exception(f"请求失败: {str(e)}")
    
    def test_connection(self) -> Dict[str, Any]:
        """
        测试连接
        
        Returns:
            连接测试结果
        """
        try:
            logger.info(f"开始测试 Portainer 连接: URL={self.url}, EndpointID={self.endpoint_id}")
            
            # 首先测试 API 是否可访问（尝试获取状态）
            try:
                status = self._request('GET', '/status', timeout=5)
                logger.info(f"Portainer 状态检查成功: {status}")
            except Exception as status_e:
                logger.warning(f"状态检查失败（可能正常）: {status_e}")
                # 继续尝试获取 endpoint
            
            # 先获取所有 endpoints，以便提供更好的错误提示
            try:
                all_endpoints = self._request('GET', '/endpoints', timeout=5)
                available_ids = [ep.get('Id') for ep in all_endpoints]
                logger.info(f"找到 {len(all_endpoints)} 个 endpoints: {available_ids}")
                
                # 检查指定的 endpoint_id 是否存在
                if self.endpoint_id not in available_ids:
                    endpoint_names = {ep.get('Id'): ep.get('Name') for ep in all_endpoints}
                    return {
                        "success": False,
                        "message": f"Endpoint ID {self.endpoint_id} 不存在。可用的 Endpoint IDs: {', '.join(map(str, available_ids))}",
                        "available_endpoints": [
                            {"id": ep.get('Id'), "name": ep.get('Name')} 
                            for ep in all_endpoints
                        ]
                    }
            except Exception as list_e:
                logger.warning(f"获取 endpoints 列表失败: {list_e}")
                # 继续尝试直接获取指定的 endpoint
            
            # 获取 endpoint 信息（设置5秒超时）
            endpoint = self._request('GET', f'/endpoints/{self.endpoint_id}', timeout=5)
            logger.info(f"Endpoint 信息获取成功: {endpoint.get('Name', 'Unknown')}")
            
            return {
                "success": True,
                "message": "连接成功",
                "endpoint": endpoint
            }
        except Exception as e:
            error_msg = str(e)
            logger.error(f"Portainer 连接测试失败: {error_msg}")
            
            # 尝试更详细的错误信息
            if hasattr(e, 'response') and e.response is not None:
                try:
                    error_detail = e.response.json()
                    error_msg = error_detail.get('message', error_detail.get('details', error_msg))
                except:
                    error_msg = e.response.text or error_msg
            
            if "timeout" in error_msg.lower() or "timed out" in error_msg.lower():
                return {
                    "success": False,
                    "message": "连接超时，请检查 Portainer URL 是否正确且可访问"
                }
            elif "connection" in error_msg.lower() or "refused" in error_msg.lower():
                return {
                    "success": False,
                    "message": f"无法连接到 Portainer 服务器: {error_msg}"
                }
            elif "401" in error_msg or "unauthorized" in error_msg.lower():
                return {
                    "success": False,
                    "message": "API Key 无效或已过期，请检查 Portainer API Key"
                }
            elif "404" in error_msg or "not found" in error_msg.lower():
                # 尝试获取可用的 endpoints
                try:
                    all_endpoints = self._request('GET', '/endpoints', timeout=3)
                    available_ids = [ep.get('Id') for ep in all_endpoints]
                    endpoint_names = {ep.get('Id'): ep.get('Name') for ep in all_endpoints}
                    return {
                        "success": False,
                        "message": f"Endpoint ID {self.endpoint_id} 不存在。可用的 Endpoint IDs: {', '.join(map(str, available_ids))}",
                        "available_endpoints": [
                            {"id": ep.get('Id'), "name": ep.get('Name')} 
                            for ep in all_endpoints
                        ]
                    }
                except:
                    return {
                        "success": False,
                        "message": f"Endpoint ID {self.endpoint_id} 不存在，请检查 Endpoint ID"
                    }
            else:
                return {
                    "success": False,
                    "message": f"连接失败: {error_msg}"
                }
    
    def get_endpoint_info(self) -> Dict[str, Any]:
        """
        获取 Endpoint 信息
        
        Returns:
            Endpoint 信息
        """
        return self._request('GET', f'/endpoints/{self.endpoint_id}')
    
    def get_docker_info(self) -> Dict[str, Any]:
        """
        获取 Docker 信息
        
        Returns:
            Docker 信息
        """
        return self._request('GET', f'/endpoints/{self.endpoint_id}/docker/info')
    
    def deploy_container(
        self,
        name: str,
        image: str,
        command: Optional[str] = None,
        ports: Optional[List[str]] = None,
        env: Optional[List[str]] = None,
        volumes: Optional[List[str]] = None,
        restart_policy: str = "always"
    ) -> Dict[str, Any]:
        """
        部署容器（Portainer 模式下转换为单容器 Stack）
        
        Args:
            name: 容器名称
            image: 镜像名称
            command: 命令（docker run 的参数，不包含 docker run）
            ports: 端口映射列表（如：["8000:8000"]）
            env: 环境变量列表（如：["KEY=value"]）
            volumes: 卷映射列表（如：["/host:/container"]）
            restart_policy: 重启策略
        
        Returns:
            部署结果
        """
        return self.deploy_container_as_stack(
            container_name=name,
            image=image,
            command=command,
            ports=ports,
            env=env,
            volumes=volumes,
            restart_policy=restart_policy,
        )

    def _split_env_pairs(self, env: Optional[List[str]]) -> List[Dict[str, str]]:
        if not env:
            return []
        result = []
        for item in env:
            if "=" in item:
                key, value = item.split("=", 1)
                result.append({"name": key, "value": value})
        return result

    @staticmethod
    def _split_image_ref_for_pull(image: str) -> Tuple[str, str]:
        ref = (image or "").strip()
        if not ref:
            raise ValueError("image ref is empty")
        if "@sha256:" in ref:
            raise ValueError("digest-pinned image refs are not pulled by tag")
        last_slash = ref.rfind("/")
        last_colon = ref.rfind(":")
        if last_colon > last_slash:
            return ref[:last_colon], ref[last_colon + 1 :]
        return ref, "latest"

    def pull_image(self, image: str) -> Dict[str, Any]:
        """Pull an image tag through Portainer's Docker proxy."""
        repository, tag = self._split_image_ref_for_pull(image)
        url = f"{self.url}/endpoints/{self.endpoint_id}/docker/images/create"
        headers = self._build_auth_headers()
        registry_id = self.resolve_registry_id_for_image(image)
        if registry_id is not None:
            headers["X-Registry-Auth"] = base64.b64encode(
                json.dumps({"registryId": registry_id}).encode("utf-8")
            ).decode("utf-8")
        try:
            response = self.session.post(
                url,
                headers=headers,
                params={"fromImage": repository, "tag": tag},
                timeout=300,
            )
            if (
                response.status_code == 401
                and self.api_key
                and self.api_key.count(".") == 2
            ):
                response = self.session.post(
                    url,
                    headers=self._build_auth_headers(force_mode="x_api_key"),
                    params={"fromImage": repository, "tag": tag},
                    timeout=300,
                )
            if not response.ok:
                raise Exception(f"API 错误 ({response.status_code}): {response.text}")

            errors: List[str] = []
            statuses: List[str] = []
            for line in response.text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if item.get("error"):
                    errors.append(str(item.get("error")))
                elif item.get("errorDetail"):
                    errors.append(str(item.get("errorDetail")))
                elif item.get("status"):
                    statuses.append(str(item.get("status")))
            if errors:
                raise Exception("; ".join(errors))
            return {
                "success": True,
                "image": image,
                "repository": repository,
                "tag": tag,
                "registry_id": registry_id,
                "status_count": len(statuses),
                "last_status": statuses[-1] if statuses else "",
            }
        except requests.exceptions.Timeout:
            raise Exception(f"拉取镜像超时: {image}")
        except requests.exceptions.RequestException as exc:
            raise Exception(f"拉取镜像失败: {image}: {exc}")

    def resolve_registry_id_for_image(self, image: str) -> Optional[int]:
        """Find a Portainer registry id that matches the image registry host."""
        ref = (image or "").strip()
        if "/" not in ref:
            return None
        registry_host = ref.split("/", 1)[0]
        if "." not in registry_host and ":" not in registry_host and registry_host != "localhost":
            return None
        try:
            registries = self._request(
                "GET", f"/endpoints/{self.endpoint_id}/registries"
            )
        except Exception:
            try:
                registries = self._request("GET", "/registries")
            except Exception as exc:
                logger.info("Unable to resolve Portainer registry for %s: %s", image, exc)
                return None
        for registry in registries or []:
            registry_url = str(
                registry.get("URL") or registry.get("BaseURL") or registry.get("Name") or ""
            ).strip()
            registry_url = re.sub(r"^https?://", "", registry_url).rstrip("/")
            if registry_url == registry_host:
                try:
                    return int(registry.get("Id"))
                except (TypeError, ValueError):
                    return None
        return None

    def pull_images(self, image_refs: List[Dict[str, str]]) -> Dict[str, Any]:
        pulled: List[Dict[str, Any]] = []
        failed: List[Dict[str, str]] = []
        seen = set()
        for item in image_refs:
            image = item.get("image")
            if not image or image in seen:
                continue
            seen.add(image)
            try:
                pulled.append(self.pull_image(image))
            except Exception as exc:
                failed.append({"image": image, "error": str(exc)})
        return {
            "success": not failed,
            "checked": bool(seen),
            "pulled": pulled,
            "failed": failed,
        }

    def list_stacks(self) -> List[Dict[str, Any]]:
        return self._request("GET", "/stacks", params={"endpointId": self.endpoint_id})

    def get_stack(self, stack_id: int) -> Dict[str, Any]:
        return self._request(
            "GET", f"/stacks/{stack_id}", params={"endpointId": self.endpoint_id}
        )

    def get_stack_by_name(self, stack_name: str) -> Optional[Dict[str, Any]]:
        stacks = self.list_stacks()
        for stack in stacks:
            if (
                stack.get("Name") == stack_name
                and int(stack.get("EndpointId", stack.get("EndpointID", 0)))
                == int(self.endpoint_id)
            ):
                return stack
        return None

    def remove_stack(
        self,
        *,
        stack_id: Optional[int] = None,
        stack_name: Optional[str] = None,
        wait: bool = True,
        timeout: int = 60,
        interval: float = 2.0,
    ) -> Dict[str, Any]:
        """Delete a Portainer stack by id or name, then wait for removal."""
        if stack_id is None and not stack_name:
            raise ValueError("remove_stack requires stack_id or stack_name")

        stack: Optional[Dict[str, Any]] = None
        resolved_id = stack_id
        resolved_name = stack_name

        if resolved_id is not None:
            try:
                stack = self.get_stack(int(resolved_id))
                resolved_name = resolved_name or stack.get("Name")
            except Exception as exc:
                if not stack_name:
                    raise
                logger.warning(
                    "Failed to read stack by id=%s, falling back to name=%s: %s",
                    resolved_id,
                    stack_name,
                    exc,
                )

        if stack is None and stack_name:
            stack = self.get_stack_by_name(stack_name)
            if stack:
                resolved_id = stack.get("Id")
                resolved_name = stack.get("Name") or stack_name

        if resolved_id is None:
            return {
                "success": True,
                "message": f"Stack not found: {stack_name}",
                "stack_id": None,
                "stack_name": stack_name,
                "deleted": False,
            }

        self._request(
            "DELETE",
            f"/stacks/{int(resolved_id)}",
            params={"endpointId": self.endpoint_id},
            timeout=30,
        )

        if wait:
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    if resolved_name:
                        still_exists = self.get_stack_by_name(str(resolved_name))
                    else:
                        still_exists = self.get_stack(int(resolved_id))
                except Exception:
                    still_exists = None
                if not still_exists:
                    break
                time.sleep(interval)
            else:
                raise TimeoutError(
                    f"Timed out waiting for Stack deletion: {resolved_name or resolved_id}"
                )

        return {
            "success": True,
            "message": f"Stack deleted: {resolved_name or resolved_id}",
            "stack_id": int(resolved_id),
            "stack_name": resolved_name,
            "deleted": True,
        }

    @staticmethod
    def _image_uses_mutable_tag(image: Any) -> bool:
        if not isinstance(image, str) or not image.strip():
            return False
        ref = image.strip()
        if "@sha256:" in ref:
            return False
        return True

    @classmethod
    def extract_mutable_compose_images(
        cls, compose_content: str
    ) -> List[Dict[str, str]]:
        """Return service image refs that should be re-pulled for mutable tag deploys."""
        try:
            compose = yaml.safe_load(compose_content) or {}
        except Exception as exc:
            logger.warning("Failed to parse compose content for image extraction: %s", exc)
            return []

        services = compose.get("services") if isinstance(compose, dict) else None
        if not isinstance(services, dict):
            return []

        image_refs: List[Dict[str, str]] = []
        for service_name, service in services.items():
            if not isinstance(service, dict):
                continue
            image = service.get("image")
            if not cls._image_uses_mutable_tag(image):
                continue
            image_refs.append(
                {
                    "service": str(service_name),
                    "image": str(image).strip(),
                }
            )
        return image_refs

    @classmethod
    def strip_deploy_revision(
        cls, compose_content: str
    ) -> Tuple[str, bool, int]:
        """Remove legacy app2docker deploy revision labels from compose content."""
        try:
            compose = yaml.safe_load(compose_content) or {}
        except Exception as exc:
            logger.warning("Failed to parse compose content for revision cleanup: %s", exc)
            return compose_content, False, 0

        services = compose.get("services") if isinstance(compose, dict) else None
        if not isinstance(services, dict):
            return compose_content, False, 0

        removed = False
        service_count = 0
        label_key = "app2docker.deploy.revision"
        for service in services.values():
            if not isinstance(service, dict):
                continue
            service_removed = False
            deploy = service.get("deploy")
            if isinstance(deploy, dict):
                service_removed = cls._remove_compose_label_mapping(
                    deploy, "labels", label_key
                ) or service_removed
            service_removed = cls._remove_compose_label_mapping(
                service, "labels", label_key
            ) or service_removed
            if service_removed:
                removed = True
                service_count += 1

        if not removed:
            return compose_content, False, 0
        return yaml.safe_dump(compose, allow_unicode=True, sort_keys=False), True, service_count

    def update_stack(
        self,
        stack_id: int,
        compose_content: str,
        env: Optional[List[str]] = None,
        stack_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        # 读取更新前的 Stack 文件，便于判断“调用成功但内容未变化”的情况
        before_content = ""
        try:
            stack_file = self._request(
                "GET",
                f"/stacks/{stack_id}/file",
                params={"endpointId": self.endpoint_id},
            )
            before_content = stack_file.get("StackFileContent", "") or ""
        except Exception as read_err:
            logger.warning("读取更新前 Stack 文件失败 (stack_id=%s): %s", stack_id, read_err)

        image_refs = self.extract_mutable_compose_images(compose_content)
        pull_result = self.pull_images(image_refs)
        payload = {
            "StackFileContent": compose_content,
            "Env": self._split_env_pairs(env),
            "Prune": False,
            # 即使镜像 tag 不变（如 latest），也尝试拉取新镜像，避免“更新成功但运行态未变化”。
            "RepullImageAndRedeploy": True,
            "PullImage": True,
        }
        self._request(
            "PUT",
            f"/stacks/{stack_id}",
            timeout=120,
            params={"endpointId": self.endpoint_id},
            json=payload,
        )

        changed = (before_content or "").strip() != (compose_content or "").strip()
        if changed:
            message = "Stack 更新成功（Compose 内容已变更）"
        else:
            message = "Stack 更新成功（Compose 内容未变化，可能仅执行了重部署/拉镜像）"
            logger.info(
                "Stack 更新调用成功但 Compose 内容未变化: stack_id=%s, endpoint_id=%s",
                stack_id,
                self.endpoint_id,
            )

        force_update_result = None
        if stack_name:
            force_update_result = self.force_update_stack_workloads(
                stack_id, stack_name, payload, image_refs
            )
            if force_update_result.get("checked") and not force_update_result.get("success"):
                message = f"{message}；但工作负载强制更新失败: {force_update_result.get('message')}"
        if pull_result.get("checked") and not pull_result.get("success"):
            message = f"{message}；但镜像显式拉取失败"
        return {
            "success": not (
                (
                    force_update_result
                    and force_update_result.get("checked")
                    and not force_update_result.get("success")
                )
                or (
                    pull_result
                    and pull_result.get("checked")
                    and not pull_result.get("success")
                )
            ),
            "message": message,
            "stack_id": stack_id,
            "stack_name": stack_name,
            "compose_changed": changed,
            "pull_image": True,
            "repull_image_and_redeploy": True,
            "compose_images": image_refs,
            "explicit_pull": pull_result,
            "force_update": force_update_result,
        }

    def deploy_container_as_stack(
        self,
        container_name: str,
        image: str,
        command: Optional[str] = None,
        ports: Optional[List[str]] = None,
        env: Optional[List[str]] = None,
        volumes: Optional[List[str]] = None,
        restart_policy: str = "always",
    ) -> Dict[str, Any]:
        service: Dict[str, Any] = {"image": image, "restart": restart_policy}
        if ports:
            service["ports"] = ports
        if env:
            service["environment"] = env
        if volumes:
            service["volumes"] = volumes
        if command:
            service["command"] = command

        compose = {
            "version": "3.8",
            "services": {container_name: service},
        }
        compose_content = yaml.safe_dump(compose, allow_unicode=True, sort_keys=False)
        return self.deploy_stack(container_name, compose_content, env=env)
    
    def swarm_manager_id(self) -> str:
        swarm = self.get_docker_info().get("Swarm") or {}
        cluster_id = (swarm.get("Cluster") or {}).get("ID")
        if not cluster_id or not swarm.get("ControlAvailable"):
            raise ValueError("Portainer 目标不是 Swarm 管理节点")
        return cluster_id

    def deploy_stack(
        self,
        name: str,
        compose_content: str,
        command: str = "up -d",
        env: Optional[List[str]] = None,
        revision: Optional[str] = None,
        swarm_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        部署 Compose 或 Swarm Stack
        
        Args:
            name: Stack 名称
            compose_content: docker-compose.yml 内容
            command: docker-compose 命令（默认：up -d）
        
        Returns:
            部署结果
        """
        try:
            compose_content, revision_removed, revision_service_count = (
                self.strip_deploy_revision(compose_content)
            )
            existing_stack = self.get_stack_by_name(name)
            if existing_stack:
                if swarm_id and existing_stack.get("Type") != 1:
                    return health.result("同名 Stack 不是 Swarm 类型，已停止更新")
                stack_id = existing_stack["Id"]
                result = self.update_stack(
                    stack_id,
                    compose_content,
                    env=env,
                    stack_name=existing_stack.get("Name") or name,
                )
                result.update(
                    {
                        "revision_injected": False,
                        "revision_removed": revision_removed,
                        "revision_service_count": revision_service_count,
                    }
                )
                return result
            else:
                payload = {
                    "Name": name,
                    "StackFileContent": compose_content,
                    "Env": self._split_env_pairs(env),
                }
                if swarm_id:
                    response = self._request(
                        "POST", "/stacks/create/swarm/string",
                        params={"endpointId": self.endpoint_id},
                        json={**payload, "SwarmID": swarm_id, "FromAppTemplate": False},
                        timeout=120,
                    )
                    if response.get("Type") != 1 or not response.get("Id"):
                        return health.result("Portainer 未返回有效 Swarm Stack", checked=False)
                    return dict(success=True, stack_id=response["Id"], stack_name=name,
                                message="Swarm Stack 部署成功")
                try:
                    create_response = self._request(
                        "POST",
                        "/stacks",
                        timeout=120,
                        params={
                            "endpointId": self.endpoint_id,
                            "type": 2,
                            "method": "string",
                        },
                        json=payload,
                    )
                except Exception as create_err:
                    err_msg = str(create_err)
                    # 某些 Portainer 版本 /api/stacks 创建会返回 405，回退到 standalone 端点。
                    if "405" in err_msg:
                        logger.warning(
                            "创建 Stack 走 /stacks 失败，尝试 standalone 回退: %s",
                            err_msg,
                        )
                        fallback_payload = {
                            **payload,
                            "FromAppTemplate": False,
                        }
                        try:
                            create_response = self._request(
                                "POST",
                                "/stacks/create/standalone/string",
                                timeout=120,
                                params={"endpointId": self.endpoint_id},
                                json=fallback_payload,
                            )
                        except Exception:
                            # 部分环境会返回 500 但实际已创建，二次查询确认。
                            created = self.get_stack_by_name(name)
                            if created and self.stack_content_matches(created["Id"], compose_content):
                                create_response = {"Id": created.get("Id")}
                            else:
                                raise
                    else:
                        raise
                return {
                    "success": True,
                    "message": "Stack 部署成功",
                    "stack_id": create_response.get("Id"),
                    "stack_name": name,
                    "compose_changed": True,
                    "pull_image": None,
                    "revision_injected": False,
                    "revision_removed": revision_removed,
                    "revision_service_count": revision_service_count,
                }
        
        except Exception as e:
            logger.exception("Portainer Stack 部署失败")
            return {
                "success": False,
                "message": f"部署失败: {str(e)}"
            }
    
    @staticmethod
    def _set_compose_label_mapping(
        target: Dict[str, Any], field: str, label_key: str, label_value: str
    ) -> None:
        labels = target.get(field)
        if labels is None:
            target[field] = {label_key: label_value}
        elif isinstance(labels, dict):
            labels[label_key] = label_value
        elif isinstance(labels, list):
            prefix = f"{label_key}="
            labels[:] = [item for item in labels if not str(item).startswith(prefix)]
            labels.append(f"{prefix}{label_value}")
        else:
            target[field] = {label_key: label_value}

    @staticmethod
    def _remove_compose_label_mapping(
        target: Dict[str, Any], field: str, label_key: str
    ) -> bool:
        labels = target.get(field)
        if labels is None:
            return False
        if isinstance(labels, dict):
            if label_key in labels:
                labels.pop(label_key, None)
                if not labels:
                    target.pop(field, None)
                return True
            return False
        if isinstance(labels, list):
            prefix = f"{label_key}="
            next_labels = [
                item for item in labels if not str(item).startswith(prefix)
            ]
            if len(next_labels) != len(labels):
                if next_labels:
                    target[field] = next_labels
                else:
                    target.pop(field, None)
                return True
        return False

    @staticmethod
    def _compose_project_name_candidates(stack_name: str) -> List[str]:
        raw = (stack_name or "").strip()
        if not raw:
            return []
        candidates: List[str] = []
        seen = set()

        def add(name: str) -> None:
            name = (name or "").strip()
            if name and name not in seen:
                seen.add(name)
                candidates.append(name)

        add(raw)
        add(raw.lower())
        normalized = re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")
        add(normalized)
        add(re.sub(r"[^a-z0-9]+", "", raw.lower()))
        return candidates

    def get_swarm_stack_services(self, stack_name: str) -> List[Dict[str, Any]]:
        filters = {"label": [f"com.docker.stack.namespace={stack_name}"]}
        return self._request(
            "GET",
            f"/endpoints/{self.endpoint_id}/docker/services",
            params={"filters": json.dumps(filters), "status": "true"},
        )

    def force_update_stack_workloads(
        self,
        stack_id: int,
        stack_name: str,
        stack_payload: Dict[str, Any],
        image_refs: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """Force update Swarm services or standalone Compose containers for a Stack."""
        swarm_result = self.force_update_swarm_stack_services(stack_name, image_refs)
        if swarm_result.get("checked"):
            return swarm_result
        compose_result = self.refresh_compose_stack_containers(
            stack_id, stack_name, stack_payload, image_refs
        )
        if compose_result.get("checked"):
            return compose_result
        return swarm_result

    @staticmethod
    def _service_version_index(service: Dict[str, Any]) -> Optional[int]:
        version = service.get("Version") or {}
        index = version.get("Index")
        try:
            return int(index)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _compose_service_name_from_swarm_service(
        service: Dict[str, Any], stack_name: str
    ) -> str:
        spec = service.get("Spec") or {}
        service_name = str(spec.get("Name") or "")
        prefix = f"{stack_name}_"
        if service_name.startswith(prefix):
            return service_name[len(prefix) :]
        return service_name

    @classmethod
    def _desired_image_for_swarm_service(
        cls,
        service: Dict[str, Any],
        stack_name: str,
        image_by_service: Dict[str, str],
    ) -> Optional[str]:
        if not image_by_service:
            return None
        spec = service.get("Spec") or {}
        service_name = str(spec.get("Name") or "")
        candidates = [
            service_name,
            cls._compose_service_name_from_swarm_service(service, stack_name),
        ]
        for candidate in candidates:
            if candidate in image_by_service:
                return image_by_service[candidate]
        for compose_service, image in image_by_service.items():
            if service_name.endswith(f"_{compose_service}"):
                return image
        if len(image_by_service) == 1:
            return next(iter(image_by_service.values()))
        return None

    def update_swarm_service_spec(
        self, service: Dict[str, Any], desired_image: Optional[str] = None
    ) -> Dict[str, Any]:
        """Update a Swarm service spec, optionally resetting Image from digest to tag."""
        service_id = service.get("ID") or service.get("Id")
        version_index = self._service_version_index(service)
        spec = copy.deepcopy(service.get("Spec") or {})
        if not service_id:
            raise ValueError("Service ID is missing")
        if version_index is None:
            raise ValueError(f"Service version is missing: {service_id}")
        if not spec:
            raise ValueError(f"Service spec is missing: {service_id}")

        task_template = spec.setdefault("TaskTemplate", {})
        if not isinstance(task_template, dict):
            task_template = {}
            spec["TaskTemplate"] = task_template
        container_spec = task_template.setdefault("ContainerSpec", {})
        if not isinstance(container_spec, dict):
            container_spec = {}
            task_template["ContainerSpec"] = container_spec
        if desired_image:
            container_spec["Image"] = desired_image

        try:
            task_template["ForceUpdate"] = int(task_template.get("ForceUpdate") or 0) + 1
        except (TypeError, ValueError):
            task_template["ForceUpdate"] = 1

        return self._request(
            "POST",
            f"/endpoints/{self.endpoint_id}/docker/services/{service_id}/update",
            params={"version": version_index, "registryAuthFrom": "spec"},
            json=spec,
            timeout=60,
        )

    def force_update_swarm_stack_services(
        self,
        stack_name: str,
        image_refs: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """Force Swarm services in a stack to re-resolve images and roll tasks."""
        try:
            services = self.get_swarm_stack_services(stack_name)
        except Exception as exc:
            error_text = str(exc).lower()
            if (
                "not a swarm" in error_text
                or "swarm has not been initialized" in error_text
                or "not a swarm manager" in error_text
            ):
                return {
                    "success": True,
                    "checked": False,
                    "message": f"Endpoint is not a Swarm manager: {stack_name}",
                    "service_count": 0,
                    "updated_services": [],
                    "failed_services": [],
                }
            logger.warning("Failed to list Swarm services for %s: %s", stack_name, exc)
            return {
                "success": False,
                "checked": True,
                "message": f"Unable to list Swarm services: {exc}",
                "service_count": 0,
                "updated_services": [],
                "failed_services": [],
            }

        if not services:
            return {
                "success": True,
                "checked": False,
                "message": f"No Swarm services found for Stack: {stack_name}",
                "service_count": 0,
                "updated_services": [],
                "failed_services": [],
            }

        image_by_service = {
            item["service"]: item["image"]
            for item in (image_refs or [])
            if item.get("service") and item.get("image")
        }
        updated_services: List[Dict[str, str]] = []
        failed_services: List[Dict[str, str]] = []
        for service in services:
            service_id = service.get("ID") or service.get("Id")
            spec = service.get("Spec") or {}
            service_name = spec.get("Name") or service_id or "unknown"
            desired_image = self._desired_image_for_swarm_service(
                service, stack_name, image_by_service
            )
            if not service_id:
                failed_services.append(
                    {
                        "service": str(service_name),
                        "error": "Service ID is missing",
                    }
                )
                continue
            try:
                if desired_image:
                    self.update_swarm_service_spec(service, desired_image)
                    method = "service_update"
                else:
                    self._request(
                        "PUT",
                        f"/endpoints/{self.endpoint_id}/forceupdateservice",
                        json={"ServiceID": service_id, "PullImage": True},
                        timeout=60,
                    )
                    method = "forceupdateservice"
                updated_services.append(
                    {
                        "service": str(service_name),
                        "service_id": str(service_id),
                        "image": str(desired_image or ""),
                        "method": method,
                    }
                )
            except Exception as exc:
                logger.warning(
                    "Failed to force update Swarm service %s (%s): %s",
                    service_name,
                    service_id,
                    exc,
                )
                failed_services.append(
                    {
                        "service": str(service_name),
                        "service_id": str(service_id),
                        "error": str(exc),
                    }
                )

        success = not failed_services
        return {
            "success": success,
            "checked": True,
            "message": (
                f"Force updated {len(updated_services)} Swarm service(s)"
                if success
                else "Some Swarm services failed force update"
            ),
            "service_count": len(services),
            "updated_services": updated_services,
            "failed_services": failed_services,
        }

    def get_local_image_ids_by_ref(self, image_refs: List[str]) -> Dict[str, str]:
        if not image_refs:
            return {}
        wanted = set(image_refs)
        images = self._request("GET", f"/endpoints/{self.endpoint_id}/docker/images/json")
        found: Dict[str, str] = {}
        for image in images:
            image_id = image.get("Id")
            for tag in image.get("RepoTags") or []:
                if tag in wanted and image_id:
                    found[tag] = image_id
        return found

    def refresh_compose_stack_containers(
        self,
        stack_id: int,
        stack_name: str,
        stack_payload: Dict[str, Any],
        image_refs: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """Recreate stale standalone Compose containers when their tag now points elsewhere."""
        containers = self.get_stack_compose_containers(stack_name)
        if not containers:
            return {
                "success": True,
                "checked": False,
                "workload_kind": "compose",
                "message": f"No Compose containers found for Stack: {stack_name}",
                "container_count": 0,
                "updated_services": [],
                "failed_services": [],
            }

        image_by_service = {
            item["service"]: item["image"]
            for item in (image_refs or [])
            if item.get("service") and item.get("image")
        }
        local_image_ids = self.get_local_image_ids_by_ref(list(set(image_by_service.values())))
        stale_containers: List[Dict[str, str]] = []
        current_containers: List[Dict[str, str]] = []
        unknown_containers: List[Dict[str, str]] = []

        for container in containers:
            labels = container.get("Labels") or {}
            service_name = labels.get("com.docker.compose.service") or ""
            expected_image = image_by_service.get(service_name)
            if not expected_image and len(image_by_service) == 1:
                expected_image = next(iter(image_by_service.values()))
            container_id = container.get("Id")
            container_image_id = container.get("ImageID") or ""
            local_image_id = local_image_ids.get(expected_image or "")
            item = {
                "container": str(container_id or ""),
                "service": str(service_name or container_id or "unknown"),
                "image": str(expected_image or ""),
                "container_image_id": str(container_image_id or ""),
                "local_image_id": str(local_image_id or ""),
            }
            if not expected_image or not local_image_id:
                unknown_containers.append(item)
            elif container_image_id and container_image_id != local_image_id:
                stale_containers.append(item)
            else:
                current_containers.append(item)

        if not stale_containers:
            return {
                "success": True,
                "checked": True,
                "workload_kind": "compose",
                "message": (
                    f"Compose containers already use current local image tag(s): {stack_name}"
                ),
                "container_count": len(containers),
                "updated_services": current_containers,
                "failed_services": [],
                "unknown_services": unknown_containers,
                "recreated_containers": [],
            }

        failed_services: List[Dict[str, str]] = []
        recreated_containers: List[Dict[str, str]] = []
        for stale in stale_containers:
            container_id = stale.get("container")
            if not container_id:
                failed_services.append({**stale, "error": "Container ID is missing"})
                continue
            try:
                self._request(
                    "DELETE",
                    f"/endpoints/{self.endpoint_id}/docker/containers/{container_id}",
                    params={"force": True, "v": False},
                    timeout=30,
                )
                recreated_containers.append(stale)
            except Exception as exc:
                failed_services.append({**stale, "error": str(exc)})

        if failed_services:
            return {
                "success": False,
                "checked": True,
                "workload_kind": "compose",
                "message": "Some stale Compose containers failed removal",
                "container_count": len(containers),
                "updated_services": current_containers,
                "failed_services": failed_services,
                "unknown_services": unknown_containers,
                "recreated_containers": recreated_containers,
            }

        try:
            self._request(
                "PUT",
                f"/stacks/{stack_id}",
                params={"endpointId": self.endpoint_id},
                json=stack_payload,
            )
        except Exception as exc:
            return {
                "success": False,
                "checked": True,
                "workload_kind": "compose",
                "message": f"Removed stale Compose containers, but Stack recreate failed: {exc}",
                "container_count": len(containers),
                "updated_services": current_containers,
                "failed_services": [{**item, "error": str(exc)} for item in recreated_containers],
                "unknown_services": unknown_containers,
                "recreated_containers": recreated_containers,
            }

        return {
            "success": True,
            "checked": True,
            "workload_kind": "compose",
            "message": f"Recreated {len(recreated_containers)} stale Compose container(s)",
            "container_count": len(containers),
            "updated_services": current_containers,
            "failed_services": [],
            "unknown_services": unknown_containers,
            "recreated_containers": recreated_containers,
        }

    def get_swarm_nodes(self) -> List[Dict[str, Any]]:
        return self._request("GET", f"/endpoints/{self.endpoint_id}/docker/nodes")

    def get_swarm_service_tasks(self, service_ids: List[str]) -> List[Dict[str, Any]]:
        if not service_ids:
            return []
        filters = {"service": service_ids}
        return self._request(
            "GET",
            f"/endpoints/{self.endpoint_id}/docker/tasks",
            params={"filters": json.dumps(filters)},
        )

    @staticmethod
    def _task_has_deploy_problem(task: Dict[str, Any]) -> bool:
        status = task.get("Status") or {}
        state = str(status.get("State") or "").lower()
        desired_state = str(task.get("DesiredState") or "").lower()
        if desired_state in {"shutdown", "complete"}:
            return False
        if state in {"failed", "rejected"}:
            return True
        if state == "shutdown" and desired_state != "shutdown":
            return True
        return False

    def collect_swarm_stack_task_failures(
        self, stack_name: str, services: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        services = services if services is not None else self.get_swarm_stack_services(stack_name)
        if not services:
            return {
                "success": True,
                "checked": False,
                "message": f"No Swarm services found for Stack: {stack_name}",
                "failures": [],
            }

        service_by_id: Dict[str, Dict[str, Any]] = {}
        for service in services:
            service_id = service.get("ID") or service.get("Id")
            if service_id:
                service_by_id[str(service_id)] = service

        try:
            tasks = self.get_swarm_service_tasks(list(service_by_id.keys()))
        except Exception as exc:
            logger.warning("Failed to list Swarm tasks for %s: %s", stack_name, exc)
            return {
                "success": False,
                "checked": False,
                "message": f"Unable to list Swarm tasks: {exc}",
                "failures": [],
            }

        node_by_id: Dict[str, str] = {}
        try:
            nodes = self.get_swarm_nodes()
            for node in nodes:
                node_id = node.get("ID") or node.get("Id")
                description = node.get("Description") or {}
                hostname = description.get("Hostname") or node.get("Hostname")
                if node_id:
                    node_by_id[str(node_id)] = str(hostname or node_id)
        except Exception as exc:
            logger.warning("Failed to list Swarm nodes for %s: %s", stack_name, exc)

        failures: List[Dict[str, Any]] = []
        for task in tasks:
            if not self._task_has_deploy_problem(task):
                continue
            service_id = str(task.get("ServiceID") or "")
            service = service_by_id.get(service_id) or {}
            spec = service.get("Spec") or {}
            task_template = spec.get("TaskTemplate") or {}
            container_spec = task_template.get("ContainerSpec") or {}
            status = task.get("Status") or {}
            node_id = str(task.get("NodeID") or "")
            failures.append(
                {
                    "task_id": task.get("ID") or task.get("Id"),
                    "service": spec.get("Name") or service_id or "unknown",
                    "service_id": service_id,
                    "node_id": node_id,
                    "node": node_by_id.get(node_id, node_id or "unknown"),
                    "image": container_spec.get("Image") or "",
                    "state": status.get("State") or "",
                    "desired_state": task.get("DesiredState") or "",
                    "error": status.get("Err") or status.get("Message") or "",
                }
            )

        return {
            "running_tasks": [
                (task.get("ServiceID"), task.get("ID") or task.get("Id"))
                for task in tasks
                if task.get("DesiredState") == "running"
                and (task.get("Status") or {}).get("State") == "running"
            ],
            "success": not failures,
            "checked": True,
            "message": (
                "No failed Swarm tasks found"
                if not failures
                else f"Found {len(failures)} failed Swarm task(s)"
            ),
            "failures": failures,
        }

    def get_stack_compose_containers(self, stack_name: str) -> List[Dict[str, Any]]:
        """Portainer standalone Compose Stack 下的容器（非 Swarm service）。"""
        for project in self._compose_project_name_candidates(stack_name):
            filters = {"label": [f"com.docker.compose.project={project}"]}
            containers = self._request(
                "GET",
                f"/endpoints/{self.endpoint_id}/docker/containers/json",
                params={"all": True, "filters": json.dumps(filters)},
            )
            if not isinstance(containers, list):
                continue
            running = []
            for container in containers:
                labels = container.get("Labels") or {}
                if labels.get("com.docker.compose.oneoff", "").lower() == "true":
                    continue
                if not labels.get("com.docker.compose.config-hash"):
                    continue
                running.append(container)
            if running:
                return running
        return []

    @staticmethod
    def _compose_containers_as_workloads(
        containers: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        workloads: List[Dict[str, Any]] = []
        for container in containers:
            labels = container.get("Labels") or {}
            service_name = labels.get("com.docker.compose.service")
            if not service_name:
                names = container.get("Names") or []
                service_name = names[0].lstrip("/") if names else "unknown"
            workloads.append(
                {
                    "ID": container.get("Id"),
                    "workload_kind": "compose",
                    "Spec": {
                        "Name": service_name,
                        "Labels": labels,
                        "TaskTemplate": {
                            "ContainerSpec": {
                                "Image": container.get("Image") or ""
                            }
                        },
                    },
                }
            )
        return workloads

    def get_stack_services(self, stack_name: str) -> List[Dict[str, Any]]:
        """返回 Stack 关联工作负载：优先 Swarm service，否则 Compose 容器。"""
        stack = self.get_stack_by_name(stack_name)
        if not stack or stack.get("Status") not in (None, 1, "1", "Active", "active"):
            return []
        if stack.get("Type") == 2:
            return self._compose_containers_as_workloads(self.get_stack_compose_containers(stack_name))
        try:
            swarm_services = self.get_swarm_stack_services(stack_name)
        except Exception as exc:
            if stack.get("Type") == 1:
                raise
            logger.info(
                "Unable to list Swarm services for %s, falling back to Compose containers: %s",
                stack_name,
                exc,
            )
            swarm_services = []
        if swarm_services or stack.get("Type") == 1:
            for service in swarm_services:
                service["workload_kind"] = "swarm"
            return swarm_services
        compose_containers = self.get_stack_compose_containers(stack_name)
        return self._compose_containers_as_workloads(compose_containers)

    def stack_content_matches(self, stack_id, expected_content):
        response = self._request(
            "GET", f"/stacks/{int(stack_id)}/file", params={"endpointId": self.endpoint_id}
        )
        return yaml.safe_load(response["StackFileContent"]) == yaml.safe_load(expected_content)

    def _compose_health(self, services, expected):
        items = []
        for service in services:
            cid = service.get("ID") or ""
            if not re.fullmatch(r"[a-zA-Z0-9]+", cid):
                return health.result("无法确定 Compose 容器 ID", checked=False)
            data = self._request(
                "GET", f"/endpoints/{self.endpoint_id}/docker/containers/{cid}/json", timeout=10
            )
            if data.get("Id") != cid:
                return health.result("Compose 容器 ID 不匹配", checked=False)
            # Only keep runtime fields. Inspect also contains environment and health logs.
            items.append(dict(Id=cid, State=data.get("State"), RestartCount=data.get("RestartCount"),
                              Config={"Labels": service["Spec"]["Labels"]}))
        return health.containers_ready(items, expected)

    @staticmethod
    def _swarm_health(stack_name, services, diagnostics, expected):
        if not diagnostics.get("checked") or not diagnostics.get("success"):
            return health.result(diagnostics["message"], checked=bool(diagnostics.get("checked")))
        instances = []
        seen = set()
        for service in services:
            spec = service["Spec"]
            name = spec["Name"].removeprefix(stack_name + "_")
            if expected is not None and name not in expected:
                continue
            seen.add(name)
            update = (service.get("UpdateStatus") or {}).get("State")
            if update and update != "completed":
                return health.result(f"{name} 更新状态 {update}", pending=update == "updating")
            mode = spec.get("Mode") or {}
            desired = (mode.get("Replicated") or {}).get("Replicas", 1)
            if "Global" in mode:
                desired = (service.get("ServiceStatus") or {}).get("DesiredTasks")
                if not desired:
                    return health.result(f"{name} 无法确认全局任务数量", checked=False)
            sid = service.get("ID") or service.get("Id")
            ids = [tid for svc, tid in diagnostics["running_tasks"] if svc == sid and tid]
            if len(set(ids)) != desired or desired < (expected or {}).get(name, 0):
                return health.result(f"{name} 运行副本 {len(ids)}/{desired}", pending=True)
            instances.extend(ids)
        if not instances or set(expected or {}) - seen:
            return health.result("等待 Swarm 服务就绪", pending=True)
        return dict(health.result("Swarm 服务已就绪", success=True), instances=sorted(instances))

    def verify_stack_services(
        self,
        stack_name: str,
        expected_revision: Optional[str] = None,
        min_revision_services: int = 0,
        expected_services: Optional[Dict[str, int]] = None,
    ) -> Dict[str, Any]:
        try:
            services = self.get_stack_services(stack_name)
        except Exception as exc:
            logger.warning("Failed to verify Stack services for %s: %s", stack_name, exc)
            return {
                "success": False,
                "checked": False,
                "message": f"Unable to verify Stack services: {exc}",
            }

        if not services:
            return {
                "success": False,
                "checked": True,
                "message": (
                    f"No services/containers found for Stack: {stack_name} "
                    "(checked Swarm namespace and Compose project labels)"
                ),
                "service_count": 0,
                "pending": True,
            }

        workload_kind = services[0].get("workload_kind") or "swarm"
        images: List[str] = []
        mismatched_revision_services: List[str] = []
        matching_revision_services = 0
        for service in services:
            spec = service.get("Spec") or {}
            task_template = spec.get("TaskTemplate") or {}
            container_spec = task_template.get("ContainerSpec") or {}
            image = container_spec.get("Image")
            if image:
                images.append(image)
            if expected_revision:
                labels = spec.get("Labels") or {}
                revision = labels.get("app2docker.deploy.revision")
                if revision == expected_revision:
                    matching_revision_services += 1
                elif revision is not None:
                    mismatched_revision_services.append(
                        spec.get("Name") or service.get("ID") or "unknown"
                    )

        missing_revision_count = max(0, min_revision_services - matching_revision_services)
        task_diagnostics = None
        try:
            if workload_kind == "compose":
                runtime = self._compose_health(services, expected_services)
            else:
                task_diagnostics = self.collect_swarm_stack_task_failures(stack_name, services)
                runtime = self._swarm_health(stack_name, services, task_diagnostics, expected_services)
        except Exception:
            runtime = health.result("无法读取 Portainer 服务运行状态", checked=False)
        if runtime["success"] and (mismatched_revision_services or missing_revision_count):
            runtime = health.result("Stack 发布版本不匹配", pending=True)
        return {
            **runtime,
            "service_count": len(services),
            "workload_kind": workload_kind,
            "images": images,
            "matching_revision_services": matching_revision_services,
            "missing_revision_count": missing_revision_count,
            "mismatched_revision_services": mismatched_revision_services,
            "task_diagnostics": task_diagnostics,
        }

    def stop_container(self, container_name: str) -> Dict[str, Any]:
        """
        停止容器
        
        Args:
            container_name: 容器名称
        
        Returns:
            操作结果
        """
        try:
            # 查找容器
            containers = self._request('GET', f'/endpoints/{self.endpoint_id}/docker/containers/json', params={"all": True})
            container_id = None
            for container in containers:
                names = container.get("Names", [])
                if any(f"/{container_name}" in name for name in names):
                    container_id = container["Id"]
                    break
            
            if not container_id:
                return {
                    "success": False,
                    "message": f"容器不存在: {container_name}"
                }
            
            # 停止容器
            self._request('POST', f'/endpoints/{self.endpoint_id}/docker/containers/{container_id}/stop')
            
            return {
                "success": True,
                "message": "容器已停止"
            }
        
        except Exception as e:
            return {
                "success": False,
                "message": f"停止失败: {str(e)}"
            }
    
    def remove_container(self, container_name: str, force: bool = True) -> Dict[str, Any]:
        """
        删除容器
        
        Args:
            container_name: 容器名称
            force: 是否强制删除
        
        Returns:
            操作结果
        """
        try:
            # 查找容器
            containers = self._request('GET', f'/endpoints/{self.endpoint_id}/docker/containers/json', params={"all": True})
            container_id = None
            for container in containers:
                names = container.get("Names", [])
                if any(f"/{container_name}" in name for name in names):
                    container_id = container["Id"]
                    break
            
            if not container_id:
                return {
                    "success": False,
                    "message": f"容器不存在: {container_name}"
                }
            
            # 删除容器
            self._request('DELETE', f'/endpoints/{self.endpoint_id}/docker/containers/{container_id}', params={"force": force})
            
            return {
                "success": True,
                "message": "容器已删除"
            }
        
        except Exception as e:
            return {
                "success": False,
                "message": f"删除失败: {str(e)}"
            }
