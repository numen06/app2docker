<template>
  <BaseDialog :title="title" :model-value="modelValue" @update:model-value="$emit('update:modelValue', $event)">
    <div
      class="relative z-10 mx-auto flex max-h-[min(90vh,100dvh)] w-full shrink-0 flex-col overflow-hidden rounded-t-2xl border border-border bg-background text-foreground shadow-xl sm:max-h-[90vh] sm:rounded-2xl"
      :class="widthClass"
      @click.stop
    >
      <div class="flex shrink-0 items-center justify-between border-b border-border px-4 py-3 sm:px-6">
        <h3 class="flex items-center gap-2 text-lg font-semibold text-foreground">
          <AppIcon v-if="icon" :name="icon" :class="iconClass" />
          {{ title }}
        </h3>
        <button
          type="button"
          class="rounded-md p-2 text-muted-foreground hover:bg-muted"
          aria-label="关闭"
          @click="$emit('update:modelValue', false)"
        >
          <AppIcon name="times" class="h-4 w-4" />
        </button>
      </div>
      <div class="min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
        <slot />
      </div>
      <div
        v-if="$slots.footer"
        class="flex shrink-0 flex-col gap-2 border-t border-border bg-muted/50 px-4 py-3 sm:flex-row sm:justify-end sm:px-6"
      >
        <slot name="footer" />
      </div>
    </div>
  </BaseDialog>
</template>

<script setup>
import { computed } from "vue";
import BaseDialog from "@/components/ui/dialog/BaseDialog.vue";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, required: true },
  icon: { type: String, default:"" },
  iconClass: { type: String, default:"text-primary" },
  size: { type: String, default:"md" },
});

defineEmits(["update:modelValue"]);

const widths = {
  sm:"max-w-md",
  md:"max-w-lg",
  lg:"max-w-2xl",
  xl:"max-w-4xl","2xl":"max-w-[min(96vw,1400px)]",
};
const widthClass = computed(() => widths[props.size] || widths.md);
</script>
