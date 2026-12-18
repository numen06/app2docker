<script setup>
import {computed} from "vue";
import {fileGroups, fileSize} from "@/utils/pipelineArtifacts";
const props = defineProps({item: {type:Object,required:true}});
const groups = computed(() => fileGroups(props.item));
</script>
<template>
  <div class="mt-3 space-y-2 text-xs">
    <component v-for="group in groups" :key="group.title" :is="group.title ? 'details' : 'div'"
      :class="group.title && 'rounded-md border px-3 py-2'">
      <summary v-if="group.title" class="cursor-pointer font-medium text-foreground">
        {{ group.title }} · {{ group.names.length }} 个文件
      </summary>
      <div v-for="name in group.names" :key="name" class="mt-2 break-all">
        <slot :name="'file'" :path="name" :file="item.files[name]"/>
        <span class="ml-1">{{ fileSize(item.files[name].size) }}</span>
        <p class="font-mono text-muted-foreground">SHA256 {{ item.files[name].sha256 }}</p>
      </div>
    </component>
  </div>
</template>
