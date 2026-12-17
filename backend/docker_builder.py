# docker_builder.py
"""
Docker 构建器抽象类和实现类
使用挂载的本机 Docker 套接字构建
参考: https://github.com/docker/build-push-action
"""
import os
import subprocess
import json
import shutil
import threading
import queue
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, Iterator, List, Union


DOCKER_SOCKET = "unix:///var/run/docker.sock"


def _docker_env() -> Dict[str, str]:
    """Keep Buildx and the SDK on the same local engine."""
    env = os.environ.copy()
    for key in ("DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH", "DOCKER_TLS", "BUILDX_BUILDER", "BUILDKIT_HOST"):
        env.pop(key, None)
    env["DOCKER_HOST"] = DOCKER_SOCKET
    return env


class DockerBuilder(ABC):
    """Docker 构建器抽象基类"""

    def __init__(self, config: Dict[str, Any]):
        """
        初始化构建器
        Args:
            config: Docker 配置字典
        """
        self.config = config
        self.client = None
        self.available = False
        self._initialize()

    @abstractmethod
    def _initialize(self):
        """初始化 Docker 客户端（由子类实现）"""
        pass

    @abstractmethod
    def ping(self) -> bool:
        """测试 Docker 连接"""
        pass

    @abstractmethod
    def build_image(self, path: str, tag: str, **kwargs) -> Iterator[Dict]:
        """
        构建 Docker 镜像
        Args:
            path: 构建上下文路径
            tag: 镜像标签
            **kwargs: 其他构建参数
        Returns:
            构建日志流
        """
        pass

    @abstractmethod
    def push_image(
        self, repository: str, tag: str = "latest", auth_config: Optional[Dict] = None
    ) -> Iterator[Dict]:
        """
        推送镜像到仓库
        Args:
            repository: 仓库名称
            tag: 镜像标签
            auth_config: 认证配置
        Returns:
            推送日志流
        """
        pass

    @abstractmethod
    def get_image(self, name: str):
        """获取镜像对象"""
        pass

    @abstractmethod
    def pull_image(
        self, repository: str, tag: str = "latest", auth_config: Optional[Dict] = None
    ) -> Iterator[Dict]:
        """
        拉取镜像
        Args:
            repository: 仓库名称
            tag: 镜像标签
            auth_config: 认证配置
        Returns:
            拉取日志流
        """
        pass

    @abstractmethod
    def export_image(self, name: str) -> Iterator[bytes]:
        """
        导出镜像为 tar 文件
        Args:
            name: 镜像名称
        Returns:
            镜像数据流
        """
        pass

    def is_available(self) -> bool:
        """检查 Docker 是否可用"""
        return self.available

    def get_connection_info(self) -> str:
        """获取连接信息（用于日志显示）"""
        return "Unknown"

    @staticmethod
    def _login_registry_cli(auth_config: Dict[str, Any]) -> None:
        """Persist registry credentials for the Buildx CLI without exposing the password."""
        username = auth_config.get("username")
        password = auth_config.get("password")
        registry = auth_config.get("serveraddress") or "docker.io"
        if not username or not password:
            raise RuntimeError("多架构推送缺少镜像仓库用户名或密码")
        docker_path = shutil.which("docker")
        if not docker_path:
            raise RuntimeError("未找到 docker 命令，无法登录镜像仓库")
        result = subprocess.run(
            [docker_path, "login", registry, "--username", username, "--password-stdin"],
            input=password,
            env=_docker_env(),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise RuntimeError(f"镜像仓库登录失败: {result.stderr.strip()}")

    def _ensure_buildx_builder(
        self, docker_path: str, require_container: bool = False
    ) -> str:
        """
        确保 buildx builder 存在并可用
        参考: https://github.com/docker/build-push-action
        Returns:
            builder 名称
        """
        if require_container:
            builder_name = "app2docker-multiarch"
            inspect = subprocess.run(
                [docker_path, "buildx", "inspect", builder_name, "--bootstrap"],
                env=_docker_env(),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if inspect.returncode == 0:
                return builder_name
            subprocess.run(
                [docker_path, "buildx", "rm", builder_name],
                env=_docker_env(),
                capture_output=True,
                text=True,
                timeout=30,
            )
            created = subprocess.run(
                [
                    docker_path,
                    "buildx",
                    "create",
                    "--name",
                    builder_name,
                    "--driver",
                    "docker-container",
                    "--driver-opt",
                    "image=m.daocloud.io/docker.io/moby/buildkit:buildx-stable-1",
                    "--bootstrap",
                ],
                env=_docker_env(),
                capture_output=True,
                text=True,
                timeout=120,
            )
            if created.returncode != 0:
                raise RuntimeError(
                    f"无法创建多架构 Buildx builder: {created.stderr.strip()}"
                )
            return builder_name

        # 检查默认 builder 是否存在
        try:
            result = subprocess.run(
                [docker_path, "buildx", "ls"],
                env=_docker_env(),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                # 查找默认的 builder（标记为 * 的）
                for line in result.stdout.splitlines():
                    # 跳过标题行
                    if "NAME" in line or "BUILDER" in line or not line.strip():
                        continue

                    # 查找包含 * 的行（默认 builder）
                    if "*" in line:
                        # 分割行，第一个字段是 builder 名称
                        parts = line.split()
                        if parts:
                            builder_name = parts[0].strip()
                            # 确保 builder 名称不包含 * 符号
                            if "*" in builder_name:
                                # 如果名称中包含 *，尝试移除或使用默认值
                                builder_name = builder_name.replace("*", "").strip()
                                if not builder_name:
                                    continue

                            # 优先选择 docker-container driver 的 builder
                            if "docker-container" in line:
                                return builder_name
                            # 否则返回第一个找到的默认 builder
                            return builder_name
        except Exception as e:
            print(f"⚠️ 检查 buildx builder 失败: {e}")

        # 如果没有找到合适的 builder，尝试创建默认的
        try:
            # 尝试创建默认的 docker-container builder
            result = subprocess.run(
                [
                    docker_path,
                    "buildx",
                    "create",
                    "--name",
                    "default",
                    "--driver",
                    "docker-container",
                    "--use",
                ],
                env=_docker_env(),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                return "default"
        except Exception as e:
            print(f"⚠️ 创建 buildx builder 失败: {e}")

        # 如果创建失败，尝试使用默认的 builder（不指定 --builder）
        # 返回空字符串表示使用默认 builder
        return ""

    def _build_with_buildx(
        self,
        path: str,
        tag: str,
        dockerfile: Optional[str] = None,
        target: Optional[str] = None,
        platform: Optional[str] = None,
        platforms: Optional[list] = None,
        build_args: Optional[Dict[str, str]] = None,
        cache_from: Optional[list] = None,
        cache_to: Optional[str] = None,
        load: bool = False,
        push: bool = False,
        outputs: Optional[list] = None,
        **kwargs,
    ) -> Iterator[Dict]:
        """
        使用 docker buildx build 命令构建镜像
        参考: https://github.com/docker/build-push-action

        Args:
            path: 构建上下文路径
            tag: 镜像标签（可以是列表，支持多标签）
            dockerfile: Dockerfile 路径（相对于构建上下文）
            target: 多阶段构建的目标阶段
            platform: 目标平台（如 linux/amd64, linux/arm64），已废弃，使用 platforms
            platforms: 目标平台列表（支持多平台构建）
            build_args: 构建参数
            cache_from: 缓存源列表（如 ["type=local,src=path/to/cache"]）
            cache_to: 缓存目标（如 "type=local,dest=path/to/cache"）
            load: 是否加载到本地 Docker（多平台构建时不能使用）
            push: 是否推送到仓库
            outputs: 输出选项列表（如 ["type=docker,dest=image.tar"]）
            **kwargs: 其他参数（用于兼容性）
        Returns:
            构建日志流（格式与 Docker API 兼容）
        """
        # 查找 docker 命令路径
        # 参考: https://github.com/docker/build-push-action
        docker_path = shutil.which("docker")

        # 如果找不到，尝试常见路径
        if not docker_path:
            common_paths = [
                "/usr/bin/docker",
                "/usr/local/bin/docker",
                "/bin/docker",
            ]
            for path in common_paths:
                if os.path.exists(path) and os.access(path, os.X_OK):
                    docker_path = path
                    break

        if not docker_path:
            # 检查 PATH 环境变量
            path_env = os.environ.get("PATH", "")
            error_msg = f"未找到 docker 命令\n"
            error_msg += f"PATH 环境变量: {path_env}\n"
            error_msg += f"请确保 docker 已安装并在 PATH 中"
            raise RuntimeError(error_msg)

        # 检查 buildx 是否可用
        try:
            result = subprocess.run(
                [docker_path, "buildx", "version"],
                env=_docker_env(),
                capture_output=True,
                timeout=5,
            )
            if result.returncode != 0:
                raise RuntimeError("docker buildx 不可用")
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            raise RuntimeError(f"docker buildx 不可用: {e}")

        # 确保 builder 存在
        builder_name = self._ensure_buildx_builder(
            docker_path, require_container=bool(platforms and len(platforms) > 1)
        )

        # 构建 buildx 命令
        cmd = [docker_path, "buildx", "build"]

        # 使用指定的 builder（如果提供了名称）
        if builder_name and builder_name.strip():
            cmd.extend(["--builder", builder_name])

        # 处理标签（支持多标签）
        tags = tag if isinstance(tag, list) else [tag]
        for t in tags:
            cmd.extend(["--tag", t])

        # 构建上下文路径应该是绝对路径
        build_context = os.path.abspath(path)

        # 添加 Dockerfile 路径
        # 注意：由于 handlers.py 中已经将自定义文件名的 Dockerfile 统一复制为 "Dockerfile"
        # 所以这里传入的 dockerfile 参数应该总是 "Dockerfile" 或相对路径
        if dockerfile:
            # dockerfile 路径应该是相对于构建上下文的
            if os.path.isabs(dockerfile):
                dockerfile_rel = os.path.relpath(dockerfile, build_context)
            else:
                dockerfile_rel = dockerfile

            # 验证 Dockerfile 文件是否存在
            dockerfile_full_path = os.path.join(build_context, dockerfile_rel)
            if not os.path.exists(dockerfile_full_path):
                raise RuntimeError(
                    f"Dockerfile 不存在: {dockerfile_rel} (完整路径: {dockerfile_full_path})"
                )
            # 如果文件名不是默认的 "Dockerfile"，使用 --file 参数指定
            # 如果文件名是 "Dockerfile"，也可以明确指定，避免 buildx 静默失败
            if dockerfile_rel != "Dockerfile":
                cmd.extend(["--file", dockerfile_rel])
            else:
                # 即使是默认文件名，也明确指定，确保 buildx 使用正确的文件
                cmd.extend(["--file", dockerfile_rel])

        # 添加目标阶段（多阶段构建）
        if target:
            cmd.extend(["--target", target])

        # 添加平台（支持多平台构建）
        if platforms:
            # 多平台构建
            for p in platforms:
                cmd.extend(["--platform", p])
        elif platform:
            # 单平台构建（向后兼容）
            cmd.extend(["--platform", platform])

        # 添加构建参数
        if build_args:
            for key, value in build_args.items():
                if value is not None:
                    cmd.extend(["--build-arg", f"{key}={value}"])

        # 添加缓存选项
        if cache_from:
            for cache in cache_from:
                cmd.extend(["--cache-from", cache])

        if cache_to:
            cmd.extend(["--cache-to", cache_to])

        # 添加输出选项
        if outputs:
            for output in outputs:
                cmd.extend(["--output", output])
        elif push:
            # 如果指定了 push，使用 registry 输出
            # 阿里云容器镜像服务不接受 Buildx 默认生成的 OCI attestation 空清单。
            cmd.extend(["--push", "--provenance=false", "--sbom=false"])
        elif load:
            # 如果指定了 load，且没有多平台构建，则加载到本地
            # 注意：多平台构建不能使用 --load，必须使用 --push 或 --output
            if platforms and len(platforms) > 1:
                raise RuntimeError(
                    "多平台构建不能使用 --load，请使用 --push 或 --output"
                )
            if platform:
                # 单平台构建可以使用 --load
                cmd.append("--load")
            else:
                # 没有指定平台，默认加载到本地
                cmd.append("--load")

        # 添加其他常用参数
        if kwargs.get("pull", False):
            cmd.append("--pull")

        if kwargs.get("no_cache", False):
            cmd.append("--no-cache")

        # 添加进度输出格式（plain 格式，与 Docker API 兼容）
        # 使用 plain 格式以便更好地解析输出
        cmd.extend(["--progress", "plain"])

        # 添加构建上下文路径（使用绝对路径）
        cmd.append(build_context)

        # 打印完整的构建命令，方便排查问题
        cmd_str = " ".join(
            (
                f'"{arg}"'
                if " " in str(arg)
                or any(c in str(arg) for c in ["&", "|", ";", "<", ">", "(", ")"])
                else str(arg)
            )
            for arg in cmd
        )
        print(f"🔧 执行 Docker 构建命令:")
        print(f"   {cmd_str}")
        print(f"   工作目录: {build_context}")
        print(f"   构建上下文: {build_context}")

        # 启动构建进程
        try:
            # 使用 PIPE 分别捕获 stdout 和 stderr，以便更好地处理错误
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                cwd=build_context,
                env=_docker_env(),
            )

            # 使用线程同时读取 stdout 和 stderr
            output_queue = queue.Queue()
            error_lines = []

            def read_stdout():
                try:
                    for line in process.stdout:
                        if line:
                            output_queue.put(("stdout", line))
                except Exception:
                    pass
                output_queue.put(("stdout", None))

            def read_stderr():
                try:
                    for line in process.stderr:
                        if line:
                            error_lines.append(line)
                            output_queue.put(("stderr", line))
                except Exception:
                    pass
                output_queue.put(("stderr", None))

            # 启动读取线程
            stdout_thread = threading.Thread(target=read_stdout, daemon=True)
            stderr_thread = threading.Thread(target=read_stderr, daemon=True)
            stdout_thread.start()
            stderr_thread.start()

            # 流式读取输出
            stdout_done = False
            stderr_done = False

            while not (stdout_done and stderr_done):
                try:
                    source, line = output_queue.get(timeout=0.1)
                    if line is None:
                        if source == "stdout":
                            stdout_done = True
                        else:
                            stderr_done = True
                    else:
                        # 将输出转换为与 Docker API 兼容的格式
                        yield {"stream": line}
                except queue.Empty:
                    # 检查进程是否已经结束
                    if process.poll() is not None:
                        # 进程已结束，读取剩余输出
                        break

            # 等待进程完成
            return_code = process.wait()

            # 读取剩余输出
            while not output_queue.empty():
                try:
                    source, line = output_queue.get_nowait()
                    if line is not None:
                        yield {"stream": line}
                except queue.Empty:
                    break

            if return_code != 0:
                error_msg = f"docker buildx build 失败，退出码: {return_code}"
                if error_lines:
                    error_msg += f"\n错误信息:\n{''.join(error_lines[-10:])}"  # 只显示最后10行错误
                raise RuntimeError(error_msg)

            # 构建成功，返回最终结果
            yield {"stream": f"Successfully built and tagged {', '.join(tags)}\n"}

        except Exception as e:
            raise RuntimeError(f"执行 docker buildx build 失败: {e}")


class LocalDockerBuilder(DockerBuilder):
    """本地 Docker 构建器"""

    def __init__(self, config: Dict[str, Any]):
        """初始化时保存认证信息"""
        self.auth_config = None
        # 从配置中获取认证信息
        if config.get("username") and config.get("password"):
            self.auth_config = {
                "username": config.get("username"),
                "password": config.get("password"),
            }
            if config.get("registry"):
                self.auth_config["serveraddress"] = config.get("registry")
        super().__init__(config)

    def _initialize(self):
        """初始化本地 Docker 客户端"""
        try:
            try:
                import docker
            except ImportError as e:
                if "distutils" in str(e).lower():
                    print(
                        "⚠️ Docker 库导入失败: distutils 模块不可用（Python 3.12+ 已移除 distutils）"
                    )
                    print("   请安装 setuptools: pip install setuptools")
                else:
                    print(f"⚠️ Docker 库导入失败: {e}")
                self.available = False
                self.client = None
                return

            # 尝试连接本地 Docker
            self.client = docker.DockerClient(base_url=DOCKER_SOCKET)
            self.client.ping()
            self.available = True
            print("✅ 本地 Docker 连接成功")
        except Exception as e:
            print(f"⚠️ 本地 Docker 连接失败: {e}")
            self.available = False
            self.client = None

    def ping(self) -> bool:
        """测试 Docker 连接"""
        if not self.client:
            return False
        try:
            self.client.ping()
            return True
        except Exception:
            return False

    def build_image(
        self, path: str, tag: Union[str, List[str]], **kwargs
    ) -> Iterator[Dict]:
        """
        构建 Docker 镜像（使用 buildx）
        参考: https://github.com/docker/build-push-action
        """
        if not self.available:
            raise RuntimeError("本地 Docker 不可用")

        build_auth_config = kwargs.pop("auth_config", None) or self.auth_config

        # Buildx --push reads the Docker CLI credential store, so login must be persisted first.
        if build_auth_config:
            self._login_registry_cli(build_auth_config)
            try:
                # 尝试登录到仓库
                self.client.login(
                    username=build_auth_config["username"],
                    password=build_auth_config["password"],
                    registry=build_auth_config.get("serveraddress", "docker.io"),
                )
                print(
                    f"✅ 已登录到仓库: {build_auth_config.get('serveraddress', 'docker.io')}"
                )
            except Exception as e:
                print(f"⚠️ 仓库登录失败: {e}")

        # 提取 buildx 相关参数
        dockerfile = kwargs.pop("dockerfile", None)
        target = kwargs.pop("target", None)
        platform = kwargs.pop("platform", None)
        platforms = kwargs.pop("platforms", None)
        build_args = kwargs.pop("buildargs", None) or kwargs.pop("build_args", None)
        cache_from = kwargs.pop("cache_from", None)
        cache_to = kwargs.pop("cache_to", None)
        load = kwargs.pop("load", False)
        push = kwargs.pop("push", False)
        outputs = kwargs.pop("outputs", None)

        # 使用 buildx 构建
        return self._build_with_buildx(
            path=path,
            tag=tag,
            dockerfile=dockerfile,
            target=target,
            platform=platform,
            platforms=platforms,
            build_args=build_args,
            cache_from=cache_from,
            cache_to=cache_to,
            load=load,
            push=push,
            outputs=outputs,
            **kwargs,  # 剩余的 kwargs（如 pull, no_cache 等）
        )

    def push_image(
        self, repository: str, tag: str = "latest", auth_config: Optional[Dict] = None
    ) -> Iterator[Dict]:
        """推送镜像到仓库"""
        if not self.available:
            raise RuntimeError("本地 Docker 不可用")

        # 使用低级 API 推送，支持完整的 repository 路径
        return self.client.api.push(
            repository=repository,
            tag=tag,
            auth_config=auth_config,
            stream=True,
            decode=True,
        )

    def get_image(self, name: str):
        """获取镜像对象"""
        if not self.available:
            raise RuntimeError("本地 Docker 不可用")
        return self.client.images.get(name)

    def pull_image(
        self, repository: str, tag: str = "latest", auth_config: Optional[Dict] = None
    ) -> Iterator[Dict]:
        """拉取镜像"""
        if not self.available:
            raise RuntimeError("本地 Docker 不可用")

        pull_kwargs = {
            "repository": repository,
            "tag": tag,
            "stream": True,
            "decode": True,
        }
        if auth_config:
            pull_kwargs["auth_config"] = auth_config

        return self.client.api.pull(**pull_kwargs)

    def export_image(self, name: str) -> Iterator[bytes]:
        """导出镜像为 tar 文件"""
        if not self.available:
            raise RuntimeError("本地 Docker 不可用")

        return self.client.api.get_image(name)

    def get_connection_info(self) -> str:
        """获取连接信息"""
        return f"内置 Docker ({DOCKER_SOCKET})"


def create_docker_builder(config: Dict[str, Any]) -> DockerBuilder:
    """Legacy remote settings are ignored. Unavailable Docker must fail builds."""
    return LocalDockerBuilder(config)
