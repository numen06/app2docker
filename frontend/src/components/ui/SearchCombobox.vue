<script setup>
import {
  ComboboxRoot, ComboboxAnchor, ComboboxInput, ComboboxContent, ComboboxItem,
  ComboboxPortal, ComboboxViewport,
} from "radix-vue";
import { LoaderCircle } from "lucide-vue-next";

const query = defineModel({ type: String, default: "" });
const open = defineModel("open", { type: Boolean, default: false });
defineProps({
  items: { type: Array, required: true },
  placeholder: String, required: Boolean, loading: Boolean, clearable: Boolean,
  empty: { type: String, default: "无匹配结果" },
});
const emit = defineEmits(["select", "search", "clear"]);
function search(value) {
  query.value = value;
  emit("search", value);
}
</script>

<template>
  <ComboboxRoot v-model:open="open" :search-term="query" :filter-function="items => items"
    :reset-search-term-on-blur="false" :reset-search-term-on-select="false"
    @update:search-term="search">
    <ComboboxAnchor class="flex items-center gap-2">
      <ComboboxInput class="shadcn-field" :placeholder="placeholder" :aria-label="placeholder"
        :required="required" @focus="open = true" />
      <LoaderCircle v-if="loading" class="size-4 shrink-0 animate-spin" />
      <UiButton v-if="clearable && query" size="sm" variant="outline" @click="emit('clear')">清除</UiButton>
    </ComboboxAnchor>
    <ComboboxPortal>
      <ComboboxContent position="popper" :side-offset="4"
        class="z-[2100] max-h-72 w-[var(--radix-combobox-trigger-width)] overflow-y-auto rounded-md border bg-popover p-1 text-popover-foreground shadow-md">
        <ComboboxViewport>
          <ComboboxItem v-if="clearable" value="__clear" @select="emit('clear')"
            class="rounded-sm px-2 py-1.5 text-sm data-[highlighted]:bg-accent">不选择仓库</ComboboxItem>
          <ComboboxItem v-for="item in items" :key="item.source_id || item.name" :value="item"
            class="cursor-pointer break-all rounded-sm px-2 py-1.5 text-sm outline-none data-[highlighted]:bg-accent"
            @select="emit('select', item)">
            <slot :item="item">
              <strong>{{ item.name }}</strong>
              <p class="text-xs text-muted-foreground">{{ item.registry_prefix || item.registry }}</p>
            </slot>
          </ComboboxItem>
          <p v-if="!items.length && !clearable" class="p-2 text-sm text-muted-foreground">{{ loading ? '搜索中…' : empty }}</p>
        </ComboboxViewport>
      </ComboboxContent>
    </ComboboxPortal>
  </ComboboxRoot>
</template>
