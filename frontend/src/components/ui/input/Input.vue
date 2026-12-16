<script setup>
import {ref} from "vue";
import {cn} from "@/lib/utils";
defineOptions({inheritAttrs:false});
const props=defineProps({type:{type:String,default:"text"}});
const model=defineModel();
const el=ref();
defineExpose({
  click:()=>el.value?.click(),focus:()=>el.value?.focus(),select:()=>el.value?.select(),
  get value(){return el.value?.value},set value(v){if(el.value)el.value.value=v},
});
</script>
<template>
  <input v-if="props.type==='file'" ref="el" type="file" v-bind="$attrs"
    :class="cn('w-full rounded-md border border-input px-3 py-2 text-sm file:mr-3 file:font-medium',$attrs.class)"/>
  <input v-else-if="model===undefined && 'value' in $attrs" ref="el" :type="type" v-bind="$attrs" :class="cn('shadcn-field',$attrs.class)"/>
  <input v-else ref="el" v-model="model" :type="type" v-bind="$attrs" :class="cn('shadcn-field',$attrs.class)"/>
</template>
