<script setup>
import { PopoverRoot, PopoverTrigger, PopoverPortal, PopoverContent, PopoverClose } from "radix-vue";
import Button from "./button/Button.vue";

defineProps({ text: String });
</script>

<template>
  <PopoverRoot v-if="text?.trim()">
    <PopoverTrigger as-child>
      <Button variant="ghost" size="sm" class="h-7 gap-1 px-1.5 text-xs text-muted-foreground data-[state=open]:text-primary"
        title="查看说明">
        <AppIcon name="info-circle" class="size-3.5" />说明
      </Button>
    </PopoverTrigger>
    <PopoverPortal>
      <PopoverContent align="start" :side-offset="6" :collision-padding="12" aria-label="说明"
        class="z-[2100] flex w-80 max-w-[calc(100vw-1.5rem)] flex-col gap-2 rounded-lg border bg-background p-3 text-sm text-foreground shadow-lg">
        <div class="flex items-center justify-between">
          <span class="font-semibold">说明</span>
          <PopoverClose as-child>
            <Button variant="ghost" size="sm" class="size-7 p-0" aria-label="关闭说明">
              <AppIcon name="times" />
            </Button>
          </PopoverClose>
        </div>
        <p tabindex="0" class="max-h-[min(40dvh,16rem)] overflow-y-auto overscroll-contain whitespace-pre-wrap leading-6 [overflow-wrap:anywhere]">{{ text.trim() }}</p>
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>
