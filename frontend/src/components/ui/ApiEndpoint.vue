<template>
  <div class="space-y-1">
    <p class="text-muted-foreground">{{ label }}</p>
    <code class="block rounded-md bg-muted px-2 py-1.5 font-mono text-xs text-foreground">
      <span class="mr-2 font-semibold text-primary">{{ method }}</span
      >{{ path }}
    </code>
  </div>
</template>

<script setup>
defineProps({
  label: { type: String, required: true },
  method: { type: String, required: true },
  path: { type: String, required: true },
});
</script>
