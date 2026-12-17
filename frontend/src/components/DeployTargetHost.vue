<script setup>
import { computed } from "vue";
import { targetHost, targetAlias } from "@/utils/deployTarget";

const props = defineProps({ target: [Object, String] });
const type = computed(() => props.target?.host_type || props.target?.mode);
const types = { agent: "Agent", portainer: "Portainer", ssh: "SSH" };
</script>

<template>
  <div class="min-w-0 max-w-full text-sm [overflow-wrap:anywhere]">
    <div class="flex flex-wrap items-center gap-x-1.5 gap-y-1">
      <span class="font-medium" data-target-host>{{ targetHost(target) || "未指定主机" }}</span>
      <span v-if="types[type]" class="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">{{ types[type] }}</span>
    </div>
    <p v-if="targetAlias(target)" class="mt-1 text-xs text-muted-foreground">
      目标别名 · {{ targetAlias(target) }}
    </p>
  </div>
</template>
