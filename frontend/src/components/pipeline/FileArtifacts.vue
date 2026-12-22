<template>
  <Card class="mb-4 p-4 text-sm [overflow-wrap:anywhere]">
    <header class="flex flex-wrap items-center gap-2">
      <h3 class="mr-auto font-semibold">文件制品 · {{ pipeline.flow?.build ? (pipeline.flow.build.outputs ? "一次构建，多份产物" : "矩阵构建") : fileModes[pipeline.project_type] }}</h3>
      <Badge variant="warning">业务发布关闭</Badge>
      <Button size="sm" variant="outline" :disabled="busy" @click="refresh">刷新制品</Button>
      <Button size="sm" variant="outline" :disabled="busy" @click="preview">预检</Button>
      <UiLabel class="flex items-center gap-2 text-sm"><UiCheckbox v-model="cacheOff" />本次跳过缓存</UiLabel>
      <Button size="sm" :disabled="busy || !pipeline.enabled" @click="run">构建 {{ pipeline.branch }}</Button>
    </header>
    <p class="my-2 text-muted-foreground" role="status">{{ busy ? '处理中…' : message || '按提交、任务或文件名查找归档，下载前可校验全部文件。' }}</p>
    <details v-if="plan.length" class="my-3 rounded-lg border px-3 py-2 text-xs">
      <summary class="cursor-pointer font-medium">执行计划 · {{ plan.length }} 个作业 · {{ plan.reduce((n,j) => n + j.steps.length, 0) }} 个步骤</summary>
      <div v-for="job in plan" :key="job.name" class="mt-3 space-y-1">
        <strong>{{ job.name }}</strong>
        <span v-if="job.needs.length" class="ml-2 text-muted-foreground">依赖 {{ job.needs.join('、') }}</span>
        <ol class="ml-4 list-decimal">
          <li v-for="(step,i) in job.steps" :key="i" class="py-0.5">
            {{ step.name }}<span v-if="step.artifact && step.name === step.action"> · {{ step.artifact }}</span>
            <code v-if="step.name !== step.action" class="ml-2 text-muted-foreground">{{ step.action }}</code>
          </li>
        </ol>
      </div>
    </details>
    <p v-if="error" role="alert" class="text-red-700">{{ error }}</p>
    <p v-else-if="!busy && !items.length" class="py-3 text-muted-foreground">暂无归档。构建完成后可在此下载。</p>
    <UiInput ref="searchInput" v-if="items.length" v-model="query" type="search" class="mb-2" aria-label="搜索制品" placeholder="搜索制品、版本码、渠道、提交号或任务 ID" />
    <p v-if="items.length && !filtered.length" class="py-3 text-muted-foreground">没有符合条件的制品</p>
    <AccordionRoot v-model="expanded" type="single" collapsible class="max-h-[28rem] overflow-auto">
      <AccordionItem v-for="item in filtered" :key="item.id" :value="item.id" class="border-t">
        <AccordionHeader><AccordionTrigger class="flex w-full items-center justify-between gap-3 rounded-md px-1 py-3 text-left font-medium hover:underline focus-visible:ring-2 focus-visible:ring-ring [&[data-state=open]>svg]:rotate-180">
          <span class="break-all">
          {{ item.artifact_name || item.version }} {{ item.version_code ? '· ' + item.version_code : '' }}
          <span v-if="item.platform && (item.outputs || item.matrix)"> · {{ platformLabel(item.platform) }}</span>
          <span v-else-if="item.outputs || item.matrix"> · {{ (item.outputs || item.matrix).length }} 份产物</span> · {{ item.channel }} · {{ item.commit.slice(0, 10) }} · {{ new Date(item.origin_time || item.created_at).toLocaleString() }}</span>
          <ChevronDown class="size-4 shrink-0" />
        </AccordionTrigger></AccordionHeader>
        <AccordionContent class="pb-3">
        <div class="my-2 break-all text-xs text-muted-foreground">
          {{ item.ref }} · {{ item.commit }}
          <p>制品 ID {{ item.id }}</p>
          <p v-if="item.run_id">运行 {{ item.run_id }} · 第 {{ item.attempt }} 次执行</p>
          <p v-if="item.task_id">构建任务 {{ item.task_id }}</p>
          <p v-if="item.origin_id || item.origin_task_id">历史导入 {{ item.origin_id }} · 原任务 {{ item.origin_task_id || '未知' }}</p>
          <p v-if="item.config_sha256">配置 SHA256 {{ item.config_sha256 }}</p>
          <p v-if="item.certificate_sha256">签名证书 SHA256 {{ item.certificate_sha256 }}</p>
        </div>
        <Button size="sm" variant="secondary" class="mr-2" :disabled="busy" @click="verify(item)">校验完整性</Button>
        <Button size="sm" variant="outline" :disabled="busy" @click="download(item)">{{ item.platform && (item.outputs || item.matrix) ? "下载平台包" : "下载全部" }} (.tar)</Button>
        <ArchiveFiles :item="item">
          <template #file="{path}">
            <Button variant="link" size="compact" class="max-w-full whitespace-normal break-all text-left"
              :disabled="busy" @click="download(item,path)">{{ path }}</Button>
          </template>
        </ArchiveFiles>
      </AccordionContent>
      </AccordionItem>
    </AccordionRoot>
  </Card>
</template>

<script setup>
import { downloadArchive } from "@/utils/downloadArchive";
import { platformLabel } from "@/utils/pipelineArtifacts";
import ArchiveFiles from "./ArchiveFiles.vue";
import { ChevronDown } from "lucide-vue-next";
import { AccordionRoot, AccordionItem, AccordionHeader, AccordionTrigger, AccordionContent } from "radix-vue";
import { Card } from "@/components/ui/card";
import Badge from "@/components/ui/badge/Badge.vue";
import { computed, ref, watch } from "vue";
import axios from "axios";
import Button from "@/components/ui/button/Button.vue";
import { fileModes } from "@/utils/fileCI";
const props = defineProps({ pipeline: { type: Object, required: true } });
const emit = defineEmits(["submitted"]);
const query = ref("");
const filtered = computed(() => {
  const search = query.value.trim().toLowerCase();
  return items.value.filter(item => [item.id, item.platform, item.artifact_name, item.version, item.version_code, item.channel, item.commit,
    item.run_id, item.task_id, item.origin_task_id, ...Object.keys(item.files)].join(" ").toLowerCase().includes(search));
});
const plan = ref([]);
const items = ref([]), busy = ref(false), error = ref(""), message = ref("");
const base = () => "/api/pipelines/" + props.pipeline.pipeline_id;

async function request(action) {
  plan.value = [];
  busy.value = true;
  error.value = message.value = "";
  try {
    await action();
  } catch (e) {
    let data = e.response?.data;
    if (data instanceof Blob) {
      try { data = JSON.parse(await data.text()); } catch { data = null; }
    }
    error.value = data?.detail || e.message;
  } finally {
    busy.value = false;
  }
}
function refresh() {
  return request(async () => {
    const url = base();
    const res = await axios.get(url + "/artifacts");
    if (url === base()) items.value = res.data;
  });
}
function preview() {
  return request(async () => {
    const url = base();
    const { data } = await axios.get(url + "/ci-preview", { timeout: 180000 });
    if (url !== base()) return;
    plan.value = data.jobs.map(job => ({...job, steps:job.steps || []}));
    message.value = ["预检通过", data.commit, ...(data.outputs || data.matrix || data.jobs).map(j => j.platform || j.name)].join(" · ");
  });
}
const cacheOff = ref(false);
function run() {
  return request(async () => {
    const { data } = await axios.post(base() + "/run", {cache_off:cacheOff.value}, { timeout: 180000 });
    cacheOff.value = false;
    message.value = "已提交 " + data.task_id + "，进度将自动刷新。";
    emit("submitted");
  });
}
function verify(item) {
  return request(async () => {
    const { data } = await axios.get(base() + "/artifacts/" + item.id + "/verify", { timeout: 300000 });
    if (!data.verified || data.id !== item.id) throw new Error("制品校验失败");
    message.value = item.id.slice(0, 12) + " · SHA256 校验通过，共 " + data.files + " 个文件";
  });
}
const expanded = ref("");
function trace(id) {
  query.value = id;
  const matches = items.value.filter(item => item.task_id === id);
  expanded.value = matches.length === 1 ? matches[0].id : "";
  searchInput.value?.focus();
}
const searchInput = ref(null);
defineExpose({ refresh, items, trace });
function download(item, file) {
  return request(() => downloadArchive(props.pipeline.pipeline_id, item, file));
}
watch(() => props.pipeline.pipeline_id, () => { items.value = []; refresh(); }, { immediate: true });
</script>
