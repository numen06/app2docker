<script setup>
import { cva } from "class-variance-authority";
import { cn } from "@/lib/utils";
defineOptions({inheritAttrs:false});
defineProps({
  as:{type:String,default:"button"}, type:{type:String,default:"button"},
  variant:{type:String,default:"default"},size:{type:String,default:"default"},
  disabled:Boolean,loading:Boolean,icon:String,
});
const styles = cva("inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-medium transition-colors hover:no-underline outline-none focus-visible:ring-[3px] focus-visible:ring-ring/25 disabled:pointer-events-none disabled:opacity-50 [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4", {
  variants:{
    variant:{
      default:"bg-primary text-primary-foreground shadow-sm shadow-primary/15 hover:bg-primary/90 active:bg-primary/95",
      outline:"border border-input bg-background text-foreground shadow-xs hover:border-primary/40 hover:bg-primary/5 hover:text-primary",
      secondary:"bg-secondary text-secondary-foreground hover:bg-secondary/80",
      ghost:"hover:bg-accent hover:text-accent-foreground",
      destructive:"bg-destructive text-destructive-foreground hover:bg-destructive/90",
      link:"text-primary underline-offset-4 hover:underline",

    },
    size:{default:"h-9 px-4 py-2",sm:"h-8 px-3 text-sm",lg:"h-10 px-6",icon:"size-9",compact:""},
  }
});
</script>
<template>
  <component :is="as" v-bind="$attrs" :data-slot="'button'" :type="as==='button'?type:undefined"
    :class="cn(styles({variant,size}),$attrs.class)" :disabled="disabled||loading||undefined">
    <AppIcon v-if="loading" name="spinner" spin/>
    <AppIcon v-else-if="icon" :name="icon"/>
    <slot/>
  </component>
</template>
