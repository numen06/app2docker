set -eu
umask 077

fail() {
    printf '接入失败：%s\n' "$1" >&2
    exit 1
}

ask() {
    printf '%s [%s]：' "$1" "$2" >/dev/tty
    IFS= read -r input </dev/tty || exit 1
    answer=${input:-$2}
}

send_registration() {
    printf %s "$credential" | curl -qfsS --connect-timeout 10 --max-time 45 \
        --data-urlencode "name=$name" --data-urlencode "address=$address" \
        --data-urlencode "number=$number" --data-urlencode "account=$account" \
        --data-urlencode "code=$code" --data-urlencode 'secret@-' \
        "$server/api/host-join/register"
}

register_service() {
    [ -r /dev/tty ] || fail '需要交互式终端'
    ask "在 App2Docker 中显示的主机名" "$name"
    name=$answer
    if [ "$kind" = ssh ]; then
        ask "服务端可访问的 SSH 地址" "$machine"
        address=$answer
        ask "SSH 端口" 22
        number=$answer
        ask "SSH 账号" "$(id -un)"
        account=$answer
        prompt='SSH 密码'
    else
        ask "Portainer HTTPS 地址" "https://$machine:9443"
        address=$answer
        ask "环境 Endpoint ID" 1
        number=$answer
        prompt='Portainer API Key'
    fi
    printf '将凭证提交给 %s，用于管理主机 %s。\n' "$server" "$name" >/dev/tty
    terminal=$(stty -g </dev/tty) || fail '无法读取终端设置'
    trap 'stty "$terminal" </dev/tty' EXIT
    trap 'exit 1' INT HUP TERM
    stty -echo </dev/tty
    printf '%s（输入不显示）：' "$prompt" >/dev/tty
    IFS= read -r credential </dev/tty || exit 1
    stty "$terminal" </dev/tty
    trap - EXIT INT HUP TERM
    printf '\n' >/dev/tty
    [ -n "$credential" ] || fail '没有输入凭证'
    result=$(send_registration) || fail '请核对地址、名称和接入命令有效期，同名主机不会被覆盖'
    unset credential
    [ "$result" = registered ] || fail '未收到登记确认'
    printf '主机 %s 已登记。请在主机管理中测试连接，尚未验证服务可达性。\n' "$name"
}

install_agent() {
    command -v docker >/dev/null || fail '请先安装 Docker'
    [ -S /var/run/docker.sock ] || fail '需要本机 Docker 套接字 /var/run/docker.sock'
    unset DOCKER_CONTEXT DOCKER_TLS DOCKER_TLS_VERIFY
    export DOCKER_HOST=unix:///var/run/docker.sock
    platform=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}') || fail '无法访问 Docker'
    [ "$platform" = "linux/$arch" ] || fail "当前镜像要求 linux/$arch，检测到 $platform"
    if docker container inspect app2docker-agent >/dev/null 2>&1; then
        fail '已存在 app2docker-agent，保留原容器'
    fi
    if ! docker image inspect "$image" >/dev/null 2>&1; then
        printf '从 %s 加载 Rust Agent 镜像…\n' "$server"
        temp=$(mktemp -d)
        trap 'rm -f "$temp/agent.tar"; rmdir "$temp"' EXIT
        printf 'code=%s' "$code" | curl -qfsS --connect-timeout 10 --max-time 540 \
            -d @- -o "$temp/agent.tar" "$server/api/host-join/image" || fail '下载失败，请检查网络和接入命令有效期'
        docker image load -i "$temp/agent.tar" >/dev/null || fail '镜像导入失败'
        # Docker's classic store identifies the image by its config digest.
        # Only derive it from the exact OCI manifest signed into the ticket.
        if ! docker image inspect "$image" >/dev/null 2>&1; then
            manifest="blobs/sha256/${image#sha256:}"
            actual=$(tar -xOf "$temp/agent.tar" "$manifest" | sha256sum | cut -d ' ' -f1)
            [ "sha256:$actual" = "$image" ] || fail 'OCI 清单校验失败'
            config=$(tar -xOf "$temp/agent.tar" "$manifest" | tr -d '[:space:]' |
                sed -n 's/.*"config":{[^}]*"digest":"\(sha256:[0-9a-f]\{64\}\)".*/\1/p')
            [ -n "$config" ] || fail '缺少镜像配置摘要'
            image=$config
        fi
    fi
    [ "$(docker image inspect -f '{{.Id}}' "$image")" = "$image" ] || fail '镜像 ID 校验失败'
    AGENT_TOKEN=$(send_registration) || fail '登记失败，请检查命令有效期和主机名是否重复'
    case "$AGENT_TOKEN" in join_*) ;; *) fail '未取得主机身份' ;; esac
    export AGENT_TOKEN
    docker run -d --name app2docker-agent --hostname "$machine" \
        --restart unless-stopped --read-only --cap-drop ALL --security-opt no-new-privileges \
        --add-host host.docker.internal:host-gateway -e AGENT_RELAY_DISCOVERY=1 \
        -e AGENT_RELAY_TARGETS="${APP2DOCKER_RELAY_TARGETS:-}" \
        --tmpfs /tmp:rw,noexec,nosuid,nodev,size=128m -e AGENT_PURPOSE="$purpose" \
        -e AGENT_TOKEN -e SERVER_URL="$server" -e AGENT_AUTH_HEADERS=1 -e AGENT_ALLOW_DEPLOY=0 \
        -v /var/run/docker.sock:/var/run/docker.sock:ro "$image" >/dev/null \
        || fail '主机已登记，容器启动失败，请在主机管理检查离线记录'
    unset AGENT_TOKEN
    if [ "$purpose" = build ]; then
        printf '构建节点 %s 已启动，仅接收本团队镜像构建，请检查在线状态。\n' "$name"
        return
    fi
    printf 'Agent 已启动，业务发布关闭。请在主机管理确认 %s 在线，或查看 docker logs app2docker-agent。\n' "$name"
}

join_host() {
    machine=$(hostname)
    name=${APP2DOCKER_HOST_NAME:-$machine}
    address='' number='' account='' credential=''
    case "$kind" in
        agent) install_agent ;;
        ssh|portainer) register_service ;;
        *) fail '未知主机类型' ;;
    esac
}
