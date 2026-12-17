<template>
  <div :class="cn('panel', $attrs.class ?? '')">
    <slot />
  </div>
</template>

<script setup>
import { cn } from "@/lib/utils";
</script>
