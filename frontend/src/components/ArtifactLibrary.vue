<script setup>
import ArchiveFiles from "./pipeline/ArchiveFiles.vue";
import { computed, onMounted, onUnmounted, ref } from "vue";
import axios from "axios";
import { Badge } from "@/components/ui/badge";
import { Tabs } from "@/components/ui/tabs";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import { showConfirm } from "@/composables/useConfirm";
import { copyToClipboard } from "@/utils/clipboard";
import { toastError, toastSuccess } from "@/utils/notify";

const props = defineProps({ teamId: { type: String, required: true } });
const api = "/api/artifacts";
const expanded = ref(""), windowOrigin = window.location.origin;
const tab = ref("temporary"), search = ref(""), selected = ref([]);
const days = ref(1), picker = ref(null);
const data = ref({ items: [], archives: [], targets: [], max_bytes: 2 ** 31 });
const busy = ref(""), error = ref(""), progress = ref(0), checked = ref("");
const lifetime = new AbortController();
const config = { params: { team_id: props.teamId }, signal: lifetime.signal };
const tabs = computed(() => [
  { value: "temporary", label: "临时存放", count: data.value.items.length },
  { value: "archives", label: "流水线产物", count: data.value.archives.length },
]);
const rows = computed(() => {
  const all = tab.value === "temporary" ? data.value.items : data.value.archives;
  const q = search.value.trim().toLowerCase();
  return all.filter(row => [row.name, row.sha256, row.username, row.pipeline, row.commit, row.task_id,
    ...Object.keys(row.files || {})].join(" ").toLowerCase().includes(q));
});
const size = bytes => bytes < 1024 ? bytes + " B" : bytes < 1048576
  ? (bytes / 1024).toFixed(1) + " KiB" : (bytes / 1048576).toFixed(1) + " MiB";
const date = value => new Date(typeof value === "number" ? value * 1000 : value).toLocaleString("zh-CN", { hour12: false });
const endpoint = row => row.pipeline_id
  ? "/api/pipelines/" + encodeURIComponent(row.pipeline_id) + "/artifacts/" + row.id
  : api + "/temporary/" + row.id;
function download(row, file) {
  const params = new URLSearchParams(config.params);
  if (file) params.set("file", file);
  return endpoint(row) + "/download?" + params;
}
async function action(key, fn) {
  if (busy.value || lifetime.signal.aborted) return;
  busy.value = key;
  error.value = "";
  try { await fn(); }
  catch (e) {
    if (lifetime.signal.aborted) return;
    const detail = e.response?.data?.detail;
    error.value = typeof detail === "string" ? detail : e.message || "操作失败";
    toastError(error.value);
  } finally { busy.value = ""; }
}
async function refresh() {
  data.value = (await axios.get(api, config)).data;
  checked.value = "";
}
function choose(event) {
  selected.value = Array.from(event.target.files);
  event.target.value = "";
}
async function upload() {
  const invalid = selected.value.find(f => !f.size || f.size > data.value.max_bytes);
  if (invalid) return toastError(invalid.name + " 为空或超过单文件上限");
  await action("upload", async () => {
    while (selected.value.length) {
      const file = selected.value[0];
      progress.value = 0;
      const response = await axios.put(api + "/temporary", file, {
        ...config, params: { ...config.params, name: file.name, days: days.value, shared: false },
        headers: { "Content-Type": "application/octet-stream" }, timeout: 0,
        onUploadProgress: e => { progress.value = Math.min(100, Math.floor(e.loaded / file.size * 100)); },
      });
      data.value.items.unshift(response.data);
      selected.value.shift();
    }
    search.value = "";
    toastSuccess("文件已暂存");
  });
}
async function copy(text) {
  if (await copyToClipboard(text)) toastSuccess("已复制");
  else toastError("复制失败，请手动复制");
}
function update(row, changes) {
  return action(row.id, async () => {
    const result = await axios.put(endpoint(row) + "/access", null,
      { ...config, params: { ...config.params, ...changes } });
    Object.assign(row, result.data);
    toastSuccess("传递权限已更新");
  });
}
function snippet(row) {
  return "- uses: actions/download-artifact@v4\n  with:\n    name: a2d-" + row.id + "\n    path: incoming";
}
function selectArchive(row, file) {
  return action(row.id, async () => {
    const result = await axios.post(api + "/temporary/from-archive",
      { pipeline: row.pipeline_id, artifact: row.id, file }, { ...config, params: { ...config.params, days: days.value } });
    data.value.items.unshift(result.data);
    search.value = "";
    tab.value = "temporary";
    toastSuccess("已引用所选文件，请选择分享或传递方式");
  });
}
function verify(row) {
  return action(row.id, async () => {
    checked.value = "";
    const result = (await axios.get(endpoint(row) + "/verify", { ...config, timeout: 300000 })).data;
    if (!result.verified || result.id !== row.id) throw new Error("产物校验失败");
    checked.value = row.id;
    toastSuccess("SHA-256 校验通过");
  });
}
async function remove(row) {
  if (!await showConfirm({ message: "确认删除「" + row.name + "」" + (row.reference ? "的传递引用？原归档会保留。" : "？分享和流水线传递将失效。"), danger: true })) return;
  await action(row.id, async () => {
    await axios.delete(endpoint(row), config);
    data.value.items = data.value.items.filter(item => item.id !== row.id);
    toastSuccess("暂存文件已删除");
  });
}
onMounted(() => action("refresh", refresh));
onUnmounted(() => lifetime.abort());
</script>

<template>
  <section class="min-w-0 space-y-4">
    <header class="flex flex-wrap items-center justify-between gap-3">
      <Tabs v-model="tab" :items="tabs" @update:model-value="search = ''" />
      <Button variant="outline" size="sm" icon="refresh" :disabled="!!busy" @click="action('refresh', refresh)">刷新</Button>
    </header>
    <div class="panel min-w-0 space-y-3 p-4">
      <div class="flex flex-wrap items-center gap-3">
        <Input ref="picker" type="file" class="hidden" multiple aria-label="选择暂存文件" @change="choose" />
        <Button v-if="tab === 'temporary'" icon="upload" :disabled="!!busy" @click="picker.click()">选择文件</Button>
        <span v-if="tab === 'archives'" class="text-sm">所选文件的传递期限</span>
        <NativeSelect v-model="days" :disabled="!!busy" aria-label="保留时间" class="w-auto">
          <option v-for="n in [1, 3, 7]" :key="n" :value="n">保留 {{ n }} 天</option>
        </NativeSelect>
      </div>
      <p v-if="tab === 'temporary'" class="text-xs leading-5 text-muted-foreground">仅暂存选中的文件，默认仅自己可见，到期自动清理。单文件最大 2 GiB，每个团队最多 10 GiB。</p>
      <p v-else class="text-xs leading-5 text-muted-foreground">展开文件清单，选择需要传递的文件。只创建临时引用，不复制文件，也不改变原归档期限。</p>
      <div v-if="selected.length && tab === 'temporary'" class="space-y-2 rounded-lg bg-muted/60 p-3 text-sm">
        <p class="break-all">{{ selected[0].name }} · {{ size(selected[0].size) }} · 剩余 {{ selected.length }} 个文件</p>
        <div v-if="busy === 'upload'" class="flex items-center gap-3" role="status">
          <progress class="min-w-0 flex-1 accent-primary" :value="progress" max="100" />{{ progress }}%
        </div>
        <div v-else class="flex flex-wrap gap-2">
          <Button size="sm" :disabled="!!busy" @click="upload">开始暂存</Button>
          <Button size="sm" variant="outline" @click="selected = []">取消</Button>
        </div>
      </div>
    </div>
    <p v-if="error" role="alert" class="break-all text-sm text-destructive">{{ error }}</p>
    <p v-if="data.unavailable" role="alert" class="text-sm text-destructive">部分产物索引无法读取，请检查存储。</p>
    <Input v-model="search" type="search" aria-label="搜索产物" placeholder="按文件名、流水线或提交 SHA 搜索" />
    <div v-if="!rows.length && !error" class="panel p-8 text-center text-sm text-muted-foreground">
      {{ busy === "refresh" ? "正在加载…" : search ? "没有匹配的产物" : tab === "temporary" ? "暂无暂存文件" : "暂无流水线产物" }}
    </div>
    <article v-for="row in rows" :key="row.id" class="panel min-w-0 space-y-3 p-4 text-sm">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0 flex-1 basis-64">
          <div class="flex flex-wrap items-center gap-2">
            <h3 class="min-w-0 break-all font-semibold">{{ row.name }}</h3>
            <Badge :variant="row.pipeline_id || row.shared ? 'info' : 'default'">
              {{ row.pipeline_id ? '流水线' : row.shared ? '团队共享' : '未分享' }}
            </Badge>
            <Badge v-if="row.reference">引用</Badge>
            <Badge v-if="row.target" variant="info">已授权流水线</Badge>
            <Badge v-if="checked === row.id" variant="success">校验通过</Badge>
          </div>
          <p v-if="row.pipeline_id" class="mt-1 break-all text-xs leading-5 text-muted-foreground">
            <RouterLink class="text-primary hover:underline" :to="'/app/pipeline/' + row.pipeline_id + '/history'">{{ row.pipeline }}</RouterLink>
            <RouterLink v-if="row.task_id" class="ml-2 text-primary hover:underline"
              :to="{name:'pipeline-detail',params:{pipelineId:row.pipeline_id},query:{tab:'flow',task_id:row.task_id}}">查看本次 Flow</RouterLink>
            · {{ row.commit.slice(0, 12) }} · {{ date(row.created_at) }}
          </p>
          <p v-else class="mt-1 break-all text-xs leading-5 text-muted-foreground">
            {{ size(row.size) }} · {{ row.username }} · {{ date(row.expires) }} 到期
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" :disabled="!!busy" :loading="busy === row.id" @click="verify(row)">校验</Button>
          <Button as="a" :href="download(row)" size="sm" icon="download">{{ row.pipeline_id ? "下载全部" : "下载" }}</Button>
          <Button v-if="row.can_delete" variant="ghost" size="sm" class="text-destructive" :disabled="!!busy" @click="remove(row)">删除</Button>
        </div>
      </div>
      <div v-if="row.mine" class="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" :disabled="!!busy" @click="update(row, { shared: !row.shared })">
          {{ row.shared ? "撤销分享" : "分享给团队" }}
        </Button>
        <Button v-if="row.shared" size="sm" variant="outline" @click="copy(new URL(download(row), windowOrigin).href)">复制下载链接</Button>
        <Button size="sm" variant="outline" :disabled="!!busy" @click="expanded = expanded === row.id ? '' : row.id">流水线传递</Button>
      </div>
      <div v-if="row.mine && expanded === row.id" class="space-y-2 rounded-lg bg-muted/60 p-3 text-xs">
        <p>授权的工作流可在指定分支读取原文件。分享链接和流水线授权分别生效，不会自动触发构建。</p>
        <div class="flex flex-wrap items-center gap-2">
          <NativeSelect v-if="data.targets.length" :value="row.target || ''" aria-label="下游工作流" class="min-w-0 max-w-full flex-1 basis-52"
            :disabled="!!busy" @change="update(row, { target: $event.target.value })">
            <option value="">不授权流水线</option>
            <option v-for="t in data.targets" :key="t.id" :value="t.id">{{ t.name }} · {{ t.branch }}</option>
          </NativeSelect>
          <RouterLink v-else class="text-primary hover:underline" to="/app/pipeline/new">暂无可管理的下游工作流，去新建 GitHub Actions 文件流水线</RouterLink>
          <Button v-if="row.target" size="sm" variant="outline" :disabled="!!busy" @click="update(row, { target: '' })">撤销授权</Button>
        </div>
        <template v-if="row.target">
          <p>将以下步骤放入已授权工作流的 steps 中，文件保存到 incoming 目录。</p>
          <pre class="whitespace-pre-wrap break-all">{{ snippet(row) }}</pre>
          <Button size="sm" variant="outline" @click="copy(snippet(row))">复制下载步骤</Button>
        </template>
      </div>
      <details class="text-xs text-muted-foreground">
        <summary class="cursor-pointer">{{ row.pipeline_id ? '文件清单与摘要' : 'SHA-256 与上传时间' }}</summary>
        <div v-if="row.pipeline_id" class="mt-2 space-y-2">
          <ArchiveFiles :item="row">
            <template #file="{path}">
              <a class="text-primary hover:underline" :href="download(row, path)">{{ path }}</a>
              <Button v-if="row.can_send" size="sm" variant="link" :disabled="!!busy" @click="selectArchive(row, path)">用于传递</Button>
            </template>
          </ArchiveFiles>
        </div>
        <p v-else class="mt-2 break-all font-mono">{{ row.sha256 }} · {{ date(row.created) }}</p>
      </details>
    </article>
  </section>
</template>
