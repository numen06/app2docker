<script setup>
import { computed, ref, shallowRef, onMounted } from "vue";
import axios from "axios";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import EmptyState from "@/components/ui/EmptyState.vue";
import { copyToClipboard } from "@/utils/clipboard";
import { toastSuccess, toastError } from "@/utils/notify";

// Keep the directory opt-in. Only these method + path pairs belong in the build guide.
const guide = [
  ["流水线", "GET", "/api/pipelines", "查找流水线"],
  ["流水线", "POST", "/api/pipelines/{pipeline_id}/run", "触发流水线构建"],
  ["流水线", "GET", "/api/pipelines/{pipeline_id}/tasks", "查询流水线构建历史"],
  ["直接构建", "POST", "/api/build-with-config", "按仓库配置构建"],
  ["直接构建", "POST", "/api/build-from-source", "从 Git 源码构建"],
  ["直接构建", "POST", "/api/build-from-local", "上传本地工作区构建"],
  ["任务与日志", "GET", "/api/build-tasks", "列出构建任务"],
  ["任务与日志", "GET", "/api/build-tasks/{task_id}", "查询构建状态"],
  ["任务与日志", "GET", "/api/build-tasks/{task_id}/logs", "跟踪构建日志"],
  ["任务与日志", "POST", "/api/build-tasks/{task_id}/stop", "停止构建"],
  ["任务与日志", "POST", "/api/build-tasks/{task_id}/retry", "重试构建"],
  ["制品", "GET", "/api/pipelines/{pipeline_id}/artifacts", "查询构建制品"],
  ["制品", "GET", "/api/pipelines/{pipeline_id}/artifacts/{artifact_id}/verify", "校验制品"],
  ["制品", "GET", "/api/pipelines/{pipeline_id}/artifacts/{artifact_id}/download", "下载制品文件"],
];
const methods = { GET: "bg-blue-50 text-blue-700", POST: "bg-emerald-50 text-emerald-800" };
const query = ref("");
const group = ref("");
const method = ref("");
const schema = shallowRef(null);
const error = ref("");
const busy = ref(false);

function deref(item) {
  return item?.$ref ? schema.value.components?.schemas?.[item.$ref.split("/").pop()] || item : item || {};
}
function typeName(item) {
  const node = deref(item);
  if (node.enum?.length) return node.enum.join(" / ");
  return node.anyOf?.filter(i => i.type !== "null").map(typeName).join(" / ") ||
    (node.items ? typeName(node.items) + "[]" : node.format || node.type || "object");
}
function fields(row) {
  const entries = (row.parameters || []).map(p => ({ ...p, type: typeName(p.schema) }));
  const content = row.requestBody?.content;
  if (!content) return entries;
  const raw = deref(Object.values(content)[0]?.schema);
  const body = deref(raw.anyOf?.find(i => i.type !== "null") || raw);
  if (!body.properties) {
    entries.push({ name: "请求体", in: "body", type: typeName(body), required: row.requestBody.required, description: raw.description });
  }
  for (const [name, field] of Object.entries(body.properties || {})) {
    entries.push({ name, in: "body", type: typeName(field), required: body.required?.includes(name), description: field.description });
  }
  return entries;
}
const entries = computed(() => {
  if (!schema.value) return [];
  return guide.flatMap(([category, method, path, title]) => {
    const item = schema.value.paths[path]?.[method.toLowerCase()];
    return item ? [{ ...item, method, path, category, title }] : [];
  });
});
const categories = computed(() => [...new Set(entries.value.map(i => i.category))]);
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  return entries.value.filter(i => (!group.value || i.category === group.value) && (!method.value || i.method === method.value)
    && [i.path,i.method,i.category,i.title,i.summary,i.description].join(" ").toLowerCase().includes(q));
});
async function load() {
  busy.value = true;
  error.value = "";
  try {
    const { data } = await axios.get("/openapi.json", { params: { v: Date.now() } });
    if (!data?.paths) throw Error();
    schema.value = data;
  } catch {
    error.value = "无法读取服务端 OpenAPI 文档，请检查 /openapi.json 后重试";
  } finally { busy.value = false; }
}
async function copy(path) {
  if (await copyToClipboard(path)) toastSuccess("已复制接口路径");
  else toastError("复制失败");
}
onMounted(load);
</script>

<template>
  <div class="min-w-0 space-y-4">
    <div class="panel space-y-4 p-4">
      <div class="flex flex-wrap items-center gap-3">
        <h2 class="font-semibold">常用构建接口</h2>
        <span class="text-sm tabular-nums text-muted-foreground">共 {{ filtered.length }} 个</span>
        <Button size="sm" variant="outline" class="ml-auto" :disabled="busy" @click="load"><AppIcon name="sync-alt" :spin="busy" />刷新</Button>
      </div>
      <div class="grid min-w-0 gap-2 @min-[43rem]/workspace:grid-cols-[1fr_11rem_9rem]">
        <Input v-model="query" type="search" placeholder="搜索接口路径、用途或模块" aria-label="搜索接口" />
        <NativeSelect v-model="group" aria-label="接口模块">
          <option value="">全部模块</option>
          <option v-for="g in categories" :key="g">{{ g }}</option>
        </NativeSelect>
        <NativeSelect v-model="method" aria-label="请求方法">
          <option value="">全部方法</option>
          <option v-for="m in Object.keys(methods).filter(m => entries.some(i => i.method === m))" :key="m">{{ m }}</option>
        </NativeSelect>
      </div>
      <p class="text-xs leading-5 text-muted-foreground">
        先查流水线，用 pipeline_id 触发构建，再用返回的 task_id 查询状态和日志。构建完成后，可按流水线查询和下载制品。
        使用 Bearer 令牌或配置
        <RouterLink to="/app/user-center?tab=appkeys" class="text-primary">CLI 认证</RouterLink>。触发和重试会实际执行构建，请先核对推送和回调配置。
      </p>
    </div>
    <AlertBanner :message="error" />
    <p v-if="busy" role="status">正在读取接口…</p>
    <EmptyState v-else-if="!filtered.length && !error" message="没有匹配的接口" />
    <div v-if="filtered.length" class="panel divide-y">
      <details v-for="row in filtered" :key="row.method + row.path" class="group min-w-0 text-sm [overflow-wrap:anywhere]">
        <summary class="flex cursor-pointer list-none items-start gap-3 px-4 py-3 hover:bg-muted/50">
          <span class="w-16 shrink-0 rounded py-1 text-center font-mono text-xs font-semibold" :class="methods[row.method]">{{ row.method }}</span>
          <span class="grid min-w-0 flex-1 gap-1 @min-[52rem]/workspace:grid-cols-[1.3fr_1fr]">
            <code class="pt-0.5 text-xs leading-5">{{ row.path }}</code>
            <span class="text-muted-foreground">{{ row.title }}</span>
          </span>
          <AppIcon name="chevron-down" class="mt-1 shrink-0 group-open:rotate-180" />
        </summary>
        <div class="space-y-3 bg-muted/40 p-4">
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <strong>{{ row.category }}</strong>
            <code v-if="row.requestBody">{{ Object.keys(row.requestBody.content || {}).join(", ") }}</code>
            <Button size="sm" variant="outline" class="ml-auto" @click="copy(row.path)">复制路径</Button>
          </div>
          <p v-if="row.description && row.description !== row.title" class="whitespace-pre-wrap">{{ row.description }}</p>
          <dl class="divide-y">
            <div v-for="field in fields(row)" :key="field.in + field.name" class="grid gap-1 py-2 @min-[42rem]/workspace:grid-cols-[12rem_10rem_1fr]">
              <dt class="font-mono text-xs">{{ field.name }} <span v-if="field.required" class="text-red-600">必填</span></dt>
              <dd class="text-xs text-muted-foreground">{{ field.in }} · {{ field.type }}</dd>
              <dd class="text-xs">{{ field.description }}</dd>
            </div>
          </dl>
          <p v-if="row.responses" class="text-xs text-muted-foreground">响应状态码 {{ Object.keys(row.responses).join("、") }}</p>
        </div>
      </details>
    </div>
  </div>
</template>
