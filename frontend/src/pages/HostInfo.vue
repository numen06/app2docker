<script setup>
import { computed } from "vue";
import { formatDateTime } from "@/utils/pipelineDisplay";
import { copyToClipboard } from "@/utils/clipboard";
import { toastSuccess, toastError } from "@/utils/notify";
import Button from "@/components/ui/button/Button.vue";
import Badge from "@/components/ui/badge/Badge.vue";
const { detail: host } = defineProps({ detail: { type: Object, required: true } });
const info = host.host_info || {};
const docker = host.docker_info || {};
const pct = n => n == null ? "" : n + "%";
const sections = computed(() => [
  ["基本信息", [["主机类型", host.host_type === "portainer" ? "Portainer" : "Agent"], ...(host.relay_agent_id ? [["Agent 代理", host.relay_agent_name || host.relay_agent_id]] : []),
    ["创建时间", formatDateTime(host.created_at)],
    ["最后心跳", formatDateTime(host.last_heartbeat)], ["描述", host.description]]],
  ["主机信息", [["主机名", info.hostname], ["IP 地址", info.ip], ["操作系统", info.os], ["内核版本", info.kernel],
    ["CPU 使用率", pct(info.cpu_usage)], ["内存使用率", pct(info.memory_usage)], ["磁盘使用率", pct(info.disk_usage)]]],
  ["Docker 信息", [["版本", docker.version], ["容器", docker.containers], ["镜像", docker.images], ["网络", docker.networks]]],
]);
async function copyToken() {
  if (await copyToClipboard(host.token)) toastSuccess("已复制主机令牌");
  else toastError("复制失败");
}
</script>
<template>
  <div class="flex flex-wrap items-center gap-3">
    <h2 class="text-lg font-semibold">{{ host.name }}</h2>
    <Badge :variant="host.status === 'online' ? 'success' : 'default'">{{ ({online:'在线',offline:'离线',connecting:'连接中'})[host.status] || "未知" }}</Badge>
    <Badge variant="secondary">{{ host.purpose === 'build' ? '构建节点' : '部署主机' }}</Badge>
    <Button v-if="host.token" class="sm:ml-auto" variant="outline" size="sm" @click="copyToken">复制主机令牌</Button>
  </div>
  <section v-for="[title, fields] in sections" :key="title" class="mt-5 border-t pt-4">
    <h3 class="mb-4 font-medium">{{ title }}</h3>
    <dl class="grid grid-cols-2 gap-4 text-sm lg:grid-cols-4">
      <div v-for="[label,value] in fields" :key="label" class="min-w-0">
        <dt class="mb-1 text-xs text-muted-foreground">{{ label }}</dt>
        <dd class="tabular-nums">{{ value === '' ? '—' : value ?? '—' }}</dd>
      </div>
    </dl>
  </section>
</template>
