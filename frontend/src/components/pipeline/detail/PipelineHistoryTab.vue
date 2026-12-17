<template>
  <div class="pipeline-history-tab">
    <FormDialog :model-value="!!selected" title="运行追踪" @update:model-value="!$event && (selectedId = null)">
      <RunTrace v-if="selected" :task="selected" @attempts="attempts" />
    </FormDialog>
    <div class="mb-3 grid grid-cols-1 gap-3" :class="fileCI ? 'md:grid-cols-4' : 'md:grid-cols-3'">
      <div v-if="fileCI">
        <UiLabel class="mb-1 block text-xs font-medium">追踪记录</UiLabel>
        <UiInput v-model="search" type="search" maxlength="128" placeholder="提交、分支、运行、任务或投递 ID" @keyup.enter="resetAndLoad" />
      </div>
      <div>
        <UiLabel class="mb-1 block text-xs font-medium text-muted-foreground">触发来源</UiLabel>
        <UiNativeSelect
          v-model="historyFilter.trigger_source"

          @change="resetAndLoad"
        >
          <option value="">全部</option>
          <option value="webhook">Webhook</option>
          <option value="manual">手动</option>
          <option value="cli">CLI</option>
          <option v-if="fileCI" value="retry">重试</option>
          <option v-if="!fileCI" value="cron">定时</option>
        </UiNativeSelect>
      </div>
      <div>
        <UiLabel class="mb-1 block text-xs font-medium text-muted-foreground">任务状态</UiLabel>
        <UiNativeSelect
          v-model="historyFilter.status"

          @change="resetAndLoad"
        >
          <option value="">全部</option>
          <option value="pending">等待中</option>
          <option value="running">进行中</option>
          <option value="completed">已完成</option>
          <option value="failed">失败</option>
          <option value="stopped">已停止</option>
          <template v-if="fileCI">
            <option value="skipped">已跳过</option>
            <option value="duplicate">重复触发</option>
            <option value="rejected">预检拒绝</option>
          </template>
        </UiNativeSelect>
      </div>
      <div class="flex items-end">
        <Button variant="outline" size="sm" @click="resetAndLoad">
          <AppIcon  name="sync-alt" /> 刷新
        </Button>
      </div>
    </div>

    <div v-if="historyLoading" class="py-8 text-center">
      <AppIcon  name="spinner" spin /> 加载中...
    </div>
    <div v-else-if="historyTasks.length === 0" class="py-8 text-center text-muted-foreground">
      <p class="mb-0">暂无历史构建记录</p>
    </div>
    <div v-else class="overflow-x-auto">
      <UiTable class="w-full border-collapse text-sm">
        <UiTableHeader>
          <UiTableRow>
            <UiTableHead>任务ID</UiTableHead>
            <UiTableHead>来源</UiTableHead>
            <UiTableHead>状态</UiTableHead>
            <UiTableHead>{{ fileCI ? '提交 / 制品' : '镜像或提交' }}</UiTableHead>
            <UiTableHead>触发时间</UiTableHead>
            <UiTableHead>操作</UiTableHead>
          </UiTableRow>
        </UiTableHeader>
        <UiTableBody>
          <UiTableRow v-for="task in historyTasks" :key="task.task_id || task.ci?.run_id">
            <UiTableCell><code>{{ task.task_id?.substring(0, 8) || '—' }}</code></UiTableCell>
            <UiTableCell>{{ sources[task.trigger_source] || task.trigger_source || "—" }}</UiTableCell>
            <UiTableCell>
              <Badge :variant="statuses[task.status]?.[1]">{{ statuses[task.status]?.[0] || task.status }}</Badge>
              <p v-if="task.error" class="mt-1 max-w-xs break-words text-xs text-destructive">{{ task.error }}</p>
            </UiTableCell>
            <UiTableCell class="font-mono text-xs">
              <span v-if="task.ci?.commit" :title="task.ci.commit">{{ task.ci.ref }} · {{ task.ci.commit.slice(0, 12) }}</span>
              <span v-else-if="!fileCI && task.image">{{ task.image }}:{{ task.tag }}</span>
              <span v-else>—</span>
              <Button v-if="artifactsByTask.has(task.task_id)" variant="link" size="sm"
                @click="emit('trace', task.task_id)">查看制品</Button>
            </UiTableCell>
            <UiTableCell class="text-xs text-muted-foreground">{{ formatDateTime(task.triggered_at) }}</UiTableCell>
            <UiTableCell>
              <Button v-if="task.ci?.run_id && task.task_id && task.status !== 'deleted'"
                as="RouterLink" :to="taskLocation(task.task_id, 'trace')" variant="outline" size="sm" class="mr-1">追踪</Button>
              <Button v-else-if="task.ci?.run_id" variant="outline" size="sm" class="mr-1"
                @click="selectedId = task.task_id || task.ci.run_id">追踪</Button>
              <Button v-if="task.ci?.jobs && ['failed', 'stopped'].includes(task.status)"
                :disabled="retrying" variant="outline" size="sm" class="mr-1" @click="retry(task)">重试</Button>
              <Button
                v-if="task.task_id && task.status !== 'deleted'"
                variant="outline"
                size="sm"
                as="RouterLink" :to="taskLocation(task.task_id)"
              >
                日志
              </Button>
            </UiTableCell>
          </UiTableRow>
        </UiTableBody>
      </UiTable>
    </div>

    <div
      v-if="historyPagination.total > 0"
      class="mt-3 flex items-center justify-between"
    >
      <small class="text-muted-foreground">
        共 {{ historyPagination.total }} 条 · 第 {{ historyPagination.currentPage }} /
        {{ totalPages }} 页
      </small>
      <div class="flex gap-2">
        <Button
          variant="outline"
          size="sm"
          :disabled="historyPagination.currentPage <= 1"
          @click="changeHistoryPage(historyPagination.currentPage - 1)"
        >
          上一页
        </Button>
        <Button
          variant="outline"
          size="sm"
          :disabled="historyPagination.currentPage >= totalPages"
          @click="changeHistoryPage(historyPagination.currentPage + 1)"
        >
          下一页
        </Button>
      </div>
    </div>
  </div>
</template>

<script setup>
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import { taskLocation, useTaskListState } from "@/composables/useTaskNavigation";
import { useRoute } from "vue-router";
import RunTrace from "./RunTrace.vue";
import { showConfirm } from "@/composables/useConfirm";
import { toastApiError } from "@/utils/notify";

import { isFileCI } from "@/utils/fileCI";
import Badge from "@/components/ui/badge/Badge.vue";
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue";
import axios from "axios";
import Button from "@/components/ui/button/Button.vue";
import { PIPELINE_DETAIL_KEY } from "@/composables/pipelineDetailContext";
import { formatDateTime } from "@/utils/pipelineDisplay";

const detail = inject(PIPELINE_DETAIL_KEY);
const emit = defineEmits(["finished", "trace"]);
const props = defineProps({ items: { type: Array, default: () => [] } });
const artifactsByTask = computed(() => new Set(props.items.map(item => item.task_id).filter(Boolean)));
const fileCI = computed(() => isFileCI(detail.pipeline.value));
const sources = { retry: "重试", manual: "手动", webhook: "Webhook", cron: "定时", cli: "CLI" };
const statuses = {
  skipped: ["已跳过", "default"], rejected: ["预检拒绝", "danger"], duplicate: ["重复触发", "warning"],
  pending: ["等待中", "warning"], running: ["进行中", "info"], completed: ["已完成", "success"],
  failed: ["失败", "danger"], stopped: ["已停止", "default"], deleted: ["已删除", "default"],
};
const historyTasks = ref([]);
const selectedId = ref(null);
const selected = computed(() => selectedId.value ? historyTasks.value.find(t =>
  (t.task_id || t.ci?.run_id) === selectedId.value) : undefined);
const route = useRoute();
const savedList = useTaskListState(() => ({
  page: historyPagination.value.currentPage, search: search.value, filter: { ...historyFilter.value },
}));
const run = typeof route.query.run === "string" ? route.query.run.slice(0, 128) : "";
const search = ref(savedList.search ?? run);
const retrying = ref(false);
function attempts(runId) {
  selectedId.value = null;
  search.value = runId;
  historyFilter.value = { trigger_source: "", status: "" };
  resetAndLoad();
}
async function retry(task) {
  if (retrying.value || !await showConfirm({ message: "按原提交与配置重新构建？将生成新任务，保留原记录。" })) return;
  retrying.value = true;
  try {
    await axios.post(`/api/build-tasks/${task.task_id}/retry`, {}, { timeout: 180000 });
    attempts(task.ci.run_id);
  } catch (e) {
    toastApiError(e, "重试失败");
  } finally {
    retrying.value = false;
  }
}
const active = task => ["pending", "running", "queued"].includes(task.status);
let timer, requestId = 0;
onBeforeUnmount(() => { clearTimeout(timer); requestId++; });
defineExpose({ submitted() {
  search.value = "";
  historyFilter.value = { trigger_source: "", status: "" };
  resetAndLoad();
} });
const historyLoading = ref(false);
const historyFilter = ref(savedList.filter || { trigger_source:"", status:"" });
const historyPagination = ref({ currentPage: 1, pageSize: 10, total: 0 });

const totalPages = computed(() =>
  Math.max(
    1,
    Math.ceil(historyPagination.value.total / historyPagination.value.pageSize)
  )
);

function resetAndLoad() {
  historyPagination.value.currentPage = 1;
  loadHistory();
}

async function loadHistory(page = null, silent = false) {
  clearTimeout(timer);
  const current = ++requestId;
  const pipeline = detail.pipeline.value;
  if (!pipeline?.pipeline_id) return;
  if (page !== null) historyPagination.value.currentPage = page;
  historyLoading.value = !silent;
  try {
    const params = new URLSearchParams();
    if (fileCI.value && search.value.trim()) params.set("search", search.value.trim());
    if (historyFilter.value.trigger_source) {
      params.append("trigger_source", historyFilter.value.trigger_source);
    }
    if (historyFilter.value.status) {
      params.append("status", historyFilter.value.status);
    }
    params.append("page", String(historyPagination.value.currentPage));
    params.append("page_size", String(historyPagination.value.pageSize));
    const res = await axios.get(
      `/api/pipelines/${pipeline.pipeline_id}/tasks?${params}`
    );
    if (current !== requestId) return;
    const previous = historyTasks.value.filter(active);
    historyTasks.value = res.data?.tasks || (Array.isArray(res.data) ? res.data : []);
    historyPagination.value.total = res.data?.total ?? historyTasks.value.length;
    if (fileCI.value && (!silent || previous.some(old => !historyTasks.value.some(t => t.task_id === old.task_id && active(t))))) {
      if (silent || page === null) emit("finished");
    }
    if (historyTasks.value.some(active)) timer = setTimeout(() => loadHistory(null, true), 5000);
  } catch (e) {
    if (current !== requestId) return;
    toastApiError(e,"加载历史失败");
    historyTasks.value = [];
  } finally {
    if (current === requestId) historyLoading.value = false;
  }
}

function changeHistoryPage(page) {
  if (page < 1 || page > totalPages.value) return;
  loadHistory(page);
}

onMounted(() => loadHistory(savedList.page || 1));
watch(
  () => detail.pipeline.value?.pipeline_id,
  () => {
    selectedId.value = null;
    search.value = "";
    historyPagination.value.currentPage = 1;
    loadHistory();
  }
);
</script>
