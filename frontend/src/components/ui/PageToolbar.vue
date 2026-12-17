<template>
  <div class="mb-4 flex flex-wrap items-center justify-between gap-3">
    <h2 class="toolbar-title">
      <span v-if="icon" class="toolbar-icon"><AppIcon :name="icon" :class="iconClass" /></span>
      {{ title }}
    </h2>
    <div v-if="$slots.actions" class="flex min-w-0 flex-wrap items-center gap-2 sm:justify-end">
      <slot name="actions" />
    </div>
  </div>
</template>

<script setup>
defineProps({
  title: { type: String, required: true },
  icon: { type: String, default:"" },
  iconClass: { type: String, default:"text-primary" },
});
</script>
