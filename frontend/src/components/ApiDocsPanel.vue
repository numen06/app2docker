<script setup>
import { computed, ref, shallowRef, watch, onMounted } from "vue";
import axios from "axios";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import EmptyState from "@/components/ui/EmptyState.vue";
import PaginationBar from "@/components/ui/PaginationBar.vue";
import { copyToClipboard } from "@/utils/clipboard";
import { toastSuccess, toastError } from "@/utils/notify";

const groups = {
  "主机接入": ["host-join"],
  "主机与客户端": ["hosts","agent-hosts","agent-secrets","host-groups","ws"],
  "部署管理": ["deploy-tasks","deploy-configs","parse-compose"],
  "流水线": ["pipelines","pipeline-credentials","pipeline-groups","webhook"],
  "任务与构建": ["tasks","build-tasks","task-queue","upload","build-from-source","build-with-config","build-from-local","docker-build","get-logs","parse-dockerfile-services","suggest-image-name"],
  "镜像与仓库": ["registries","exports","export-image","export-tasks","migration-tasks","docker"],
  "源码与资源": ["git-config","git-sources","verify-git-repo","resource-packages","templates","project-types","list-templates","template-params"],
  "团队与权限": ["teams","admin","users","roles","permissions","team-approval-requests"],
  "账号与认证": ["login","logout","auth","user","register","change-password"],
  "日志与消息": ["operation-logs","messages"],
};
const methods = { GET:"bg-blue-50 text-blue-700", POST:"bg-emerald-50 text-emerald-800",
  PUT:"bg-amber-50 text-amber-800", PATCH:"bg-orange-50 text-orange-800", DELETE:"bg-red-50 text-red-700",
  WS:"bg-violet-50 text-violet-700", HEAD:"bg-muted", OPTIONS:"bg-muted" };
const query = ref("");
const group = ref("");
const method = ref("");
const page = ref(1);
const pageSize = 15;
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
  const body = deref(Object.values(content)[0]?.schema);
  for (const [name, field] of Object.entries(body.properties || {})) {
    entries.push({ name, in: "body", type: typeName(field), required: body.required?.includes(name), description: field.description });
  }
  return entries;
}
const entries = computed(() => {
  if (!schema.value) return [];
  const result = [];
  for (const [path, operations] of Object.entries(schema.value.paths)) {
    if (!path.startsWith("/api/")) continue;
    const key = path.split("/")[2];
    const category = Object.keys(groups).find(k => groups[k].includes(key)) || "系统与其他";
    for (const [verb, item] of Object.entries(operations)) {
      const method = verb.toUpperCase();
      if (!methods[method]) continue;
      const description = item.description || "";
      const title = /[\u4e00-\u9fa5]/.test(item.summary) ? item.summary : description.split("\n")[0] || item.summary;
      result.push({ ...item, path, method, category, title, description });
    }
  }
  // WebSocket routes are outside the OpenAPI HTTP schema.
  result.push({ method: "WS", path: "/api/ws/agent", category: "主机与客户端", title: "Rust Agent 长连接",
    description: "使用 WSS 连接，客户端通过 X-App2Docker-Token 请求头认证。接入命令会自动配置连接参数。", parameters: [] });
  return result;
});
const categories = computed(() => [...new Set(entries.value.map(i => i.category))]);
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  return entries.value.filter(i => (!group.value || i.category === group.value) && (!method.value || i.method === method.value)
    && [i.path,i.method,i.category,i.summary,i.description].join(" ").toLowerCase().includes(q));
});
const visible = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize));
watch([query, group, method], () => { page.value = 1; });
async function load() {
  busy.value = true;
  error.value = "";
  try {
    const { data } = await axios.get("/openapi.json", { params: { v: Date.now() } });
    if (!data?.paths) throw Error();
    schema.value = data;
    page.value = 1;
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
        <h2 class="font-semibold">接口目录</h2>
        <span class="text-sm tabular-nums text-muted-foreground">共 {{ filtered.length }} 个</span>
        <a href="/openapi.json" target="_blank" rel="noopener" class="ml-auto text-sm text-primary">OpenAPI JSON</a>
        <Button size="sm" variant="outline" :disabled="busy" @click="load"><AppIcon name="sync-alt" :spin="busy" />刷新</Button>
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
        HTTP 接口来自当前服务的 OpenAPI 文档，另列 Agent WebSocket。一般接口使用 Bearer 令牌或 X-API-Key，团队接口需指定 team_id。接入命令使用一次性接入码。
        <RouterLink to="/app/user-center?tab=appkeys" class="text-primary">CLI 认证</RouterLink>
      </p>
    </div>
    <AlertBanner :message="error" />
    <p v-if="busy" role="status">正在读取接口…</p>
    <EmptyState v-else-if="!visible.length && !error" message="没有匹配的接口" />
    <div v-if="visible.length" class="panel divide-y">
      <details v-for="row in visible" :key="row.method + row.path" class="group min-w-0 text-sm [overflow-wrap:anywhere]">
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
    <PaginationBar :page="page" :page-size="pageSize" :total="filtered.length" :total-pages="Math.ceil(filtered.length/pageSize)" @update:page="page = $event" />
  </div>
</template>
