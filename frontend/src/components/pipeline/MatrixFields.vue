<script setup>
import { declaredOutputs } from "@/utils/fileCI";
import { computed } from "vue";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import Textarea from "@/components/ui/textarea/Textarea.vue";

const props = defineProps({ flow: { type:Object, required:true } });
const build = computed(() => props.flow.build);
const rows = computed(() => declaredOutputs(build.value));
const formats = ["file", "elf-arm", "elf-arm64", "elf-amd64", "macho-arm64", "macho-amd64", "pe-amd64"];
function add() {
  if (!build.value) props.flow.build = {directory:"dist",outputs:[],run:""};
  rows.value.push({platform:"",file:""});
}
function companions(row,value) {
  const paths = value.split("\n").map(path=>path.trim()).filter(Boolean);
  if (paths.length) row.companions = paths;
  else delete row.companions;
}
</script>
<template>
  <details class="pipeline-field--full min-w-0 rounded-lg border p-3 text-sm">
    <summary class="cursor-pointer font-medium">构建产物 · {{ rows?.length || 0 }} 份</summary>
    <div class="mt-3 space-y-3">
      <p class="text-xs text-muted-foreground">{{ build?.strategy ? '按矩阵逐项执行。' : '执行一次构建命令，收集所有声明的文件。' }}公共步骤与源码路径可在 YAML 中设置。</p>
      <template v-if="build">
        <Label class="grid gap-1">产物目录<Input v-model="build.directory" placeholder="dist"/></Label>
        <Label class="grid gap-1">{{ build.strategy ? "逐项命令" : "构建命令" }}<Textarea v-model="build.run" class="font-mono text-xs" placeholder="./build.sh"/></Label>
        <div v-for="(row,i) in rows" :key="i" class="grid items-end gap-2 border-t pt-3 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_1fr_auto]">
          <Label class="grid gap-1">平台标识<Input v-model="row.platform" placeholder="linux-arm64"/></Label>
          <Label class="grid gap-1">主文件<Input v-model="row.file" placeholder="app.bin"/></Label>
          <Label class="grid gap-1">格式校验<NativeSelect :model-value="row.format || 'file'" @update:model-value="row.format=$event">
            <option v-for="fmt in formats" :key="fmt" :value="fmt">{{ fmt === 'file' ? '普通文件' : fmt }}</option>
          </NativeSelect></Label>
          <Button variant="outline" :disabled="rows.length===1" @click="rows.splice(i,1)">移除</Button>
          <details class="col-span-full">
            <summary class="cursor-pointer text-xs text-muted-foreground">配套文件 · {{ row.companions?.length || 0 }}</summary>
            <Textarea :model-value="row.companions?.join('\n') || ''" aria-label="配套文件路径" placeholder="每行一个相对路径"
              @change="companions(row,$event.target.value)"/>
          </details>
        </div>
      </template>
      <Button variant="outline" size="sm" :disabled="rows?.length>=16" @click="add">＋ 添加产物</Button>
    </div>
  </details>
</template>
