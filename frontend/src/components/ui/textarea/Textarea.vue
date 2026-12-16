<script setup>
import {cn} from "@/lib/utils";
defineOptions({inheritAttrs:false});

const model=defineModel();
</script>
<template>
  <textarea v-if="model===undefined && 'value' in $attrs" v-bind="$attrs" :class="cn('shadcn-field min-h-20 resize-y py-2',$attrs.class)"></textarea>
  <textarea v-else v-model="model" v-bind="$attrs" :class="cn('shadcn-field min-h-20 resize-y py-2',$attrs.class)"></textarea>
</template>
