<template>
  <div class="host-entry">
    <section aria-label="内置主机客户端" class="host-card panel">
      <div class="host-card__header">
        <div class="host-card__headline">
          <div class="host-card__headline-main">
            <h5 class="host-card__title">本地主机</h5>
            <div class="host-card__meta">内置客户端 · Rust {{ agent.version }}</div>
          </div>
          <Badge variant="secondary">只读</Badge>
        </div>
        <div class="host-card__badges">
          <Badge variant="secondary"><AppIcon name="network-wired" /> Agent</Badge>
          <Badge :variant="agent.status === 'online' ? 'success' : 'secondary'">{{ status }}</Badge>
        </div>
      </div>
      <div class="host-card__body">
        <div class="host-card__body-main">
          <div class="host-card__info-row">
            <Badge v-if="agent.deploy_enabled === false" variant="warning">业务发布关闭</Badge>
            <Badge v-else-if="agent.deploy_enabled === true" variant="secondary">允许部署</Badge>
          </div>
          <p class="text-xs text-muted-foreground">系统内置主机，未分配给团队。仅显示运行状态。</p>
        </div>
        <div v-if="heartbeat" class="host-card__footer-meta">最后心跳 {{ heartbeat }}</div>
      </div>
    </section>
  </div>
</template>

<script setup>
import Badge from "@/components/ui/badge/Badge.vue";

defineProps({ agent: { type: Object, required: true }, status: String, heartbeat: String });
</script>
