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
