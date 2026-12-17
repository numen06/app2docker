<script setup>
import { DialogTitle } from "radix-vue";

defineProps({ compact: Boolean, mobileTitle: Boolean });
</script>

<template>
  <RouterLink to="/" aria-label="App2Docker 首页" title="返回首页"
    class="inline-flex shrink-0 items-center gap-2 rounded-lg text-[17px] font-bold tracking-tight text-slate-950 hover:no-underline focus-visible:ring-2 focus-visible:ring-ring sm:text-xl">
    <img src="/landing/app2docker.svg" alt="" width="36" height="36" class="size-8 shrink-0 rounded-[28%] shadow-sm" :class="{ 'sm:size-9': !compact }" />
    <DialogTitle v-if="mobileTitle">App2Docker</DialogTitle>
    <span v-else-if="!compact">App2Docker</span>
  </RouterLink>
</template>
