<template>
  <Card class="stat-card flex h-full min-w-0 flex-col p-3 sm:p-4">
    <div class="flex items-center justify-between gap-1.5">
      <p class="text-sm font-medium text-muted-foreground">{{ title }}</p>
      <span :class="cn('grid size-8 shrink-0 place-items-center rounded-lg sm:size-9', accentBg[accent] || accentBg.blue)">
        <AppIcon :name="icon" class="size-[18px]" />
      </span>
    </div>
    <p class="mt-1 flex-1 text-xl font-semibold tracking-tight tabular-nums text-foreground [overflow-wrap:anywhere] sm:text-2xl">{{ displayValue }}</p>
    <div v-if="$slots.footer" class="mt-3 border-t border-border pt-3 text-xs tabular-nums text-muted-foreground">
      <slot name="footer" />
    </div>
  </Card>
</template>

<script setup>
import { computed } from "vue";
import { cn } from "@/lib/utils";
import Card from "@/components/ui/card/Card.vue";

const props = defineProps({
  title: { type: String, required: true },
  value: { type: [String, Number], default: 0 },
  icon: { type: String, required: true },
  accent: {
    type: String,
    default:"blue",
    validator: (v) =>
      ["blue","sky","green","amber","red","slate","dark"].includes(v),
  },
});

const displayValue = computed(() =>
  props.value === null || props.value === undefined ? 0 : props.value
);

const accentBg = {
  blue: "bg-primary/10 text-primary",
  sky: "bg-sky-50 text-sky-700",
  green: "bg-emerald-50 text-emerald-700",
  amber: "bg-amber-50 text-amber-700",
  red: "bg-rose-50 text-rose-700",
  slate: "bg-slate-100 text-slate-600",
  dark: "bg-indigo-50 text-indigo-600",
};
</script>

<style scoped>
@supports (grid-template-rows: subgrid) {
  .stat-card {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: subgrid;
    grid-row: span 3;
    row-gap: 0;
  }
}
</style>
