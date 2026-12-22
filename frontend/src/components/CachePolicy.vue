<script setup>
import { computed } from "vue";
import { cacheTools } from "@/utils/pipelineFlow";
defineProps({repository:Boolean});
const policy = defineModel();
const modes = {inherit:"跟随构建类型默认值", auto:"自动识别", custom:"自定义", off:"关闭"};
const mode = computed(() => policy.value ? policy.value.mode || "auto" : "inherit");
function change(value) {
  policy.value = value === "inherit" ? undefined : value === "custom"
    ? {mode:value,presets:[],paths:[]} : {mode:value};
}
function toggle(name) {
  const values = new Set(policy.value.presets);
  if (values.has(name)) values.delete(name);
  else values.add(name);
  policy.value = {...policy.value,presets:[...values]};
}
function paths(value) {
  policy.value = {...policy.value,paths:value.split(",").map(x => x.trim()).filter(Boolean)};
}
</script>
<template>
  <details class="min-w-0 rounded-lg border bg-card text-sm">
    <summary class="cursor-pointer px-4 py-3 font-medium">依赖缓存
      <span class="ml-2 font-normal text-muted-foreground">{{ repository ? "仓库托管" : modes[mode] }}</span>
    </summary>
    <div class="space-y-3 border-t p-4">
      <p v-if="repository">在仓库 .app2docker.yaml 的 build.cache 中配置。</p>
      <template v-else>
        <UiNativeSelect class="max-w-sm" aria-label="依赖缓存模式" :value="mode" @change="change($event.target.value)">
          <option v-for="(label,key) in modes" :key="key" :value="key">{{ label }}</option>
        </UiNativeSelect>
        <template v-if="mode === 'custom'">
          <div class="flex flex-wrap gap-3">
            <UiLabel v-for="tool in cacheTools" :key="tool" class="flex items-center gap-2">
              <UiCheckbox :checked="policy.presets?.includes(tool) || false" @change="toggle(tool)" />{{ tool }}
            </UiLabel>
          </div>
          <UiLabel class="block space-y-1">额外目录
            <UiInput :value="(policy.paths || []).join(', ')" placeholder=".cache/compiler" @change="paths($event.target.value)" />
          </UiLabel>
          <p class="text-xs text-muted-foreground">最多四个 .cache/目录名，用英文逗号分隔。勿存放凭证、源码和制品。</p>
        </template>
      </template>
      <p class="text-xs leading-5 text-muted-foreground">按节点、团队、流水线和分支隔离。文件构建挂载专用卷，镜像构建需 Dockerfile 声明缓存挂载。无稳定来源的上传不复用依赖。</p>
    </div>
  </details>
</template>
