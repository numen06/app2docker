<template>
  <div class="min-w-0 space-y-4" data-task-detail>
    <div class="flex flex-wrap items-center justify-between gap-2">
      <Button variant="ghost" size="sm" class="-ml-2" @click="back">
        <ArrowLeft />{{ backLabel }}
      </Button>
      <div class="flex flex-wrap gap-2">
        <Button v-if="pipeline" as="RouterLink" :to="pipeline" variant="outline" size="sm">
          <History />历史构建
        </Button>
        <Button variant="outline" size="sm" @click="copyPage"><Link2 />复制页面链接</Button>
      </div>
    </div>
    <AlertBanner :message="error" />
    <Button v-if="error" variant="outline" size="sm" :disabled="refreshingLogs" @click="refreshLogs">重试加载</Button>
    <p v-if="!task && !error" class="p-6 text-sm text-muted-foreground" role="status">正在加载任务…</p>
    <template v-if="task">
      <section class="min-w-0 space-y-3 rounded-xl border bg-card p-4 text-card-foreground">
        <div class="flex flex-wrap items-center gap-2">
          <Badge :variant="statusVariant" role="status">{{ getStatusText(task.status) }}</Badge>
          <h2 class="min-w-0 break-all text-base font-semibold">{{ target }}</h2>
        </div>
        <dl class="grid grid-cols-2 gap-x-4 gap-y-3 text-sm lg:grid-cols-4">
          <div v-for="[label, value] in metadata" :key="label" class="min-w-0">
            <dt class="mb-1 text-xs text-muted-foreground">{{ label }}</dt>
            <dd class="break-all tabular-nums">{{ value }}</dd>
          </div>
        </dl>
        <div class="flex flex-wrap gap-x-2 text-xs text-muted-foreground">
          <span>任务 ID</span><code class="select-all break-all">{{ task.task_id }}</code>
        </div>
        <pre v-if="task.error" class="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-md bg-destructive/10 p-3 text-xs text-destructive">{{ task.error }}</pre>
      </section>

      <nav class="flex flex-wrap gap-1 border-b pb-2" :aria-label="deployment ? '部署详情' : '构建详情'">
        <Button v-for="[key, label] in tabs" :key="key" as="RouterLink" replace :to="detailLocation(taskId, key)"
          :aria-current="tab === key ? 'page' : undefined" :variant="tab === key ? 'secondary' : 'ghost'" size="sm">{{ label }}</Button>
      </nav>
      <section v-show="tab === 'logs'" class="min-w-0 space-y-3">
        <div class="flex flex-wrap items-center gap-1.5">
          <Button variant="outline" size="sm" :disabled="refreshingLogs" @click="refreshLogs"><RefreshCw />刷新</Button>
          <Button variant="outline" size="sm" :aria-pressed="autoScroll" @click="toggleAutoScroll">
            <Pause v-if="autoScroll" /><Play v-else />{{ autoScroll ? '暂停滚动' : '自动滚动' }}
          </Button>
          <Button variant="outline" size="sm" :disabled="!logs" @click="copyLogs"><Copy />复制</Button>
          <Button variant="outline" size="sm" :disabled="downloadingLogs" @click="downloadLogs"><Download />下载</Button>
          <Button variant="outline" size="sm" :disabled="sharingLogLink" @click="copyPublicLogLink"><Link2 />免登录链接</Button>
          <Button variant="ghost" size="sm" @click="scrollToTop">到顶</Button>
          <Button variant="ghost" size="sm" @click="scrollToBottom">到底</Button>
          <span v-if="isTaskRunning" class="text-xs text-muted-foreground">自动刷新中</span>
        </div>
        <pre ref="logContainer" tabindex="0" aria-label="任务日志"
          class="h-[max(45dvh,calc(100dvh-27rem))] min-h-52 max-w-full overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100 sm:p-4 sm:text-sm">{{ logs || '暂无日志' }}</pre>
      </section>
      <section v-if="tab === 'config'" class="space-y-3">
        <Button v-if="configText" variant="outline" size="sm" @click="copyConfig"><Copy />{{ deployment ? "复制配置" : "复制 JSON" }}</Button>
        <pre v-if="configText" class="max-h-[65dvh] overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-950 p-4 text-xs text-slate-100 sm:text-sm">{{ configText }}</pre>
        <p v-else-if="!tabError" class="text-sm text-muted-foreground">正在读取配置…</p>
      </section>
      <section v-if="tab === 'trace'" class="rounded-lg border p-4">
        <RunTrace v-if="trace" :task="trace" @attempts="showAttempts" />
        <p v-else-if="!tabError" class="text-sm text-muted-foreground">正在读取运行记录…</p>
      </section>
      <AlertBanner :message="tabError" />
      <Button v-if="tabError" variant="outline" size="sm" @click="loadTab">重新加载</Button>
    </template>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, Copy, Download, History, Link2, Pause, Play, RefreshCw } from "lucide-vue-next";
import axios from "axios";
import { taskLocation, deploymentLocation } from "@/composables/useTaskNavigation";
import { fileModes } from "@/utils/fileCI";
import { formatDateTime } from "@/utils/pipelineDisplay";
import { toastSuccess, toastError, toastApiError } from "@/utils/notify";
import { copyToClipboard } from "@/utils/clipboard";
import { triggerBrowserDownload } from "@/utils/download";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import Badge from "@/components/ui/badge/Badge.vue";
import Button from "@/components/ui/button/Button.vue";
import RunTrace from "@/components/pipeline/detail/RunTrace.vue";

const props = defineProps({
  taskId: { type: String, required: true },
  deployment: Boolean,
  allowConfig: Boolean,
  allowPipeline: Boolean,
});
const detailLocation = props.deployment ? deploymentLocation : taskLocation;
const route = useRoute();
const router = useRouter();
const task = shallowRef(null);
const error = ref("");
const tabError = ref("");
const trace = shallowRef(null);
const configText = ref("");
const logContainer = ref(null);
const autoScroll = ref(true);
const refreshingLogs = ref(false);
const downloadingLogs = ref(false);
const sharingLogLink = ref(false);
const isTaskRunning = computed(() => ["pending", "queued", "running"].includes(task.value?.status));
const logs = computed(() => task.value?.logs?.join("") || "");
const ci = computed(() => task.value?.task_config?.ci);
const pipeline = computed(() => props.allowPipeline && task.value?.pipeline_id
  ? { name: "pipeline-history", params: { pipelineId: task.value.pipeline_id } } : null);
const tabs = computed(() => [
  ["logs", props.deployment ? "部署日志" : "构建日志"],
  ...(pipeline.value && ci.value?.run_id ? [["trace", "运行追踪"]] : []),
  ...(props.allowConfig ? [["config", props.deployment ? "执行配置" : "配置 JSON"]] : []),
]);
const tab = computed(() => tabs.value.find(([key]) => key === route.query.tab)?.[0] || "logs");
const previous = router.options.history.state.back || "";
const previousLabel = /^\/app\/deploy\/[^/]+(?:\?|$)/.test(previous) ? "返回部署配置"
  : /^\/app\/tasks(?:\?|$)/.test(previous) ? "返回任务管理"
  : /^\/app\/pipeline\/[^/]+\/history(?:\?|$)/.test(previous) ? "返回历史构建"
  : /^\/app\/pipeline(?:\?|$)/.test(previous) ? "返回流水线" : "";
const backLabel = computed(() => previousLabel || (props.allowConfig ? "任务管理" : "流水线"));
function back() {
  if (previousLabel) router.back();
  else router.replace(props.allowConfig ? "/app/tasks" : "/app/pipeline");
}
function showAttempts(run) {
  router.push({ ...pipeline.value, query: { run } });
}
const target = computed(() => {
  const t = task.value;
  if (props.deployment) {
    const config = t.task_config?.config;
    return config?.app?.name || config?.app_name || t.image || "部署任务";
  }
  const mode = fileModes[ci.value?.project || t.project_type || (t.tag === "ci" ? t.image : "")];
  return mode || [t.image, t.tag].filter(Boolean).join(":") || "构建任务";
});
const statusVariant = computed(() => ({
  completed: "success", running: "info", failed: "danger", stopped: "warning",
})[task.value.status] || "default");
function deploymentTargets(config) {
  if (Array.isArray(config?.target_names) && config.target_names.length) return config.target_names.join("、");
  const targets = config?.targets || config?.config?.targets;
  return Array.isArray(targets) ? targets.map(t => typeof t === "string" ? t : t?.name || t?.host_name || t?.agent?.name).filter(Boolean).join("、") : "";
}

const metadata = computed(() => {
  const t = task.value;
  const start = t.started_at || t.created_at;
  return [
    ["创建时间", formatDateTime(t.created_at)],
    ["发起人", t.created_by_username || ci.value?.actor || t.trigger_source || "—"],
    ["镜像标签", props.deployment && (t.task_config?.tag || t.tag)],
    ["部署目标", props.deployment && deploymentTargets(t.task_config)],
    ["分支或引用", ci.value?.ref || t.branch],
    ["提交", ci.value?.commit?.slice(0, 12)],
    ["开始时间", t.started_at && formatDateTime(t.started_at)],
    ["结束时间", t.completed_at && formatDateTime(t.completed_at)],
    ["耗时", t.completed_at && start && calculateDuration(start, t.completed_at)],
  ].filter(([, v]) => v);
});

const controller = new AbortController();
const api = "/api/build-tasks/" + encodeURIComponent(props.taskId);
let timer, tabRequest;
function message(e, fallback) {
  if (e.response?.status === 403) return "当前团队无权查看，请核对账号和团队。";
  if (e.response?.status === 404) return "任务不存在或已删除。";
  return fallback;
}

async function refreshLogs() {
  if (refreshingLogs.value || controller.signal.aborted) return;
  if (!/^[\w-]+$/.test(props.taskId)) {
    error.value = "任务 ID 无效。";
    return;
  }
  clearTimeout(timer);
  refreshingLogs.value = true;
  try {
    // 任务详情已含完整日志，一次请求同时取得状态和最后一段输出。
    const { data } = await axios.get(api, { signal: controller.signal, timeout: 30000 });
    if (controller.signal.aborted) return;
    if (data?.task_id !== props.taskId || !Array.isArray(data.logs)) throw new Error("invalid response");
    if ((data.task_type === "deploy") !== props.deployment) {
      await router.replace((props.deployment ? taskLocation : deploymentLocation)(props.taskId, route.query.tab));
      return;
    }
    error.value = "";
    task.value = data;
  } catch (e) {
    if (controller.signal.aborted) return;
    if ([401, 403, 404].includes(e.response?.status)) task.value = null;
    error.value = message(e, "任务加载失败，请稍后重试。");
  } finally {
    refreshingLogs.value = false;
    if (!controller.signal.aborted && isTaskRunning.value) timer = setTimeout(refreshLogs, 2000);
  }
}

async function loadTab() {
  tabRequest?.abort();
  tabError.value = "";
  if (!task.value || tab.value === "logs") return;
  tabRequest = new AbortController();
  const { signal } = tabRequest;
  try {
    if (tab.value === "config") {
      if (configText.value) return;
      if (props.deployment) {
        // 执行时保存的快照可能与现在的部署配置不同。
        const snapshot = task.value.task_config;
        configText.value = snapshot?.config_content || (snapshot?.config ? JSON.stringify(snapshot.config, null, 2) : "");
        if (!configText.value) tabError.value = "本次部署没有保存配置快照。";
        return;
      }
      const { data } = await axios.get(api + "/config", { signal, timeout: 30000 });
      if (!signal.aborted) configText.value = JSON.stringify(data, null, 2);
    } else {
      const { data } = await axios.get("/api/pipelines/" + encodeURIComponent(task.value.pipeline_id) + "/tasks", {
        params: { search: props.taskId, page: 1, page_size: 100 }, signal, timeout: 30000,
      });
      if (signal.aborted) return;
      trace.value = data.tasks?.find(t => t.task_id === props.taskId && t.ci?.run_id);
      if (!trace.value) tabError.value = "未找到这次构建的运行记录。";
    }
  } catch (e) {
    if (!signal.aborted) tabError.value = message(e, "读取失败，请稍后重试。");
  } finally {
    if (!signal.aborted) tabRequest = null;
  }
}

// 切换页签才取消旧请求。日志轮询不能中断尚未返回的配置或追踪请求。
watch([() => Boolean(task.value), tab], loadTab);
watch(task, (current, previous) => {
  if (current && previous && tab.value === "trace" && (!isTaskRunning.value || !tabRequest)) loadTab();
});
watch([logs, tab], () => {
  if (autoScroll.value && tab.value === "logs") scrollToBottom();
});
onMounted(refreshLogs);
onBeforeUnmount(() => {
  clearTimeout(timer);
  controller.abort();
  tabRequest?.abort();
});

async function copyPage() {
  const location = detailLocation(props.taskId, tab.value);
  if (task.value?.team_id) location.query.team_id = task.value.team_id;
  const url = new URL(router.resolve(location).href, window.location.origin);
  if (await copyToClipboard(url.href)) toastSuccess("页面链接已复制，访问时需要登录");
  else toastError("请复制浏览器地址栏中的链接");
}
async function copyConfig() {
  if (await copyToClipboard(configText.value)) toastSuccess("配置已复制");
  else toastError("请手动选择并复制配置");
}
function scrollToTop() {
  autoScroll.value = false;
  if (logContainer.value) logContainer.value.scrollTop = 0;
}

function scrollToBottom() {
  nextTick(() => {
    if (logContainer.value) logContainer.value.scrollTop = logContainer.value.scrollHeight;
  });
}

function toggleAutoScroll() {
  autoScroll.value = !autoScroll.value;
  if (autoScroll.value) scrollToBottom();
}

async function copyLogs() {
  const success = await copyToClipboard(logs.value);
  success ? toastSuccess("日志已复制到剪贴板") : toastError("复制失败，请手动选择文本复制");
}

function safeFilenamePart(value, fallback) {
  const cleaned = String(value || fallback)
    .trim()
    .replace(/[\\/:*?"<>|\s]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 80);
  return cleaned || fallback;
}

function buildTaskLogFilename(task) {
  const image = safeFilenamePart(task?.image, "task");
  const tag = safeFilenamePart(task?.tag, "latest");
  const shortId = safeFilenamePart(task?.task_id?.substring(0, 8), "unknown");
  return `build-task-${image}-${tag}-${shortId}.log`;
}

function downloadLogs() {
  if (!task.value?.task_id) {
    toastError("任务ID不存在");
    return;
  }
  if (downloadingLogs.value) return;

  downloadingLogs.value = true;
  try {
    triggerBrowserDownload(
      `/api/build-tasks/${task.value.task_id}/logs`,
      buildTaskLogFilename(task.value)
    );
  } catch (err) {
    toastApiError(err, "下载日志失败");
    downloadingLogs.value = false;
    return;
  }
  setTimeout(() => {
    downloadingLogs.value = false;
  }, 500);
}

async function copyPublicLogLink() {
  if (!task.value?.task_id) {
    toastError("任务ID不存在");
    return;
  }
  if (sharingLogLink.value) return;

  sharingLogLink.value = true;
  try {
    const res = await axios.post(
      `/api/build-tasks/${task.value.task_id}/logs/share-link`
    );
    const path = res.data?.url;
    if (!path) {
      toastError("生成日志访问链接失败");
      return;
    }
    const url = new URL(path, window.location.origin).toString();
    const success = await copyToClipboard(url);
    if (success) {
      toastSuccess("免登录日志链接已复制");
    } else {
      toastError("复制失败，请手动复制链接");
    }
  } catch (err) {
    toastApiError(err, "生成日志访问链接失败");
  } finally {
    sharingLogLink.value = false;
  }
}

function getStatusText(status) {
  const map = {
    failed:"任务失败",
    completed:"任务成功",
    stopped:"任务已停止",
    running:"任务进行中",
    pending:"等待中",
    queued:"排队中",
  };
  return map[status] ||"未知状态";
}

function calculateDuration(startTime, endTime) {
  if (!startTime || !endTime) return"-";
  const diff = Math.floor((new Date(endTime) - new Date(startTime)) / 1000);
  const hours = Math.floor(diff / 3600);
  const minutes = Math.floor((diff % 3600) / 60);
  const seconds = diff % 60;
  if (hours > 0) return `${hours}小时${minutes}分钟${seconds}秒`;
  if (minutes > 0) return `${minutes}分钟${seconds}秒`;
  return `${seconds}秒`;
}

</script>
