<template>
  <div class="flex flex-col items-center justify-center gap-3 px-4 py-12 text-center text-muted-foreground">
    <span v-if="icon" class="grid size-12 place-items-center rounded-2xl bg-primary/5 text-primary"><AppIcon :name="icon" class="size-6"/></span>
    <p class="text-sm">{{ message }}</p>
    <slot />
  </div>
</template>

<script setup>
defineProps({
  message: { type: String, default:"暂无数据" },
  icon: { type: String, default:"inbox" },
});
</script>
