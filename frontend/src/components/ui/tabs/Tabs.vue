<script setup>
import { TabsRoot, TabsList, TabsTrigger } from "radix-vue";
const selected=defineModel({type:[String,Number],default:""});
defineProps({items:{type:Array,default:()=>[]}});
</script>
<template>
  <TabsRoot v-model="selected" class="min-w-0">
    <TabsList class="inline-flex max-w-full items-center gap-1 overflow-x-auto rounded-lg border border-border bg-muted/80 p-1">
      <TabsTrigger v-for="item in items" :key="item.value" :value="item.value" :disabled="item.disabled"
        class="inline-flex shrink-0 items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground outline-none transition focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 data-[state=active]:bg-background data-[state=active]:text-primary data-[state=active]:shadow-sm">
        <AppIcon v-if="item.icon" :name="item.icon"/>{{ item.label }}
        <span v-if="item.count" class="rounded-full bg-primary/10 px-1.5 text-xs text-primary">{{ item.count }}</span>
      </TabsTrigger>
    </TabsList>
    <div v-if="$slots.default" class="pt-3"><slot/></div>
  </TabsRoot>
</template>
