<template>
  <div class="h-full rounded-lg border border-border bg-slate-50/60 p-4">
    <div class="mb-2 flex items-center gap-2">
      <AppIcon :name="icon" :class="[iconClass, 'text-lg']" />
      <h4 class="font-medium text-foreground">{{ title }}</h4>
    </div>
    <slot />
  </div>
</template>

<script setup>
defineProps({
  title: { type: String, required: true },
  icon: { type: String, required: true },
  iconClass: { type: String, default:"text-muted-foreground" },
});
</script>
