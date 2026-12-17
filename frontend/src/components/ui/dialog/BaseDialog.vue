<script setup>
import { DialogRoot, DialogPortal, DialogOverlay, DialogContent, DialogTitle, DialogDescription } from "radix-vue";
const open = defineModel({type:Boolean, default:false});
defineProps({persistent: Boolean, zIndex: {type:Number, default:2000}, title: {type:String, default:"操作确认"}});
</script>
<template>
  <DialogRoot :open="open" @update:open="value => { if (!persistent) open = value }">
    <DialogPortal>
      <DialogOverlay :style="{zIndex}" class="fixed inset-0 bg-foreground/35 backdrop-blur-[2px]" />
      <DialogContent :style="{zIndex}" class="fixed inset-0 flex items-end justify-center p-2 outline-none sm:items-center sm:p-4"
        @click.self="!persistent && (open=false)">
        <DialogTitle class="sr-only">{{title}}</DialogTitle>
        <DialogDescription class="sr-only">按 Escape 关闭对话框</DialogDescription>
        <slot/>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
