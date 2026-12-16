<script setup>
import {cn} from "@/lib/utils";
defineOptions({inheritAttrs:false});

const model=defineModel();
</script>
<template>
  <select v-if="model===undefined && 'value' in $attrs" v-bind="$attrs" :class="cn('shadcn-field',$attrs.class)"><slot/></select>
  <select v-else v-model="model" v-bind="$attrs" :class="cn('shadcn-field',$attrs.class)"><slot/></select>
</template>
