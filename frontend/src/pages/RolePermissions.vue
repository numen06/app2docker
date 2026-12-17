<script setup>
import { computed, ref } from "vue";
import Input from "@/components/ui/input/Input.vue";
const props = defineProps({ detail: { type: Object, required: true } });
const query = ref("");
const permissions = computed(() => (props.detail.role.permissions || []).filter(code =>
  [code, props.detail.names[code]].join(" ").toLowerCase().includes(query.value.trim().toLowerCase())));
</script>
<template>
  <div class="mb-4 flex flex-wrap items-center justify-between gap-3">
    <h2 class="font-semibold">{{ detail.role.name }} · {{ permissions.length }} 项权限</h2>
    <Input v-model="query" placeholder="搜索权限名称或代码" aria-label="搜索权限" class="max-w-sm" />
  </div>
  <p v-if="!permissions.length" class="text-sm text-muted-foreground">{{ query ? '没有匹配的权限' : '该角色暂无权限' }}</p>
  <ul class="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
    <li v-for="code in permissions" :key="code" class="rounded-lg border p-3 text-sm">
      <p class="font-medium">{{ detail.names[code] || code }}</p>
      <code class="text-xs text-muted-foreground">{{ code }}</code>
    </li>
  </ul>
</template>
