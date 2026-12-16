<template>
  <FormDialog
    :model-value="modelValue"
    :title="logTitle"
    icon="list-alt"
    size="2xl"
    @update:model-value="onClose"
  >
    <div
      v-if="task"
      class="-mt-2 mb-3 rounded-md border px-3 py-2 text-sm"
      :class="headerBannerClass(task.status)"
    >
      <AppIcon :name="getStatusIcon(task.status)" class="mr-1" :spin="task.status === 'running'" />
      {{ getStatusText(task.status) }}
      <Badge v-if="isTaskRunning" class="ml-2">
        <AppIcon  name="spinner" class="mr-1" spin /> 运行中
      </Badge>
    </div>

    <div class="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
      <div class="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" size="sm" :disabled="refreshingLogs" @click="refreshLogs">
          <AppIcon name="sync-alt" /> 刷新
        </Button>
        <Button type="button" variant="outline" size="sm" @click="toggleAutoScroll">
          <AppIcon :name="autoScroll ? 'pause' : 'play'" />
          {{ autoScroll ?"暂停滚动" :"自动滚动" }}
        </Button>
        <Button type="button" variant="outline" size="sm" @click="copyLogs">
          <AppIcon  name="copy" /> 复制
        </Button>
        <Button type="button" variant="outline" size="sm" :disabled="downloadingLogs || !task?.task_id" @click="downloadLogs">
          <AppIcon  name="download" />
          <AppIcon v-if="downloadingLogs" name="spinner" spin />
          下载
        </Button>
        <Button type="button" variant="outline" size="sm" :disabled="sharingLogLink || !task?.task_id" @click="copyPublicLogLink">
          <AppIcon  name="link" />
          <AppIcon v-if="sharingLogLink" name="spinner" spin />
          免登录链接
        </Button>
        <Button type="button" variant="outline" size="sm" @click="scrollToTop">到顶</Button>
        <Button type="button" variant="outline" size="sm" @click="scrollToBottom">到底</Button>
        <span v-if="isTaskRunning" class="text-xs text-muted-foreground">
          <AppIcon  name="info-circle" /> 正在自动刷新日志...
        </span>
      </div>
      <span class="text-xs text-muted-foreground">
        任务ID: <code>{{ task?.task_id?.substring(0, 8) ||"未知" }}</code>
      </span>
    </div>

    <div
      v-if="task && ['failed', 'completed', 'stopped'].includes(task.status)"
      class="mb-3"
    >
      <Button
        type="button"
        variant="outline"
        size="sm"
        class="w-full justify-between"
        @click="showTaskSummary = !showTaskSummary"
      >
        <span><AppIcon :name="getStatusIcon(task.status)" class="mr-2" :spin="task.status === 'running'" /><strong>{{ getStatusText(task.status) }}</strong></span>
        <AppIcon :name="showTaskSummary ? 'chevron-up' : 'chevron-down'" />
      </Button>
      <div v-if="showTaskSummary" class="mt-2 rounded-md border p-3 text-sm" :class="summaryBoxClass(task.status)">
        <div v-if="task.status === 'failed' && task.error" class="mb-3">
          <strong>错误信息：</strong>
          <pre class="mt-1 max-h-[150px] overflow-y-auto rounded bg-slate-900 p-2 text-xs text-slate-100">{{ task.error }}</pre>
        </div>
        <div v-if="task.status === 'completed'" class="space-y-1 text-foreground">
          <div><strong>创建时间：</strong>{{ formatTime(task.created_at) }}</div>
          <div v-if="task.completed_at"><strong>完成时间：</strong>{{ formatTime(task.completed_at) }}</div>
          <div v-if="task.completed_at"><strong>耗时：</strong>{{ calculateDuration(task.created_at, task.completed_at) }}</div>
        </div>
        <div v-if="task.status === 'stopped'" class="space-y-1 text-foreground">
          <div><strong>创建时间：</strong>{{ formatTime(task.created_at) }}</div>
          <div v-if="task.completed_at"><strong>停止时间：</strong>{{ formatTime(task.completed_at) }}</div>
        </div>
      </div>
    </div>

    <pre
      ref="logContainer"
      class="max-h-[60vh] min-h-[300px] overflow-auto rounded-md bg-slate-900 p-3 font-mono text-sm leading-relaxed text-slate-100"
      style="white-space: pre-wrap; word-wrap: break-word"
    >{{ logs ||"暂无日志" }}</pre>

    <template #footer>
      <Button type="button" variant="secondary" size="sm" @click="close">关闭</Button>
    </template>
  </FormDialog>
</template>

<script setup>
import { fileModes } from "@/utils/fileCI";
import { toastSuccess, toastError, toastInfo, toastApiError } from "@/utils/notify";

import { ref, computed, watch, onUnmounted, nextTick } from "vue";
import axios from "axios";
import { copyToClipboard } from "../utils/clipboard.js";
import { triggerBrowserDownload } from "@/utils/download.js";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import Badge from "@/components/ui/badge/Badge.vue";
import Button from "@/components/ui/button/Button.vue";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  task: { type: Object, default: null },
});

const emit = defineEmits(["update:modelValue","task-status-updated"]);

const logTitle = computed(() => {
  const task = props.task;
  const ci = task?.ci || task?.task_config?.ci;
  const mode = fileModes[ci?.project || task?.project_type || (task?.tag === "ci" ? task.image : "")];
  const target = mode ? [mode, ci?.commit?.slice(0, 12)].filter(Boolean).join(" · ")
    : `${task?.image || "未知"}:${task?.tag || "latest"}`;
  return "任务日志 · " + target;
});
const logs = ref("");
const logContainer = ref(null);
const logPollingInterval = ref(null);
const autoScroll = ref(true);
const refreshingLogs = ref(false);
const downloadingLogs = ref(false);
const sharingLogLink = ref(false);
const showTaskSummary = ref(false);

const isTaskRunning = computed(() => {
  if (!props.task) return false;
  return props.task.status ==="running" || props.task.status ==="pending";
});

function headerBannerClass(status) {
  if (status ==="failed") return"border-red-200 bg-red-50 text-red-800";
  if (status ==="completed") return"border-green-200 bg-green-50 text-green-800";
  if (status ==="stopped") return"border-amber-200 bg-amber-50 text-amber-900";
  return"border-border bg-muted/50 text-foreground";
}

function summaryBoxClass(status) {
  if (status ==="failed") return"border-red-200 bg-red-50/50";
  if (status ==="completed") return"border-green-200 bg-green-50/50";
  if (status ==="stopped") return"border-amber-200 bg-amber-50/50";
  return"border-border bg-muted/50";
}

function scrollToTop() {
  if (logContainer.value) {
    autoScroll.value = false;
    nextTick(() => {
      if (logContainer.value) logContainer.value.scrollTop = 0;
    });
  }
}

function scrollToBottom() {
  if (logContainer.value) {
    nextTick(() => {
      if (logContainer.value) logContainer.value.scrollTop = logContainer.value.scrollHeight;
    });
  }
}

async function fetchTaskLogs(taskId, silent = false) {
  if (!silent) refreshingLogs.value = true;
  try {
    const res = await axios.get(`/api/build-tasks/${taskId}/logs`);
    const oldLength = logs.value.length;
    logs.value = typeof res.data ==="string" ? res.data ||"暂无日志" : JSON.stringify(res.data, null, 2);
    if (logs.value.length > oldLength && autoScroll.value) {
      setTimeout(() => scrollToBottom(), 50);
    }
  } catch (err) {
    const errorMsg = err.response?.data?.detail || err.response?.data?.error || err.message ||"未知错误";
    logs.value = `加载日志失败: ${errorMsg}`;
  } finally {
    refreshingLogs.value = false;
  }
}

async function refreshLogs() {
  if (!props.task) return;
  await fetchTaskLogs(props.task.task_id, false);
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
  if (!props.task?.task_id) {
    toastError("任务ID不存在");
    return;
  }
  if (downloadingLogs.value) return;

  downloadingLogs.value = true;
  try {
    triggerBrowserDownload(
      `/api/build-tasks/${props.task.task_id}/logs`,
      buildTaskLogFilename(props.task)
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
  if (!props.task?.task_id) {
    toastError("任务ID不存在");
    return;
  }
  if (sharingLogLink.value) return;

  sharingLogLink.value = true;
  try {
    const res = await axios.post(
      `/api/build-tasks/${props.task.task_id}/logs/share-link`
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

function startLogPolling(taskId) {
  if (logPollingInterval.value) clearInterval(logPollingInterval.value);
  if (isTaskRunning.value) {
    logPollingInterval.value = setInterval(async () => {
      if (props.modelValue && props.task) {
        await fetchTaskLogs(taskId, true);
        try {
          const res = await axios.get(`/api/build-tasks/${taskId}`);
          const newStatus = res.data?.status;
          if (newStatus && newStatus !== props.task?.status) {
            emit("task-status-updated", newStatus);
          }
          if (
            newStatus ==="completed" ||
            newStatus ==="failed" ||
            newStatus ==="stopped"
          ) {
            stopLogPolling();
          }
        } catch (err) {
          console.error("获取任务状态失败:", err);
        }
      } else {
        stopLogPolling();
      }
    }, 2000);
  }
}

function stopLogPolling() {
  if (logPollingInterval.value) {
    clearInterval(logPollingInterval.value);
    logPollingInterval.value = null;
  }
}

function onClose(v) {
  if (!v) close();
}

function close() {
  stopLogPolling();
  emit("update:modelValue", false);
}

function getStatusIcon(status) {
  if (status ==="failed") return"times-circle";
  if (status ==="completed") return"check-circle";
  if (status ==="stopped") return"stop-circle";
  if (status ==="running") return"spinner";
  if (status ==="pending") return"clock";
  return"info-circle";
}

function getStatusText(status) {
  const map = {
    failed:"任务失败",
    completed:"任务成功",
    stopped:"任务已停止",
    running:"任务进行中",
    pending:"任务等待中",
  };
  return map[status] ||"未知状态";
}

function formatTime(timeStr) {
  if (!timeStr) return"-";
  return new Date(timeStr).toLocaleString("zh-CN", {
    year:"numeric",
    month:"2-digit",
    day:"2-digit",
    hour:"2-digit",
    minute:"2-digit",
    second:"2-digit",
  });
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

function loadLogsIfNeeded() {
  if (props.modelValue && props.task?.task_id) {
    logs.value ="加载中...";
    fetchTaskLogs(props.task.task_id);
    startLogPolling(props.task.task_id);
  } else {
    stopLogPolling();
    if (!props.modelValue) logs.value ="";
    else if (!props.task) logs.value ="任务信息不存在";
    else logs.value ="任务ID不存在";
  }
}

watch(
  () => props.modelValue,
  (newValue) => {
    if (newValue) {
      loadLogsIfNeeded();
    } else {
      stopLogPolling();
      logs.value ="";
    }
  }
);

watch(
  () => props.task?.task_id,
  (newId, oldId) => {
    if (props.modelValue && newId && newId !== oldId) {
      loadLogsIfNeeded();
    }
  }
);

watch(
  () => props.task?.status,
  (newStatus, oldStatus) => {
    if (!props.modelValue || !props.task?.task_id || newStatus === oldStatus) return;
    if (newStatus ==="completed" || newStatus ==="failed" || newStatus ==="stopped") {
      stopLogPolling();
    } else if (
      (newStatus ==="running" || newStatus ==="pending") &&
      !logPollingInterval.value
    ) {
      startLogPolling(props.task.task_id);
    }
  }
);

onUnmounted(() => {
  stopLogPolling();
});
</script>
