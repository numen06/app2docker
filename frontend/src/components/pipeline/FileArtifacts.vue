<template>
  <section class="mb-4 rounded-lg border bg-white p-4 text-sm">
    <header class="flex flex-wrap items-center gap-2">
      <h3 class="mr-auto font-semibold">文件制品 · {{ fileModes[pipeline.project_type] }}</h3>
      <Button size="sm" variant="outline" :disabled="busy" @click="refresh">刷新</Button>
      <Button size="sm" variant="outline" :disabled="busy" @click="preview">预检</Button>
      <Button size="sm" :disabled="busy || !pipeline.enabled" @click="run">构建 {{ pipeline.branch }}</Button>
    </header>
    <p class="my-2 text-slate-500" role="status">{{ busy ? '处理中…' : message || '仅供验证 · 发布关闭' }}</p>
    <p v-if="error" role="alert" class="text-red-700">{{ error }}</p>
    <p v-else-if="!busy && !items.length" class="py-3 text-slate-500">暂无归档。构建完成后可在此下载。</p>
    <div class="max-h-80 overflow-auto">
      <details v-for="item in items" :key="item.id" class="border-t py-2">
        <summary class="cursor-pointer">
          {{ item.artifact_name || item.version }} {{ item.version_code ? '· ' + item.version_code : '' }}
          · {{ item.channel }} · {{ item.commit.slice(0, 10) }} · {{ new Date(item.created_at).toLocaleString() }}
        </summary>
        <div class="my-2 break-all text-xs text-slate-500">
          {{ item.ref }} · {{ item.commit }}<br>任务 {{ item.task_id || '历史导入' }}
        </div>
        <Button size="sm" variant="outline" :disabled="busy" @click="download(item)">下载全部 (.tar)</Button>
        <div v-for="(info, name) in item.files" :key="name" class="my-2 break-all">
          <button type="button" class="text-blue-700 underline" :disabled="busy" @click="download(item,name)">{{ name }}</button>
          · {{ info.size.toLocaleString() }} B
          <div class="font-mono text-xs text-slate-500">SHA256 {{ info.sha256 }}</div>
        </div>
      </details>
    </div>
  </section>
</template>

<script setup>
import { ref, watch } from "vue";
import axios from "axios";
import Button from "@/components/ui/button/Button.vue";
import { fileModes } from "@/utils/fileCI";
const props = defineProps({ pipeline: { type: Object, required: true } });
const items = ref([]), busy = ref(false), error = ref(""), message = ref("");
const base = () => "/api/pipelines/" + props.pipeline.pipeline_id;

async function request(action) {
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
    const { data } = await axios.get(base() + "/ci-preview", { timeout: 180000 });
    message.value = ["预检通过", data.commit, ...data.jobs.map(j => j.name)].join(" · ");
  });
}
function run() {
  return request(async () => {
    const { data } = await axios.post(base() + "/run", {}, { timeout: 180000 });
    message.value = "已提交 " + data.task_id + "，请刷新历史查看进度。";
  });
}
function download(item, file) {
  return request(async () => {
    const { data } = await axios.get(base() + "/artifacts/" + item.id + "/download",
      { params: { file }, responseType: "blob", timeout: 300000 });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(data);
    a.download = file || item.project + "-" + item.id.slice(0,12) + ".tar";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  });
}
watch(() => props.pipeline.pipeline_id, () => { items.value = []; refresh(); }, { immediate: true });
</script>
