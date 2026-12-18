<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, Copy, Link2, Pencil, Play, RefreshCw, Terminal } from "lucide-vue-next";
import axios from "axios";
import DeployTargetHost from "./DeployTargetHost.vue";
import Button from "@/components/ui/button/Button.vue";
import Badge from "@/components/ui/badge/Badge.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import PaginationBar from "@/components/ui/PaginationBar.vue";
import { useTeamStore } from "@/stores/team";
import { deployConfigLocation, deploymentLocation } from "@/composables/useTaskNavigation";
import { formatDateTime } from "@/utils/pipelineDisplay";
import { copyToClipboard } from "@/utils/clipboard";
import { toastSuccess, toastError } from "@/utils/notify";

const props = defineProps({ configId: { type: String, required: true }, allowHistory: Boolean });
defineEmits(["edit", "copy", "execute"]);
const route = useRoute();
const router = useRouter();
const team = useTeamStore();
const item = shallowRef(null);
const error = ref("");
const historyError = ref("");
const runs = ref([]);
const loading = ref(false);
const total = ref(0);
const summary = ref(null);
const pageSize = 10;
const page = computed(() => Math.max(1, Number.parseInt(route.query.page, 10) || 1));
const history = computed(() => props.allowHistory && route.query.tab === "history");
const targets = computed(() => {
  const rows = item.value?.config?.targets;
  if (!Array.isArray(rows)) return [];
  return rows.filter(Boolean);
});
const statuses = { completed: ["成功", "success"], failed: ["失败", "danger"], stopped: ["已停止", "default"],
  pending: ["等待中", "warning"], running: ["进行中", "info"] };
let configRequest, historyRequest;

function back() {
  if (/^\/app\/deploy(?:\?|$)/.test(router.options.history.state.back || "")) router.back();
  else router.replace("/app/deploy");
}

function changePage(value) {
  router.replace({ query: { ...route.query, page: value > 1 ? value : undefined } });
}

async function copyPage() {
  const location = deployConfigLocation(props.configId, history.value ? "history" : "config");
  if (history.value && page.value > 1) location.query.page = page.value;
  if (team.activeTeamId) location.query.team_id = team.activeTeamId;
  const url = new URL(router.resolve(location).href, window.location.origin);
  if (await copyToClipboard(url.href)) toastSuccess("页面链接已复制，访问时需要登录");
  else toastError("请复制浏览器地址栏中的链接");
}

async function reload() {
  configRequest?.abort();
  error.value = "";
  if (!/^[\w-]+$/.test(props.configId)) {
    error.value = "部署配置 ID 无效。";
    return;
  }
  configRequest = new AbortController();
  const { signal } = configRequest;
  try {
    const { data } = await axios.get("/api/deploy-tasks/" + encodeURIComponent(props.configId), { signal, timeout: 30000 });
    if (signal.aborted) return;
    const task = data.task;
    if (task?.task_id !== props.configId) throw new Error("Invalid response");
    // 旧接口也接受执行 ID，不能把一次执行当成可再次触发的配置。
    if (Object.hasOwn(task, "deploy_config_id")) {
      await router.replace(deploymentLocation(task.task_id));
      return;
    }
    item.value = task;
  } catch (e) {
    if (signal.aborted) return;
    item.value = null;
    error.value = e.response?.status === 403 ? "无权访问这份部署配置。" :
      e.response?.status === 404 ? "部署配置不存在或已删除。" : "部署配置加载失败。";
  }
}

async function loadHistory() {
  historyRequest?.abort();
  historyError.value = "";
  runs.value = [];
  summary.value = null;
  total.value = 0;
  if (!history.value || !item.value) return;
  historyRequest = new AbortController();
  const { signal } = historyRequest;
  loading.value = true;
  try {
    const { data } = await axios.get("/api/deploy-tasks/" + encodeURIComponent(props.configId) + "/history", {
      params: { team_id: team.activeTeamId, page: page.value, page_size: pageSize },
      signal, timeout: 30000,
    });
    if (signal.aborted) return;
    runs.value = data.tasks || [];
    total.value = data.total || 0;
    summary.value = data;
  } catch (e) {
    if (!signal.aborted) historyError.value = "无法加载执行历史，请检查团队权限或重试。";
  } finally {
    if (!signal.aborted) loading.value = false;
  }
}

watch([item, history, page], loadHistory);
reload();
defineExpose({ reload });
onBeforeUnmount(() => {
  configRequest?.abort();
  historyRequest?.abort();
});
</script>

<template>
  <div class="space-y-4" data-deploy-config>
    <div class="flex flex-wrap items-center justify-between gap-2">
      <Button variant="ghost" size="sm" class="-ml-2" @click="back"><ArrowLeft />返回部署管理</Button>
      <Button variant="outline" size="sm" @click="copyPage"><Link2 />复制页面链接</Button>
    </div>
    <AlertBanner :message="error" />
    <Button v-if="error" variant="outline" size="sm" @click="reload">重试加载</Button>
    <p v-else-if="!item" role="status" class="text-sm text-muted-foreground">正在加载部署配置…</p>
    <template v-else>
      <section class="space-y-3 panel p-4 sm:p-5">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h2 class="min-w-0 break-all text-base font-semibold">{{ item.app_name || item.config?.app?.name || "部署配置" }}</h2>
          <div class="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" @click="$emit('edit',item)"><Pencil />编辑</Button>
            <Button variant="outline" size="sm" @click="$emit('copy',item)"><Copy />克隆</Button>
            <Button size="sm" @click="$emit('execute',item)"><Play />触发部署</Button>
          </div>
        </div>
        <div class="flex flex-wrap gap-x-6 gap-y-1 break-all text-xs text-muted-foreground">
          <span>配置 ID <code>{{ configId }}</code></span>
          <span>创建时间 {{ formatDateTime(item.status?.created_at) }}</span>
        </div>
        <div v-if="item.flow_sources?.length" class="flex flex-wrap items-center gap-2 text-sm">
          关联流水线
          <Button v-for="source in item.flow_sources" :key="source.pipeline_id" as="RouterLink"
            :to="{name:'pipeline-detail',params:{pipelineId:source.pipeline_id},query:{tab:'flow'}}" size="sm" variant="outline">
            <Link2 /> {{ source.name }} · {{ source.webhook ? "构建后回调" : "仅预演" }}
          </Button>
        </div>
        <div v-if="targets.length" class="flex flex-wrap items-center gap-2 text-sm">
          目标主机
          <DeployTargetHost v-for="(target,i) in targets" :key="i" :target="target" />
        </div>
      </section>
      <nav class="flex flex-wrap gap-2 border-b pb-2" aria-label="部署配置详情">
        <Button as="RouterLink" replace :to="deployConfigLocation(configId)" :variant="history ? 'ghost' : 'secondary'" size="sm">配置信息</Button>
        <Button v-if="allowHistory" as="RouterLink" replace :to="deployConfigLocation(configId,'history')" :variant="history ? 'secondary' : 'ghost'" size="sm">执行历史</Button>
      </nav>
      <section v-if="history" class="space-y-3">
        <div class="flex items-center justify-between text-sm text-muted-foreground">
          <span v-if="summary && !historyError">
            {{ summary.restricted ? '可查看' : '累计触发' }} {{ summary.execution_count }} 次
            <span v-if="summary.summary_only"> · 有明细 {{ total }} 次</span>
          </span>
          <span v-else>执行记录</span>
          <Button variant="outline" size="sm" :disabled="loading" @click="loadHistory"><RefreshCw />刷新</Button>
        </div>
        <AlertBanner :message="historyError" />
        <p v-if="loading" role="status" class="text-sm">正在读取执行记录…</p>
        <div v-else-if="!historyError && summary?.summary_only" class="rounded-xl border border-primary/15 bg-primary/5 p-4 text-sm">
          {{ summary.summary_only }} 次仅保留了累计计数，无法确认执行结果或查看日志。
          <p v-if="summary.last_executed_at" class="mt-1 text-muted-foreground">最近触发 {{ formatDateTime(summary.last_executed_at) }}</p>
        </div>
        <p v-else-if="!historyError && !runs.length" class="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">当前团队暂无可查看的执行记录</p>
        <div v-for="run in runs" :key="run.task_id" class="panel flex flex-wrap items-center gap-3 p-4 text-sm">
          <Badge v-if="run.source === 'trigger'" variant="secondary">结果未知</Badge>
          <Badge v-else :variant="statuses[run.status]?.[1]">{{ statuses[run.status]?.[0] || run.status }}</Badge>
          <span>{{ formatDateTime(run.created_at) }}</span>
          <code class="text-muted-foreground">{{ run.task_id.slice(0,8) }}</code>
          <span v-if="run.source !== 'task'" class="ml-auto text-muted-foreground">
            {{ run.source === 'archive' ? '执行摘要 · 日志已过期' : '仅有触发记录 · 无执行日志' }}
          </span>
          <Button v-else as="RouterLink" :to="deploymentLocation(run.task_id)" variant="outline" size="sm" class="ml-auto"><Terminal />查看日志</Button>
        </div>
        <PaginationBar v-if="total > pageSize" :page="page" :page-size="pageSize" :total="total"
          :total-pages="Math.ceil(total / pageSize)" @update:page="changePage" />
      </section>
      <pre v-else class="max-h-[65dvh] overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-950 p-4 text-xs leading-relaxed text-slate-100 sm:text-sm">{{ item.config_content || JSON.stringify(item.config, null, 2) }}</pre>
    </template>
  </div>
</template>
