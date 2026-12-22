# 多阶段构建：前端 + 后端

# ============ 阶段 1: 构建前端 ============
# 前端依赖要求 Node.js >= 20.19，可用 --build-arg NODE_IMAGE=node:22-alpine 切换镜像源
ARG NODE_IMAGE=docker.m.daocloud.io/library/node:22-alpine
FROM ${NODE_IMAGE} AS frontend-builder

# 切换到 root 用户以创建目录
USER root

# 创建所需目录并设置权限
RUN mkdir -p /app/frontend /app/dist && \
    chown -R node:node /app/frontend /app/dist

# 设置工作目录
WORKDIR /app/frontend

# 切换到 node 用户
USER node

# 设置 Node.js 环境变量（构建时需要 devDependencies，所以不设置 NODE_ENV=production）
ENV NODE_OPTIONS="--max-old-space-size=4096"

# 从锁文件安装依赖，postinstall 从 misans-vf 生成字体
COPY --chown=node:node frontend/package*.json ./
COPY --chown=node:node frontend/scripts ./scripts

# 安装依赖（包括 devDependencies，因为 vite 在 devDependencies 中）
RUN npm ci --include=dev --legacy-peer-deps --no-fund --no-audit \
    --registry=https://registry.npmmirror.com

# 复制剩余前端代码并构建
COPY --chown=node:node frontend/ ./

# 构建生产版本（输出到 /app/dist）
RUN npm run build

# 仅保留编译输出，避免将 Node 工具链和依赖带入运行镜像
FROM scratch AS frontend-assets
COPY --from=frontend-builder /app/dist/ /dist/

# ============ 阶段 2: Python 后端基础镜像 ============
FROM registry.cn-shanghai.aliyuncs.com/51jbm/docker:27.2.0-cli AS backend-base

RUN sed -i 's/dl-cdn.alpinelinux.org/mirrors.aliyun.com/g' /etc/apk/repositories

# 先全量升级再安装 python3/expat，并强制二者 ABI 一致（修复 pyexpat 符号缺失）
RUN apk update && apk upgrade -U && \
    apk add --no-cache \
    python3 \
    python3-dev \
    py3-pip \
    py3-setuptools \
    expat \
    curl \
    jq \
    git \
    make \
    gcc \
    musl-dev \
    linux-headers \
    docker-compose \
    tzdata && \
    (apk fix python3 expat 2>/dev/null || true) && \
    (python -c "import pyexpat" 2>/dev/null || ( \
      apk del python3 py3-pip py3-setuptools && \
      apk add --no-cache python3 py3-pip py3-setuptools expat && \
      python -c "import pyexpat" \
    ))

RUN ln -sf python3 /usr/bin/python && \
    ln -sf pip3 /usr/bin/pip

RUN python -m pip install --upgrade --break-system-packages \
    --index-url https://mirrors.aliyun.com/pypi/simple/ \
    --timeout 300 \
    --retries 5 \
    pip

ENV TZ=Asia/Shanghai
RUN ln -sf /usr/share/zoneinfo/$TZ /etc/localtime && \
    echo "$TZ" > /etc/timezone

RUN echo "✅ Python version:" && python --version && \
    echo "✅ pip version:" && pip --version && \
    echo "✅ docker version:" && docker --version && \
    echo "✅ buildx version:" && docker buildx version && \
    echo "✅ QEMU arm64 registered:" && ls /proc/sys/fs/binfmt_misc/qemu-arm64 2>/dev/null || echo "⚠️ QEMU not found (should not happen)"


WORKDIR /app

# 复制 Python 依赖文件
COPY requirements.txt .

# ✅ 创建虚拟环境并激活安装
RUN python -m venv .venv && \
    .venv/bin/pip config set global.index-url https://mirrors.aliyun.com/pypi/simple/ && \
    .venv/bin/pip config set global.timeout 300 && \
    .venv/bin/pip config set global.retries 5 && \
    .venv/bin/pip install --upgrade pip && \
    .venv/bin/pip install --no-cache-dir -r requirements.txt && \
    echo "✅ docker-compose version:" && docker-compose --version || echo "⚠️ docker-compose not found"

# ✅ 设置 PATH，让 .venv/bin 优先（等效于 source .venv/bin/activate）
ENV PATH="/app/.venv/bin:$PATH"

# 复制后端代码（含 backend/VERSION，供运行时版本号与更新检查）
COPY backend/ ./backend/
COPY cli/src/app2docker_cli/ ./cli/src/app2docker_cli/
COPY skills/app2docker-build/ ./skills/app2docker-build/

# Build the same static Linux binary for embedded and standalone use.
FROM rust:1.96-alpine AS agent-builder
RUN sed -i 's/dl-cdn.alpinelinux.org/mirrors.aliyun.com/g' /etc/apk/repositories && apk add --no-cache build-base
WORKDIR /agent
COPY agent/Cargo.toml agent/Cargo.lock ./
COPY agent/src ./src
RUN cargo --config 'source.crates-io.replace-with="aliyun"' --config 'source.aliyun.registry="sparse+https://mirrors.aliyun.com/crates.io-index/"' build --release --locked || cargo build --release --locked

FROM registry.cn-shanghai.aliyuncs.com/51jbm/docker:27.2.0-cli AS app2docker-agent
RUN sed -i 's/dl-cdn.alpinelinux.org/mirrors.aliyun.com/g' /etc/apk/repositories && apk add --no-cache ca-certificates docker-compose tzdata
COPY --from=agent-builder /agent/target/release/app2docker-agent /usr/local/bin/app2docker-agent
ENV TZ=Asia/Shanghai AGENT_ALLOW_DEPLOY=0
ENTRYPOINT ["/usr/local/bin/app2docker-agent"]

# ============ 阶段 4: 主程序镜像（默认） ============
FROM backend-base AS app2docker
COPY --from=agent-builder /agent/target/release/app2docker-agent /usr/local/bin/app2docker-agent

COPY --from=frontend-assets /dist/ ./dist/
RUN test -s dist/index.html && test -s dist/fonts/misans/MiSans.min.css

# 复制内置模板
COPY templates/ ./templates/

# 说明：
# - templates/ 目录包含内置模板（按项目类型分类）
# - data/ 目录在运行时通过卷映射提供
# - favicon.ico 已包含在前端构建产物（dist/）中
# 
# 构建主程序镜像（默认，不指定 --target 时构建此镜像）：
# docker build -t app2docker:latest .
#
# 或显式指定：
# docker build --target app2docker -t app2docker:latest .
#
# 运行容器：
# docker run -d \
#   -v $(pwd)/data:/app/data \
#   -v /var/run/docker.sock:/var/run/docker.sock \
#   -p 8000:8000 \
#   app2docker:latest
#
# 自定义端口：
# docker run -d \
#   -e APP_PORT=9000 \
#   -v $(pwd)/data:/app/data \
#   -v /var/run/docker.sock:/var/run/docker.sock \
#   -p 9000:9000 \
#   app2docker:latest

# 设置默认服务端口（可通过环境变量覆盖）
ENV APP_PORT=8000
ENV APP_HOST=0.0.0.0

# 暴露服务端口
EXPOSE ${APP_PORT}

# 启动后端服务（后端会服务前端构建文件）
# 端口可通过环境变量 APP_PORT 设置
CMD ["python", "backend/app.py"]
