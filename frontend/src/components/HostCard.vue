<script setup>
import { computed } from "vue";
import Badge from "@/components/ui/badge/Badge.vue";
import Button from "@/components/ui/button/Button.vue";
import CardDescriptionPopover from "@/components/ui/CardDescriptionPopover.vue";
import { hostCapabilities } from "@/utils/hostCapabilities";

const props = defineProps({ host: { type: Object, required: true }, testing: Boolean });
defineEmits(["action"]);
const info = computed(() => props.host.host_info || {});
const ssh = computed(() => props.host.host_type === 'ssh');
const portainer = computed(() => props.host.host_type === 'portainer');
const capabilities = computed(() => hostCapabilities(props.host));
const status = computed(() => ({
  online: "在线", offline: "离线", connecting: "连接中",
}[props.host.status] || "未知"));
const subtitle = computed(() => {
  const h = props.host;
  if (ssh.value) return h.username + "@" + h.host + ":" + h.port;
  if (portainer.value) return "Endpoint " + (h.portainer_endpoint_id ?? "—");
  const version = h.version || info.value.agent_version;
  return [h.builtin ? "内置客户端" : info.value.ip, info.value.os, info.value.arch,
    version && (info.value.agent_runtime === "rust" || h.builtin ? "Rust " : "Agent ") + version]
    .filter(Boolean).join(" · ") || "等待主机上报";
});
const docker = computed(() => {
  const h = props.host;
  if (!ssh.value) return h.docker_info || {};
  return h.probe || { docker_version: h.docker_version };
});
const runtime = computed(() => {
  const d = docker.value;
  const version = d.version || d.docker_version;
  const facts = [d.connected === false || d.docker_available === false ? "Docker 不可用"
    : version ? "Docker " + String(version).replace(/^Docker version /i, "").split(",")[0]
    : "Docker 未检测"];
  if (d.compose_supported === true) facts.push("Compose");
  if (d.swarm_mode === "active") facts.push("Swarm");
  return facts;
});
const metrics = computed(() => {
  const h = info.value;
  const d = docker.value;
  const result = [];
  for (const [key, label, size] of [["cpu", "CPU", h.cpu_count && h.cpu_count + " 核"],
      ["memory", "内存", gib(h.memory_total)], ["disk", "磁盘", gib(h.disk_total)]]) {
    const percent = h[key + "_percent"] ?? h[key + "_usage"];
    if (Number.isFinite(percent) || size) result.push(label + " " + [size, Number.isFinite(percent) ? Math.round(percent) + "%" : ""].filter(Boolean).join(" / "));
  }
  if (d.containers != null) result.push("容器 " + d.containers);
  if (d.images != null) result.push("镜像 " + d.images);
  return result;
});
function gib(bytes) {
  return bytes > 0 ? Number((bytes / 1073741824).toFixed(1)) + " GiB" : "";
}
const time = computed(() => {
  const h = props.host;
  const date = h.last_heartbeat || h.created_at;
  return date ? (h.last_heartbeat ? "最后心跳 " : "添加于 ") + new Date(date).toLocaleString("zh-CN") : "";
});
</script>

<template>
  <div class="host-entry">
    <section class="host-card panel" :aria-label="host.name">
      <div class="host-card__header">
        <div class="host-card__headline">
          <div class="host-card__headline-main">
            <h5 class="host-card__title" :title="host.name">{{ host.name }}</h5>
            <div class="host-card__meta" :title="subtitle">{{ subtitle }}</div>
          </div>
          <Badge v-if="host.builtin">只读</Badge>
          <div v-else class="host-card__tools">
            <template v-if="ssh">
              <Button variant="ghost" size="icon" class="size-7" icon="plug" aria-label="测试连接" title="测试连接" :loading="testing" @click="$emit('action', 'test')" />
              <Button variant="ghost" size="icon" class="size-7" icon="user-shield" aria-label="成员授权" title="成员授权" @click="$emit('action', 'permissions')" />
            </template>
            <template v-else>
              <Button variant="ghost" size="icon" class="size-7" icon="info-circle" aria-label="查看详情" title="查看详情" as="RouterLink" :to="{name:'host-info', params:{resourceId:host.host_id}}" />
              <Button v-if="!host.quick_join && !portainer && host.purpose !== 'build'" icon="terminal" aria-label="部署命令" title="部署命令" @click="$emit('action', 'command')" />
              <Button variant="ghost" size="icon" class="size-7" icon="sync-alt" aria-label="刷新状态" title="刷新状态" @click="$emit('action', 'refresh')" />
            </template>
            <Button variant="ghost" size="icon" class="size-7" icon="edit" aria-label="编辑" title="编辑" @click="$emit('action', 'edit')" />
            <Button variant="ghost" size="icon" class="size-7 text-red-600 hover:text-red-700" icon="trash" aria-label="删除" title="删除" @click="$emit('action', 'delete')" />
          </div>
        </div>
        <div class="host-card__badges">
          <Badge>{{ ssh ? "SSH" : portainer ? "Portainer" : "Agent" }}</Badge>
          <Badge v-if="!ssh" :variant="host.status === 'online' ? 'success' : 'default'">{{ status }}</Badge>
          <Badge v-else>{{ host.has_private_key ? "密钥" : host.has_password ? "密码" : "未配置" }}</Badge>
          <CardDescriptionPopover v-if="host.description" :text="host.description" />
        </div>
      </div>
      <div class="host-card__body">
        <div class="host-card__body-main">
          <dl class="grid grid-cols-2 divide-x rounded-lg border bg-muted/20" aria-label="主机能力">
            <div v-for="(label, key) in { build: '构建', deploy: '部署' }" :key="key"
              class="flex min-w-0 flex-wrap items-center justify-between gap-1 px-2.5 py-2">
              <dt class="text-sm font-medium">{{ label }}</dt>
              <dd><Badge :variant="capabilities[key].variant">{{ capabilities[key].text }}</Badge></dd>
            </div>
          </dl>
          <p class="text-xs leading-5 text-muted-foreground">{{ capabilities.note }}</p>
          <div class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
            <AppIcon name="docker" class="text-primary" />
            <span v-for="fact in runtime" :key="fact">{{ fact }}</span>
          </div>
          <div v-if="metrics.length" class="flex flex-wrap gap-x-3 gap-y-1 text-xs tabular-nums text-muted-foreground">
            <span v-for="metric in metrics" :key="metric">{{ metric }}</span>
          </div>
        </div>
        <div v-if="time" class="host-card__footer-meta">{{ time }}</div>
      </div>
    </section>
  </div>
</template>
