<template>
  <span data-slot="badge"
    :class="cn(
        'inline-flex max-w-full items-center gap-1 rounded-md leading-5 [overflow-wrap:anywhere] px-2 py-0.5 text-xs font-medium',
        variants[variant] ?? variants.default,
        $attrs.class ?? ''
      )"
  >
    <slot />
  </span>
</template>

<script setup>
import { cn } from "@/lib/utils";

defineOptions({ inheritAttrs: false });

defineProps({
  variant: { type: String, default:"default" },
});

const variants = {
  default:"bg-muted text-muted-foreground",
  success:"bg-emerald-50 text-emerald-800",
  danger:"bg-red-50 text-red-800",
  warning:"bg-amber-50 text-amber-900",
  info:"bg-primary/10 text-primary",
};
</script>
