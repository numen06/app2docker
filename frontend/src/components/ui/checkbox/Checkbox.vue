<script setup>
import {cn} from "@/lib/utils";
defineOptions({inheritAttrs:false});
defineProps({type:{type:String,default:"checkbox"}});
const model=defineModel();
</script>
<template>
  <input :type="type" v-if="model===undefined && 'checked' in $attrs" v-bind="$attrs" :class="cn('size-4 shrink-0 border-input accent-primary disabled:opacity-50',$attrs.class)"/>
  <input :type="type" v-else v-model="model" v-bind="$attrs" :class="cn('size-4 shrink-0 border-input accent-primary disabled:opacity-50',$attrs.class)"/>
</template>
