<template>
  <div class="min-w-0">
    <PageToolbar title="任务管理" icon="tasks">
      <template #actions>
        <Button variant="outline" size="sm" @click="loadTasks">
          <AppIcon  name="sync-alt" />
          刷新
        </Button>
        <UiDropdown v-if="teamStore.canManageTeam">
          <template #trigger>
            <Button variant="outline" size="sm" class="text-destructive" :disabled="cleaning">
              <AppIcon name="broom" />清理任务<AppIcon v-if="cleaning" name="spinner" spin />
              <AppIcon v-else name="chevron-down" />
            </Button>
          </template>
          <UiMenuItem class="text-destructive" @select="cleanupAll">
            <AppIcon  name="trash-alt" class="w-4" />
            清理全部（非运行中）
          </UiMenuItem>
          <UiMenuItem @select="cleanupByStatus('completed')">
            <AppIcon  name="check-circle" class="w-4" />
            清理已完成的任务
          </UiMenuItem>
          <UiMenuItem @select="cleanupByStatus('failed')">
            <AppIcon  name="times-circle" class="w-4" />
            清理失败的任务
          </UiMenuItem>
          <UiMenuItem @select="cleanupByDays(7)">
            <AppIcon  name="calendar-alt" class="w-4" />
            清理7天前的任务（默认）
          </UiMenuItem>
          <UiMenuItem @select="cleanupByDaysPrompt">
            <AppIcon  name="calendar-alt" class="w-4" />
            清理N天前的任务…
          </UiMenuItem>
          <UiMenuItem @select="cleanupOrphanDirs">
            <AppIcon  name="exclamation-triangle" class="w-4" />
            清理异常目录
          </UiMenuItem>
          <UiMenuItem @select="cleanupBuildDir">
            <AppIcon  name="folder-open" class="w-4" />
            清理编译目录（全部）
            <span v-if="buildDirCount > 0" class="ml-auto text-xs text-muted-foreground"
              >({{ buildDirSize }})</span
            >
          </UiMenuItem>
          <UiMenuItem @select="cleanupExportDir">
            <AppIcon  name="download" class="w-4" />
            清理下载目录（全部）
            <span v-if="exportDirCount > 0" class="ml-auto text-xs text-muted-foreground"
              >({{ exportDirSize }})</span
            >
          </UiMenuItem>
          <UiMenuItem @select="cleanupExportDirDays">
            <AppIcon  name="calendar-times" class="w-4" />
            清理N天前的下载文件
          </UiMenuItem>
        </UiDropdown>
      </template>
    </PageToolbar>

    <div class="mb-4 grid grid-cols-2 gap-3 @min-[48rem]/workspace:grid-cols-4">
      <StatCard title="任务总数" :value="taskStats.total" icon="tasks">
        <template #footer>
          <div class="flex flex-wrap gap-x-3 gap-y-1">
            <span class="text-emerald-700">完成 {{ taskStats.completed }}</span><span class="text-red-700">失败 {{ taskStats.failed }}</span>
          </div>
        </template>
      </StatCard>
      <StatCard title="成功率" :value="taskStats.successRate + '%'" icon="chart-line" accent="green">
        <template #footer>已结束 {{ taskStats.finished }} 个任务</template>
      </StatCard>
      <StatCard title="团队并发" :value="queueRunningCount + ' / ' + maxConcurrentTasks" icon="stream" accent="sky">
        <template #footer>运行 {{ taskStats.running }} · 排队 {{ queuePendingCount }}</template>
      </StatCard>
      <StatCard title="构建目录" :value="compactStorage(buildDirSize)" icon="folder" accent="slate">
        <template #footer>
          <span :title="buildDirSize">{{ buildDirCount }} 个目录</span> · 导出 {{ compactStorage(exportDirSize) }}
        </template>
      </StatCard>
    </div>
    <details class="mb-5 text-xs text-muted-foreground">
      <summary class="w-fit cursor-pointer py-1 hover:text-primary">任务类型与存储明细</summary>
      <div class="panel mt-2 space-y-2 p-4 [overflow-wrap:anywhere]">
        <p>构建 {{ taskStats.build }} · 导出 {{ taskStats.export }} · 部署 {{ taskStats.deploy }}</p>
        <p>构建目录 {{ buildDirSize }} · 导出文件 {{ exportDirSize }}</p>
        <p v-if="cacheCleanupStatus?.last_cleanup">
          上次自动清理 {{ formatCleanupTime(cacheCleanupStatus.last_cleanup.at) }}
          <span v-if="cacheCleanupStatus.last_cleanup.summary"> · 释放 {{ cacheCleanupStatus.last_cleanup.summary }}</span>
        </p>
        <p v-else>尚未执行自动清理</p>
        <p v-if="cacheCleanupStatus?.in_cooldown && cacheCleanupStatus.cooldown_until" class="text-amber-700">
          冷却至 {{ formatCleanupTime(cacheCleanupStatus.cooldown_until) }}
        </p>
      </div>
    </details>

    <div class="relative mb-3 flex flex-col gap-2 @min-[46rem]/workspace:flex-row @min-[46rem]/workspace:items-center @min-[46rem]/workspace:justify-between">
      <div class="grid grid-cols-3 gap-1.5 @min-[34rem]/workspace:grid-cols-6"
        role="group" aria-label="任务状态">
        <Button v-for="(info, value) in stateInfo" :key="value" variant="ghost" size="sm"
          :aria-pressed="statusFilter === value"
          :class="['gap-1.5 px-2 tabular-nums', statusFilter === value ? info.active : info.idle]"
          @click="selectStatus(value)">
          <span v-if="value" aria-hidden="true" class="size-2 shrink-0 rounded-full bg-current" />
          {{ info.label }}
        </Button>
      </div>
      <UiNativeSelect v-model="categoryFilter" aria-label="任务类型" class="@min-[46rem]/workspace:max-w-40" @change="handleFilterChange">
        <option value="">全部类型</option>
        <option value="build">构建任务</option>
        <option value="export">导出任务</option>
        <option value="deploy">部署任务</option>
      </UiNativeSelect>
      <span v-if="loading && displayed" role="status"
        class="task-progress absolute inset-x-0 -bottom-1.5 h-0.5 rounded-full bg-primary/60">
        <span class="sr-only">正在更新任务</span>
      </span>
    </div>

    <div v-if="loading && !displayed" class="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
      <AppIcon  name="spinner" spin />
      加载中…
    </div>

    <EmptyState v-else-if="paginatedTasks.length === 0" message="暂无任务" />

    <Table v-else responsive class="task-list" :aria-busy="loading" :inert="loading" min-width-class="table-fixed">
      <TableHeader>
        <TableRow>
          <TableHead>任务</TableHead>
          <TableHead class="w-[19%]">分支 / 标签</TableHead>
          <TableHead class="w-[15%]">来源 / 负责人</TableHead>
          <TableHead class="w-[7.5rem]">状态</TableHead>
          <TableHead class="w-44">创建时间 / 时长</TableHead>
          <TableHead class="w-32 text-right">操作</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow v-for="task in paginatedTasks" :key="task.task_id">
          <TableCell class="task-name">
            <div class="@min-[56rem]/workspace:line-clamp-2 font-semibold [overflow-wrap:anywhere]" :title="taskName(task)">{{ taskName(task) }}</div>
            <div class="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span class="inline-flex items-center gap-1">
                <AppIcon :name="categoryInfo(task)[0]" class="size-3.5 text-primary" />{{ categoryInfo(task)[1] }}
              </span>
              <span v-if="task.file_size">{{ formatFileSize(task.file_size) }}</span>
              <span v-if="task.task_category === 'deploy' && task.task_config?.targets">{{ task.task_config.targets.length }} 个目标</span>
              <details v-if="task.selected_services?.length" class="min-w-0">
                <summary class="cursor-pointer">{{ task.selected_services.length }} 个服务</summary>
                <p class="mt-1 [overflow-wrap:anywhere]">{{ task.selected_services.join('、') }}</p>
              </details>
              <span v-else-if="task.push_mode === 'multi' && task.task_category === 'build'">单服务</span>
            </div>
          </TableCell>
          <TableCell class="task-version">
            <div class="grid gap-1 text-xs text-muted-foreground">
              <span v-if="task.branch" class="flex min-w-0 items-center gap-1.5" :title="'分支 ' + task.branch">
                <AppIcon name="code-branch" class="size-3.5"/><span class="version-text">{{ task.branch }}</span>
              </span>
              <span v-if="task.tag && !fileBuild(task)" class="flex min-w-0 items-center gap-1.5" :title="'标签 ' + task.tag">
                <AppIcon name="tag" class="size-3.5"/><span class="version-text">{{ task.tag }}</span>
              </span>
              <span v-if="!task.branch && (!task.tag || fileBuild(task))" class="no-version">—</span>
            </div>
          </TableCell>
          <TableCell class="task-source">
            <div class="truncate" :title="taskSource(task)">{{ taskSource(task) }}</div>
            <div class="truncate text-xs text-muted-foreground" :title="taskCreatorLabel(task)">
              <AppIcon name="user" class="mr-1 size-3.5"/>{{ taskCreatorLabel(task) }}
            </div>
          </TableCell>
          <TableCell class="task-state">
            <Badge :class="[stateInfo[task.status]?.idle, 'whitespace-nowrap']">
              <AppIcon v-if="task.status==='running'" name="spinner" spin/>
              <span v-else aria-hidden="true" class="size-1.5 rounded-full bg-current" />
              {{ stateInfo[task.status]?.label || task.status }}
            </Badge>
            <p v-if="task.selected_services?.length && task.status === 'completed'" class="mt-1 text-xs text-muted-foreground">
              {{ task.selected_services.length }} 个服务已完成
            </p>
          </TableCell>
          <TableCell class="task-time">
            <span class="whitespace-nowrap text-[13px] tabular-nums">{{ formatTime(task.created_at) }}</span>
            <div v-if="task.status === 'running' || task.completed_at" class="text-xs text-muted-foreground">
              用时 {{ calculateDuration(task.started_at || task.created_at, task.status === 'running' ? null : task.completed_at) }}
            </div>
          </TableCell>
          <TableCell class="task-actions">
            <div class="flex items-center justify-end gap-2">
              <Button v-if="task.task_category !== 'export'" as="RouterLink" :to="taskPage(task)"
                variant="outline" size="sm" :title="task.task_category === 'deploy' ? '查看部署日志' : '查看构建日志'">详情</Button>
              <Button v-else-if="task.status === 'completed'" size="sm" variant="outline" title="下载导出文件"
                :loading="downloading === task.task_id" @click="downloadTask(task)">下载</Button>
              <UiDropdown>
                <template #trigger>
                  <Button size="sm" variant="ghost" class="px-2" :aria-label="'更多操作 ' + taskName(task)" title="更多操作">
                    <AppIcon name="ellipsis-v"/>
                  </Button>
                </template>
                <UiMenuItem v-if="task.task_category !== 'export'" @select="router.push(taskPage(task,'config'))">
                  <AppIcon name="code"/>查看配置
                </UiMenuItem>
                <template v-if="task.task_category === 'build'">
                  <UiMenuItem v-if="task.source !== '流水线' && !task.pipeline_id" @select="saveAsPipeline(task)">
                    <AppIcon name="save"/>另存为流水线
                  </UiMenuItem>
                  <UiMenuItem v-if="fileBuild(task)" @select="router.push({name:'pipeline-history',params:{pipelineId:task.pipeline_id}})">
                    <AppIcon name="archive"/>构建与制品
                  </UiMenuItem>
                  <UiMenuItem v-else-if="terminal(task)" :disabled="rebuilding === task.task_id" @select="rebuildTask(task)">
                    <AppIcon name="redo"/>重新构建
                  </UiMenuItem>
                </template>
                <UiMenuItem v-if="task.task_category === 'deploy' && terminal(task)" :disabled="retryingDeploy === task.task_id" @select="retryDeployTask(task)">
                  <AppIcon name="redo"/>重试部署
                </UiMenuItem>
                <UiMenuItem v-if="task.task_category === 'export' && ['failed','stopped'].includes(task.status)" :disabled="retrying === task.task_id" @select="retryExportTask(task)">
                  <AppIcon name="redo"/>重试导出
                </UiMenuItem>
                <UiMenuItem v-if="['running','pending'].includes(task.status)" :disabled="stopping === task.task_id" @select="stopTask(task)">
                  <AppIcon name="stop"/>停止任务
                </UiMenuItem>
                <UiMenuItem v-else class="border-t text-destructive" :disabled="deleting === task.task_id" @select="deleteTask(task)">
                  <AppIcon name="trash"/>删除任务
                </UiMenuItem>
              </UiDropdown>
            </div>
          </TableCell>
        </TableRow>
      </TableBody>
    </Table>

    <PaginationBar
      v-if="totalTasks > 0"
      :inert="loading"
      :page="displayed?.page ?? currentPage"
      :page-size="pageSize"
      :total="totalTasks"
      :total-pages="totalPages"
      @update:page="changePage"
    />

    <AlertBanner :message="error || ''" />

    <FormDialog
      v-model="showSaveAsPipelineModal"
      title="另存为流水线"
      icon="save"
      size="lg"
    >
      <div class="space-y-4">
        <div class="space-y-2">
          <Label>流水线名称 <span class="text-red-500">*</span></Label>
          <Input v-model="pipelineForm.name" placeholder="请输入流水线名称" required />
        </div>
        <div class="space-y-2">
          <Label>描述</Label>
          <UiTextarea
            v-model="pipelineForm.description"
            rows="2"
            class="flex min-h-[80px] w-full rounded-md border border-input bg-background px-3 py-2 text-sm shadow-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            placeholder="请输入描述（可选）"
          ></UiTextarea>
        </div>
        <AlertBanner
          variant="info"
          message="流水线将使用任务的完整配置，包括Git地址、分支、镜像名称、构建参数等。"
        />
      </div>
      <template #footer>
        <Button variant="outline" type="button" @click="showSaveAsPipelineModal = false"
          >取消</Button
        >
        <Button type="button" :disabled="saving" @click="savePipelineFromTask">
          <AppIcon v-if="saving"  name="spinner" spin />
          {{ saving ?"保存中..." :"保存" }}
        </Button>
      </template>
    </FormDialog>

  </div>

</template>

<script setup>
import { useRoute, useRouter } from "vue-router";
import { isFileCI, fileModes } from "@/utils/fileCI";
const router = useRouter();
const fileProject = task => task.task_config?.ci?.project || task.project_type || (task.tag === "ci" ? task.image : "");
const fileBuild = task => task.pipeline_id && isFileCI({ project_type: fileProject(task) });
import { toastSuccess, toastError, toastInfo, toastApiError } from "@/utils/notify";
import { showConfirm } from "@/composables/useConfirm";

import axios from "axios";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import {
  exportImageArchiveFilename,
  triggerBrowserDownload,
} from "@/utils/download.js";
import { deploymentLocation, taskLocation, useTaskListState } from "@/composables/useTaskNavigation";
import { registerTask } from "@/composables/useTaskCompletionWatcher";
import { useTeamStore } from "@/stores/team";
import PageToolbar from "@/components/ui/PageToolbar.vue";
import StatCard from "@/components/ui/StatCard.vue";
import PaginationBar from "@/components/ui/PaginationBar.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import EmptyState from "@/components/ui/EmptyState.vue";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

const tasks = ref([]);
const loading = ref(true);
const displayed = ref(null);
let listRequest = null;
const error = ref(null);
const savedList = useTaskListState(() => ({
  page: currentPage.value, status: statusFilter.value, category: categoryFilter.value,
}));
const fromExports = useRoute().query.category === "export";
const statusFilter = ref(fromExports ? "" : savedList.status || "");
const categoryFilter = ref(fromExports ? "export" : savedList.category || "");
const downloading = ref(null);
const deleting = ref(null);
const rebuilding = ref(null); // 重建中的任务ID
const retrying = ref(null); // 重试中的任务ID
const retryingDeploy = ref(null); // 重试部署中的任务ID
const stopping = ref(null); // 停止中的任务ID
const teamStore = useTeamStore();

async function ensureTeamContextForTasks() {
  if (!teamStore.memberships.length) {
    await teamStore.fetchTeams().catch(() => {});
  }
  if (!teamStore.activeTeamIdForApi && teamStore.memberships.length) {
    const tid = teamStore.memberships[0]?.team?.team_id;
    if (tid) {
      await teamStore.setCurrentTeam(tid);
    }
  }
}
// 错误弹窗已移除，错误信息现在显示在日志顶部
const currentPage = ref(fromExports ? 1 : savedList.page || 1); // 当前页码
const pageSize = ref(10); // 每页显示数量（默认10）
const totalTasks = ref(0); // 总任务数（从后台获取）
const totalPages = ref(0); // 总页数（从后台获取）
const cleaning = ref(false); // 清理中状态
const buildDirSize = ref("0 MB"); // 编译目录容量
const buildDirCount = ref(0); // 编译目录数量
const exportDirSize = ref("0 MB"); // 下载目录容量
const exportDirCount = ref(0); // 下载目录文件数量
const cacheCleanupStatus = ref(null);
const saving = ref(false); // 保存中状态
const maxConcurrentTasks = ref(10);
const queueRunningCount = ref(0);
const queuePendingCount = ref(0);


const showSaveAsPipelineModal = ref(false); // 另存为流水线模态框
const pipelineForm = ref({
  name:"",
  description:"",
  git_url:"",
  branch:"",
  image_name:"",
  tag:"",
  project_type:"",
  template:"",
  template_params: {},
  sub_path:"",
  use_project_dockerfile: true,
  dockerfile_name:"Dockerfile",
  source_id: null,
  push: false,
  selected_services: null,
  service_push_config: null,
  service_template_params: null,
  push_mode:"multi",
  resource_package_configs: null,
  trigger_webhook: true,
  trigger_schedule: false,
  cron_expression:"",
  webhook_branch_filter: false,
  webhook_use_push_branch: true,
  branch_tag_mapping: null,
  enabled: true,
});
let refreshInterval = null;

// 启动定时刷新（只在有运行中任务时启动）
function startRefreshInterval() {
  // 先清除现有定时器
  if (refreshInterval) {
    clearInterval(refreshInterval);
    refreshInterval = null;
  }

  // 检查是否有运行中的任务
  const hasRunningTasks = tasks.value.some(
    (t) => t.status ==="running" || t.status ==="pending"
  );

  if (hasRunningTasks) {
    // 每3秒自动刷新一次（只更新运行中任务的状态，不刷新整个页面）
    refreshInterval = setInterval(() => {
      refreshRunningTasks();
    }, 3000);
  }
}

// 当前页的任务列表（后台已分页，直接使用）
const paginatedTasks = computed(() => {
  return tasks.value;
});

const stateInfo = {
  "": { label: "全部状态", idle: "text-muted-foreground hover:bg-muted", active: "bg-primary text-white hover:bg-primary hover:text-white" },
  pending: { label: "等待中", idle: "bg-amber-50 text-amber-800 hover:bg-amber-100 hover:text-amber-900", active: "bg-amber-700 text-white hover:bg-amber-800 hover:text-white" },
  running: { label: "进行中", idle: "bg-blue-50 text-blue-700 hover:bg-blue-100 hover:text-blue-800", active: "bg-blue-600 text-white hover:bg-blue-700 hover:text-white" },
  completed: { label: "已完成", idle: "bg-emerald-50 text-emerald-800 hover:bg-emerald-100 hover:text-emerald-900", active: "bg-emerald-700 text-white hover:bg-emerald-800 hover:text-white" },
  failed: { label: "失败", idle: "bg-red-50 text-red-700 hover:bg-red-100 hover:text-red-800", active: "bg-red-600 text-white hover:bg-red-700 hover:text-white" },
  stopped: { label: "已停止", idle: "bg-slate-200 text-slate-700 hover:bg-slate-300 hover:text-slate-900", active: "bg-slate-600 text-white hover:bg-slate-700 hover:text-white" },
};
const terminal = task => ["completed", "failed", "stopped"].includes(task.status);
const categoryInfo = task => task.task_category === "export" ? ["download", "导出"]
  : task.task_category === "deploy" ? ["rocket", "部署"] : ["hammer", "构建"];
const taskName = task => (task.source === "流水线" && task.pipeline_name)
  || (fileBuild(task) && fileModes[fileProject(task)]) || task.image || task.task_type || "未知";
const taskPage = (task, tab) => task.task_category === "deploy"
  ? deploymentLocation(task.task_id, tab) : taskLocation(task.task_id, tab);
function taskSource(task) {
  if (task.task_category !== "deploy") return task.source || "手动构建";
  return task.trigger_source === "webhook" || task.source === "Webhook" ? "Webhook" : "手动";
}
function compactStorage(size) {
  const mb = parseFloat(size);
  return mb >= 1024 ? (mb / 1024).toFixed(2) + " GB" : size;
}

function taskCreatorLabel(task) {
  if (task?.created_by_username) return task.created_by_username;
  if (task?.created_by) return task.created_by;
  return "团队";
}

// 汇总所有筛选结果，当前页状态由轮询实时更新。
const otherPages = ref({});
const taskStats = computed(() => {
  const counts = { ...otherPages.value };
  for (const task of tasks.value) {
    const status = task.status || "pending";
    const category = task.task_category || "build";
    counts[status] = (counts[status] || 0) + 1;
    counts[category] = (counts[category] || 0) + 1;
  }
  const { completed = 0, failed = 0, stopped = 0, running = 0, build = 0, deploy = 0 } = counts;
  const finished = completed + failed + stopped;
  return {
    total: totalTasks.value, completed, failed, running, finished, build, deploy, export: counts.export || 0,
    successRate: finished ? Math.round(completed * 100 / finished) : 0,
  };
});

// 切换页码
function changePage(page) {
  if (page < 1 || page > totalPages.value || page === currentPage.value) return;
  currentPage.value = page;
  // 切换页码时重新加载数据
  loadTasks(false);
}

// handleLogsOrError 函数已移除，统一使用 viewLogs 函数
// 错误弹窗相关函数已移除，错误信息现在显示在日志顶部

function formatTime(isoString) {
  if (!isoString) return"-";
  const date = new Date(isoString);

  // 显示完整精确时间（包括年月日时分秒）
  return date.toLocaleString("zh-CN", {
    year:"numeric",
    month:"2-digit",
    day:"2-digit",
    hour:"2-digit",
    minute:"2-digit",
    second:"2-digit",
    hour12: false,
  });
}

function formatFileSize(bytes) {
  if (!bytes) return"-";
  const units = ["B","KB","MB","GB"];
  let size = bytes;
  let unitIndex = 0;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex++;
  }
  return `${size.toFixed(2)} ${units[unitIndex]}`;
}

function calculateDuration(startTime, endTime) {
  if (!startTime) return"-";

  const start = new Date(startTime);
  const end = endTime ? new Date(endTime) : new Date();

  const diffMs = end - start;
  if (diffMs < 0) return"-";

  const seconds = Math.floor(diffMs / 1000);
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);

  if (hours > 0) {
    return `${hours}小时${minutes % 60}分`;
  } else if (minutes > 0) {
    return `${minutes}分${seconds % 60}秒`;
  } else {
    return `${seconds}秒`;
  }
}

// 加载编译目录统计信息
async function loadBuildDirStats() {
  try {
    const res = await axios.get("/api/docker-build/stats");
    if (res.data.success) {
      buildDirSize.value =
        res.data.total_size_mb > 0 ? `${res.data.total_size_mb} MB` :"0 MB";
      buildDirCount.value = res.data.dir_count || 0;
    }
  } catch (err) {
    console.error("获取编译目录统计失败:", err);
    buildDirSize.value ="0 MB";
    buildDirCount.value = 0;
  }
}

// 加载下载目录统计信息
async function loadExportDirStats() {
  try {
    const res = await axios.get("/api/exports/stats");
    if (res.data.success) {
      exportDirSize.value =
        res.data.total_size_mb > 0 ? `${res.data.total_size_mb} MB` :"0 MB";
      exportDirCount.value = res.data.file_count || 0;
    }
  } catch (err) {
    console.error("获取下载目录统计失败:", err);
    exportDirSize.value ="0 MB";
    exportDirCount.value = 0;
  }
}

async function loadCacheCleanupStatus() {
  try {
    const res = await axios.get("/api/maintenance/cache-cleanup/status");
    cacheCleanupStatus.value = res.data || null;
  } catch (err) {
    console.error("获取自动清理状态失败:", err);
    cacheCleanupStatus.value = null;
  }
}

function formatCleanupTime(iso) {
  if (!iso) return "-";
  return new Date(iso).toLocaleString("zh-CN", { hour12: false });
}

async function loadTasks(includeStats = true) {
  listRequest?.abort();
  const request = new AbortController();
  listRequest = request;
  const teamId = teamStore.activeTeamIdForApi;
  const query = { teamId, page: currentPage.value, status: statusFilter.value, category: categoryFilter.value };
  loading.value = true;
  error.value = null;

  // Never keep another team's rows on screen during a context change.
  if (displayed.value?.teamId !== teamId) {
    displayed.value = null;
    tasks.value = [];
    otherPages.value = {};
    totalTasks.value = totalPages.value = 0;
    startRefreshInterval();
  }
  if (!teamId) {
    error.value = "请先在顶部选择团队";
    loading.value = false;
    listRequest = null;
    return;
  }

  try {
    const params = { page: query.page, page_size: pageSize.value, team_id: teamId };
    if (query.status) params.status = query.status;
    if (query.category) params.task_type = query.category;
    if (includeStats) {
      void Promise.all([loadBuildDirStats(), loadExportDirStats(), loadCacheCleanupStatus(), loadSystemQueueSettings()]);
    }
    const res = await axios.get("/api/tasks", { params, signal: request.signal });
    if (request.signal.aborted || teamId !== teamStore.activeTeamIdForApi) return;
    displayed.value = query;
    tasks.value = res.data.tasks || [];
    const summary = res.data.summary;
    const counts = { ...summary?.status, ...summary?.category };
    if (summary) {
      for (const task of tasks.value) {
        counts[task.status || "pending"]--;
        counts[task.task_category || "build"]--;
      }
    }
    otherPages.value = counts;
    totalTasks.value = res.data.total || 0;
    totalPages.value = res.data.total_pages || 0;

    // 加载任务后，检查是否需要启动定时刷新
    startRefreshInterval();
  } catch (err) {
    if (request.signal.aborted || teamId !== teamStore.activeTeamIdForApi) return;
    // Keep the filter, pagination and visible rows consistent if the request failed.
    if (displayed.value) {
      currentPage.value = displayed.value.page;
      statusFilter.value = displayed.value.status;
      categoryFilter.value = displayed.value.category;
    }
    error.value = err.response?.data?.error || err.message || "加载任务列表失败";
  } finally {
    if (request === listRequest) {
      listRequest = null;
      loading.value = false;
    }
  }
}

async function loadSystemQueueSettings() {
  const teamId = teamStore.activeTeamIdForApi;
  if (!teamId) {
    maxConcurrentTasks.value = 10;
    queueRunningCount.value = 0;
    queuePendingCount.value = 0;
    return;
  }
  try {
    const res = await axios.get(`/api/teams/${teamId}/settings`);
    maxConcurrentTasks.value = res.data.max_concurrent_tasks || 10;
    queueRunningCount.value = res.data.running_count || 0;
    queuePendingCount.value = res.data.pending_count || 0;
  } catch (err) {
    console.error("获取团队并发设置失败:", err);
  }
}

function selectStatus(value) {
  if (statusFilter.value === value) return;
  statusFilter.value = value;
  handleFilterChange();
}

function handleFilterChange() {
  currentPage.value = 1;
  loadTasks(false);
}

const terminalFetchInFlight = new Set();

async function fetchTaskTerminalStatus(taskId, index) {
  if (terminalFetchInFlight.has(taskId)) return;
  const teamId = teamStore.activeTeamIdForApi;
  if (!teamId) return;
  terminalFetchInFlight.add(taskId);
  try {
    const res = await axios.get(`/api/build-tasks/${taskId}`, {
      params: { team_id: teamId },
    });
    const data = res.data;
    if (index >= 0 && index < tasks.value.length && tasks.value[index].task_id === taskId) {
      tasks.value[index].status = data.status ?? tasks.value[index].status;
      if (data.completed_at !== undefined) {
        tasks.value[index].completed_at = data.completed_at;
      }
      if (data.error !== undefined) {
        tasks.value[index].error = data.error;
      }
      if (data.file_size !== undefined) {
        tasks.value[index].file_size = data.file_size;
      }
      if (data.started_at !== undefined) {
        tasks.value[index].started_at = data.started_at;
      }
    }
  } catch (err) {
    if (err.response?.status !== 404) {
      console.error("刷新任务终态失败:", taskId, err);
    }
  } finally {
    terminalFetchInFlight.delete(taskId);
  }
}

// 只刷新运行中任务的状态（不刷新整个页面）
async function refreshRunningTasks() {
  const teamId = teamStore.activeTeamIdForApi;
  if (!teamId) {
    return;
  }
  try {
    const res = await axios.get("/api/tasks/running", {
      params: { team_id: teamId },
    });
    const runningTasks = res.data.tasks || [];
    const runningTasksMap = new Map();
    runningTasks.forEach((task) => {
      runningTasksMap.set(task.task_id, task);
    });

    tasks.value.forEach((task, index) => {
      const taskId = task.task_id;
      const updatedTask = runningTasksMap.get(taskId);

      if (updatedTask) {
        tasks.value[index].status = updatedTask.status;
        if (updatedTask.completed_at !== undefined) {
          tasks.value[index].completed_at = updatedTask.completed_at;
        }
        if (updatedTask.error !== undefined) {
          tasks.value[index].error = updatedTask.error;
        }
        if (updatedTask.file_size !== undefined) {
          tasks.value[index].file_size = updatedTask.file_size;
        }
        if (updatedTask.started_at !== undefined) {
          tasks.value[index].started_at = updatedTask.started_at;
        }
      } else if (task.status ==="running" || task.status ==="pending") {
        fetchTaskTerminalStatus(taskId, index);
      }
    });

    const stillRunning = tasks.value.some(
      (t) => t.status ==="running" || t.status ==="pending"
    );
    if (!stillRunning && refreshInterval) {
      clearInterval(refreshInterval);
      refreshInterval = null;
    }
  } catch (err) {
    console.error("刷新运行中任务状态失败:", err);
  }
}

// 另存为流水线
async function saveAsPipeline(task) {
  try {
    // 获取任务配置
    const res = await axios.get(`/api/build-tasks/${task.task_id}/config`, {
      headers: {
        Authorization: `Bearer ${localStorage.getItem("token")}`,
      },
    });

    const config = res.data;

    // 填充流水线表单
    pipelineForm.value = {
      name: `${task.image ||"任务"}_${task.tag ||"latest"}_${new Date()
        .toISOString()
        .slice(0, 10)}`,
      description: `从任务 ${task.task_id.slice(0, 8)} 创建${
        task.source ==="流水线" ?"（流水线触发）" :""
      }`,
      git_url: config.git_url ||"",
      branch: config.branch ||"",
      image_name: config.image_name || task.image ||"",
      tag: config.tag || task.tag ||"latest",
      project_type: config.project_type ||"jar",
      template: config.template ||"",
      template_params: config.template_params || {},
      sub_path: config.sub_path ||"",
      use_project_dockerfile: config.use_project_dockerfile !== false,
      dockerfile_name: config.dockerfile_name ||"Dockerfile",
      source_id: config.source_id || null,
      push: config.should_push || config.push || false,
      selected_services: config.selected_services || null,
      service_push_config: config.service_push_config || null,
      service_template_params: config.service_template_params || null,
      push_mode: config.push_mode ||"multi",
      resource_package_configs:
        config.resource_package_configs || config.resource_package_ids || null,
      trigger_webhook: true,
      trigger_schedule: false,
      cron_expression:"",
      webhook_branch_filter: false,
      webhook_use_push_branch: true,
      branch_tag_mapping: null,
      enabled: true,
    };

    showSaveAsPipelineModal.value = true;
  } catch (err) {
    console.error("获取任务配置失败:", err);
    const errorMsg =
      err.response?.data?.detail || err.message ||"获取任务配置失败";
    toastError(`获取任务配置失败: ${errorMsg}`);
  }
}

function downloadTask(task) {
  if (downloading.value) return;

  downloading.value = task.task_id;
  try {
    triggerBrowserDownload(
      `/api/export-tasks/${task.task_id}/download`,
      exportImageArchiveFilename(task)
    );
  } catch (err) {
    console.error("下载失败:", err);
    toastApiError(err,"下载失败");
    downloading.value = null;
    return;
  }
  setTimeout(() => {
    downloading.value = null;
  }, 500);
}

async function stopTask(task) {
  if (stopping.value) return;

  // 确认对话框
  const taskName = task.image || task.task_type ||"未知任务";
  const taskTag = task.tag ||"latest";
  if (!(await showConfirm({ message: `确定要停止任务"${taskName}:${taskTag}" 吗？`, danger: true }))) {
    return;
  }

  stopping.value = task.task_id;
  error.value = null;

  try {
    if (task.task_category ==="build") {
      await axios.post(`/api/build-tasks/${task.task_id}/stop`);
    } else if (task.task_category ==="deploy") {
      // 部署任务使用构建任务管理器的stop接口（因为部署任务现在也在BuildTaskManager中）
      await axios.post(`/api/build-tasks/${task.task_id}/stop`);
    } else {
      await axios.post(`/api/export-tasks/${task.task_id}/stop`);
    }

    // 刷新任务列表
    await loadTasks();
  } catch (err) {
    console.error("停止任务失败:", err);
    const errorMsg =
      err.response?.data?.detail ||
      err.response?.data?.error ||
      err.message ||"停止失败";
    error.value = `停止任务失败: ${errorMsg}`;
    // 5秒后自动清除错误提示
    setTimeout(() => {
      if (error.value && error.value.includes("停止任务失败")) {
        error.value = null;
      }
    }, 5000);
  } finally {
    stopping.value = null;
  }
}

async function deleteTask(task) {
  const taskName = task.image || task.task_type ||"未知任务";
  const taskTag = task.tag ||"-";
  const status = task.status;

  // 检查任务状态
  if (status ==="running" || status ==="pending") {
    toastError(`无法删除任务：只有停止、完成或失败的任务才能删除（当前状态: ${
        status ==="running" ?"进行中" :"等待中"
      }）\n\n请先停止任务。`);
    return;
  }

  if (!(await showConfirm({ message: `确定要删除任务"${taskName}:${taskTag}" 吗？`, danger: true }))) {
    return;
  }

  deleting.value = task.task_id;
  try {
    if (task.task_category ==="build") {
      await axios.delete(`/api/build-tasks/${task.task_id}`);
    } else if (task.task_category ==="deploy") {
      await axios.delete(`/api/deploy-tasks/${task.task_id}`);
    } else {
      await axios.delete(`/api/export-tasks/${task.task_id}`);
    }
    // 成功删除后刷新列表
    await loadTasks();
  } catch (err) {
    console.error("删除任务失败:", err);
    const errorMsg =
      err.response?.data?.detail ||
      err.response?.data?.error ||
      err.message ||"删除失败";
    error.value = `删除任务失败: ${errorMsg}`;
    // 5秒后自动清除错误提示
    setTimeout(() => {
      if (error.value && error.value.includes("删除任务失败")) {
        error.value = null;
      }
    }, 5000);
  } finally {
    deleting.value = null;
  }
}

async function cleanupAll() {
  if (cleaning.value) return;

  if (!(await showConfirm({ message: `确定要清理所有非运行中的任务吗？\n\n这将清理所有已完成、失败、已停止的任务，清理后的任务无法恢复，请谨慎操作！`, danger: true }))) {
    return;
  }

  cleaning.value = true;
  error.value = null;

  try {
    const res = await axios.post("/api/tasks/cleanup", cleanupPayload());

    toastSuccess(`成功清理 ${res.data.removed_count} 个任务`);
    await loadTasks();
  } catch (err) {
    console.error("清理全部任务失败:", err);
    toastApiError(err,"清理失败");
  } finally {
    cleaning.value = false;
  }
}

async function cleanupByStatus(status) {
  if (cleaning.value) return;

  const statusText = status ==="completed" ?"已完成" :"失败";
  if (!(await showConfirm({ message: `确定要清理所有${statusText}的任务吗？\n\n清理后的任务无法恢复，请谨慎操作！`, danger: true }))) {
    return;
  }

  cleaning.value = true;
  error.value = null;

  try {
    const res = await axios.post("/api/tasks/cleanup", cleanupPayload({ status }));

    toastSuccess(`成功清理 ${res.data.removed_count} 个任务`);
    await loadTasks();
  } catch (err) {
    console.error("清理任务失败:", err);
    toastApiError(err,"清理失败");
  } finally {
    cleaning.value = false;
  }
}

const DEFAULT_CLEANUP_DAYS = 7;

function cleanupPayload(extra = {}) {
  const teamId = teamStore.activeTeamIdForApi;
  if (!teamId) {
    throw new Error("请先选择团队");
  }
  return { team_id: teamId, ...extra };
}

async function cleanupByDays(days) {
  if (cleaning.value) return;

  if (!(await showConfirm({ message: `确定要清理 ${days} 天前的所有任务吗？\n\n清理后的任务无法恢复，请谨慎操作！`, danger: true }))) {
    return;
  }

  cleaning.value = true;
  error.value = null;

  try {
    const res = await axios.post("/api/tasks/cleanup", cleanupPayload({ days }));

    toastSuccess(`成功清理 ${res.data.removed_count} 个任务`);
    await loadTasks();
  } catch (err) {
    console.error("清理任务失败:", err);
    toastApiError(err,"清理失败");
  } finally {
    cleaning.value = false;
  }
}

async function cleanupByDaysPrompt() {
  if (cleaning.value) return;

  const daysInput = prompt(
    `请输入要清理的天数（默认 ${DEFAULT_CLEANUP_DAYS} 天）：`,
    String(DEFAULT_CLEANUP_DAYS)
  );
  if (!daysInput) {
    return;
  }

  const days = parseInt(daysInput, 10);
  if (isNaN(days) || days < 1) {
    toastError("请输入有效的天数（必须大于0）");
    return;
  }

  await cleanupByDays(days);
}

async function cleanupOrphanDirs() {
  if (cleaning.value) return;

  if (!(await showConfirm({ message:"确定要清理所有异常目录吗？\n\n此操作将删除所有没有对应任务的构建上下文目录，无法恢复，请谨慎操作！", danger: true }))) {
    return;
  }

  cleaning.value = true;
  error.value = null;

  try {
    console.log("开始清理异常目录...");
    const res = await axios.post("/api/docker-build/cleanup", {
      cleanup_orphans_only: true,
    });

    console.log("清理异常目录响应:", res);
    console.log("响应数据:", res.data);

    // 检查响应数据
    if (res.data) {
      if (res.data.success === true) {
        const removedCount = res.data.removed_count || 0;
        const freedSpace = res.data.freed_space_mb || 0;
        let message =
          res.data.message ||
          `成功清理 ${removedCount} 个异常目录，释放空间 ${freedSpace} MB`;

        if (res.data.errors && res.data.errors.length > 0) {
          message += `\n\n部分目录清理失败: ${res.data.errors.length} 个`;
        }

        toastInfo(message);

        // 刷新统计信息
        await Promise.all([loadBuildDirStats(), loadExportDirStats()]);
      } else {
        const errorMsg = res.data.message || res.data.detail ||"清理失败";
        toastInfo(typeof errorMsg ==="string" ? errorMsg : String(errorMsg));
      }
    } else {
      console.warn("响应数据为空");
      toastInfo("清理完成，但未收到响应数据");
      await Promise.all([loadBuildDirStats(), loadExportDirStats()]);
    }
  } catch (err) {
    console.error("清理异常目录失败:", err);
    let errorMsg ="清理失败";
    if (err.response) {
      if (err.response.data) {
        if (typeof err.response.data.detail ==="string") {
          errorMsg = err.response.data.detail;
        } else if (typeof err.response.data.message ==="string") {
          errorMsg = err.response.data.message;
        } else if (err.response.data.detail) {
          errorMsg = String(err.response.data.detail);
        } else {
          errorMsg = `清理失败: ${err.response.status} ${
            err.response.statusText ||""
          }`;
        }
      } else {
        errorMsg = `清理失败: ${err.response.status} ${
          err.response.statusText ||""
        }`;
      }
    } else if (err.message) {
      errorMsg = `清理失败: ${err.message}`;
    }

    toastInfo(errorMsg);
  } finally {
    cleaning.value = false;
  }
}

async function cleanupBuildDir() {
  if (cleaning.value) return;

  if (!(await showConfirm({ message:"确定要清空所有编译目录吗？\n\n此操作将删除所有构建上下文目录，无法恢复，请谨慎操作！", danger: true }))) {
    return;
  }

  cleaning.value = true;
  error.value = null;

  try {
    console.log("开始清理编译目录...");
    const res = await axios.post("/api/docker-build/cleanup", {
      keep_days: 0,
    });

    console.log("清理目录响应:", res);
    console.log("响应数据:", res.data);

    // 检查响应数据
    if (res.data) {
      if (res.data.success === true) {
        // 成功情况
        const removedCount = res.data.removed_count || 0;
        const freedSpace = res.data.freed_space_mb || 0;
        let message =
          res.data.message ||
          `成功清空编译目录，删除了 ${removedCount} 个目录，释放空间 ${freedSpace} MB`;

        // 如果有错误信息，也显示出来
        if (res.data.errors && res.data.errors.length > 0) {
          message += `\n\n部分目录清理失败: ${res.data.errors.length} 个`;
        }

        toastInfo(message);

        // 刷新统计信息
        await Promise.all([loadBuildDirStats(), loadExportDirStats()]);
      } else {
        // 失败情况
        const errorMsg = res.data.message || res.data.detail ||"清理失败";
        toastInfo(typeof errorMsg ==="string" ? errorMsg : String(errorMsg));
      }
    } else {
      console.warn("响应数据为空");
      toastInfo("清理完成，但未收到响应数据");
      // 仍然刷新统计信息
      await loadBuildDirStats();
    }
  } catch (err) {
    console.error("清理编译目录失败:", err);
    console.error("错误对象:", err);
    console.error("错误响应:", err.response);
    console.error("错误数据:", err.response?.data);

    let errorMsg ="清理失败";
    if (err.response) {
      if (err.response.data) {
        if (typeof err.response.data.detail ==="string") {
          errorMsg = err.response.data.detail;
        } else if (typeof err.response.data.message ==="string") {
          errorMsg = err.response.data.message;
        } else if (err.response.data.detail) {
          errorMsg = String(err.response.data.detail);
        } else {
          errorMsg = `清理失败: ${err.response.status} ${
            err.response.statusText ||""
          }`;
        }
      } else {
        errorMsg = `清理失败: ${err.response.status} ${
          err.response.statusText ||""
        }`;
      }
    } else if (err.message) {
      errorMsg = `清理失败: ${err.message}`;
    }

    toastInfo(errorMsg);
  } finally {
    cleaning.value = false;
  }
}

// 清理下载目录
async function cleanupExportDir() {
  if (cleaning.value) return;

  if (!(await showConfirm({ message:"确定要清空所有下载文件吗？\n\n此操作将删除所有导出文件，无法恢复，请谨慎操作！", danger: true }))) {
    return;
  }

  cleaning.value = true;

  try {
    const res = await axios.post("/api/exports/cleanup", {
      keep_tasks: true, // 保留任务元数据
    });

    if (res.data.success) {
      const removedCount = res.data.removed_count || 0;
      const freedSpace = res.data.freed_space_mb || 0;
      const message =
        res.data.message ||
        `成功清理了 ${removedCount} 个文件，释放空间 ${freedSpace} MB`;
      toastInfo(message);
      await loadExportDirStats(); // 重新加载统计
    } else {
      toastError(res.data.message || res.data.detail ||"清理失败");
    }
  } catch (err) {
    console.error("清理下载目录失败:", err);
    const errorMsg =
      err.response?.data?.detail ||
      err.response?.data?.message ||
      err.message ||"清理失败";
    toastInfo(errorMsg);
  } finally {
    cleaning.value = false;
  }
}

// 清理N天前的下载文件
async function cleanupExportDirDays() {
  if (cleaning.value) return;

  const days = prompt("请输入要清理多少天前的文件（例如：7 表示清理7天前的文件）："
  );
  if (!days || isNaN(days) || parseInt(days) <= 0) {
    return;
  }

  if (!(await showConfirm({ message: `确定要清理 ${days} 天前的下载文件吗？\n\n此操作不可恢复，请谨慎操作！`, danger: true }))) {
    return;
  }

  cleaning.value = true;

  try {
    const res = await axios.post("/api/exports/cleanup", {
      days: parseInt(days),
      keep_tasks: true, // 保留任务元数据
    });

    if (res.data.success) {
      const removedCount = res.data.removed_count || 0;
      const freedSpace = res.data.freed_space_mb || 0;
      const message =
        res.data.message ||
        `成功清理了 ${removedCount} 个文件，释放空间 ${freedSpace} MB`;
      toastInfo(message);
      await loadExportDirStats(); // 重新加载统计
    } else {
      toastError(res.data.message || res.data.detail ||"清理失败");
    }
  } catch (err) {
    console.error("清理下载目录失败:", err);
    const errorMsg =
      err.response?.data?.detail ||
      err.response?.data?.message ||
      err.message ||"清理失败";
    toastInfo(errorMsg);
  } finally {
    cleaning.value = false;
  }
}

// 从任务保存为流水线
async function savePipelineFromTask() {
  if (saving.value) return;

  if (!pipelineForm.value.name) {
    toastError("请输入流水线名称");
    return;
  }

  if (!pipelineForm.value.git_url) {
    toastError("Git 仓库地址不能为空");
    return;
  }

  saving.value = true;
  error.value = null;

  try {
    const payload = {
      name: pipelineForm.value.name,
      description: pipelineForm.value.description,
      git_url: pipelineForm.value.git_url,
      branch: pipelineForm.value.branch,
      project_type: pipelineForm.value.project_type,
      template: pipelineForm.value.template,
      image_name: pipelineForm.value.image_name,
      tag: pipelineForm.value.tag,
      push: pipelineForm.value.push,
      template_params: pipelineForm.value.template_params,
      sub_path: pipelineForm.value.sub_path,
      use_project_dockerfile: pipelineForm.value.use_project_dockerfile,
      dockerfile_name: pipelineForm.value.dockerfile_name ||"Dockerfile",
      source_id: pipelineForm.value.source_id || null,
      selected_services: pipelineForm.value.selected_services || null,
      service_push_config: pipelineForm.value.service_push_config || null,
      service_template_params:
        pipelineForm.value.service_template_params || null,
      push_mode: pipelineForm.value.push_mode ||"multi",
      resource_package_configs:
        pipelineForm.value.resource_package_configs || null,
      enabled: pipelineForm.value.enabled,
      cron_expression: pipelineForm.value.trigger_schedule
        ? pipelineForm.value.cron_expression
        : null,
      webhook_branch_filter: pipelineForm.value.webhook_branch_filter || false,
      webhook_use_push_branch:
        pipelineForm.value.webhook_use_push_branch !== false,
      branch_tag_mapping: pipelineForm.value.branch_tag_mapping || null,
    };

    await axios.post("/api/pipelines", payload, {
      headers: {
        Authorization: `Bearer ${localStorage.getItem("token")}`,
      },
    });

    toastSuccess("流水线创建成功！");
    showSaveAsPipelineModal.value = false;
    // 可以跳转到流水线页面或刷新
  } catch (err) {
    console.error("保存流水线失败:", err);
    const errorMsg =
      err.response?.data?.detail || err.message ||"保存流水线失败";
    error.value = `保存流水线失败: ${errorMsg}`;
    toastError(`保存流水线失败: ${errorMsg}`);
  } finally {
    saving.value = false;
  }
}

// 重新构建任务
async function rebuildTask(task) {
  if (rebuilding.value) return;

  // 确认对话框
  const taskName = task.image || task.task_type ||"未知任务";
  const taskTag = task.tag ||"latest";
  if (!(await showConfirm({ message: `确定要重新构建任务"${taskName}:${taskTag}" 吗？` }))) {
    return;
  }

  rebuilding.value = task.task_id;
  error.value = null;

  try {
    await ensureTeamContextForTasks();
    const teamId = teamStore.activeTeamIdForApi;
    if (!teamId) {
      throw new Error("请先加入或选择团队后再操作");
    }
    // 优先使用后端重试API，它会使用任务保存的完整JSON配置
    const res = await axios.post(
      `/api/build-tasks/${task.task_id}/retry`,
      {},
      {
        headers: {
          Authorization: `Bearer ${localStorage.getItem("token")}`,
        },
      }
    );

    if (res.data && res.data.new_task_id) {
      registerTask(res.data.new_task_id, {
        task_type:"build",
        image: task.image,
        tag: task.tag ||"latest",
      });
      toastSuccess(`任务重试成功！\n新任务 ID: ${res.data.new_task_id}`);
      await loadTasks(); // 刷新任务列表
    } else {
      throw new Error("重试响应格式错误");
    }
  } catch (err) {
    console.error("重新构建失败:", err);
    const errorMsg =
      err.response?.data?.detail ||
      err.response?.data?.error ||
      err.message ||"重新构建失败";
    error.value = `重新构建失败: ${errorMsg}`;
    toastError(`重新构建失败: ${errorMsg}`);
    // 5秒后自动清除错误提示
    setTimeout(() => {
      if (error.value && error.value.includes("重新构建失败")) {
        error.value = null;
      }
    }, 5000);
  } finally {
    rebuilding.value = null;
  }
}

// 重试导出任务
async function retryExportTask(task) {
  if (retrying.value) return;

  // 检查任务状态，只有失败或停止的任务才能重试
  if (task.status !=="failed" && task.status !=="stopped") {
    toastError(`无法重试：只有失败或停止的任务才能重试（当前状态: ${task.status}）`);
    return;
  }

  // 确认对话框
  const taskName = task.image ||"未知任务";
  const taskTag = task.tag ||"latest";
  if (!(await showConfirm({ message: `确定要重试导出任务"${taskName}:${taskTag}" 吗？` }))) {
    return;
  }

  retrying.value = task.task_id;
  error.value = null;

  try {
    // 从任务信息中提取导出参数
    const config = {
      image: task.image,
      tag: task.tag ||"latest",
      compress: task.compress ||"none",
      registry: task.registry || null,
      use_local: task.use_local || false,
    };

    // 验证必要参数
    if (!config.image) {
      throw new Error("任务缺少镜像名称，无法重试导出");
    }

    console.log("🔄 重试导出任务:", task.task_id);

    // 调用重试 API（使用任务 ID 重试，而不是创建新任务）
    const res = await axios.post(`/api/export-tasks/${task.task_id}/retry`);

    if (res.data.success) {
      registerTask(task.task_id, {
        task_type:"export",
        image: task.image,
        tag: task.tag ||"latest",
      });
      toastSuccess(`重试导出任务已启动！\n任务 ID: ${task.task_id}`);
      // 刷新任务列表
      await loadTasks();
    } else {
      throw new Error(res.data.message ||"重试导出失败");
    }
  } catch (err) {
    console.error("重试导出失败:", err);
    const errorMsg =
      err.response?.data?.detail ||
      err.response?.data?.error ||
      err.message ||"重试导出失败";
    // 显示错误提示
    toastError(`重试导出失败: ${errorMsg}`);
    error.value = `重试导出失败: ${errorMsg}`;
    // 5秒后自动清除错误提示
    setTimeout(() => {
      if (error.value && error.value.includes("重试导出失败")) {
        error.value = null;
      }
    }, 5000);
  } finally {
    retrying.value = null;
  }
}

// 重试部署任务
async function retryDeployTask(task) {
  if (retryingDeploy.value) return;

  // 检查任务状态，只有失败、停止或已完成的任务才能重试
  if (
    task.status !=="failed" &&
    task.status !=="stopped" &&
    task.status !=="completed"
  ) {
    toastSuccess(`无法重试：只有失败、停止或已完成的任务才能重试（当前状态: ${task.status}）`);
    return;
  }

  // 确认对话框
  const taskName = task.image || task.task_id.substring(0, 8);
  if (!(await showConfirm({ message: `确定要重试部署任务"${taskName}" 吗？` }))) {
    return;
  }

  retryingDeploy.value = task.task_id;
  error.value = null;

  try {
    const res = await axios.post(`/api/deploy-tasks/${task.task_id}/retry`);
    if (res.data.success) {
      registerTask(task.task_id, {
        task_type:"deploy",
        image: task.image,
      });
      toastInfo("部署任务已重新启动");
      await loadTasks();
    } else {
      throw new Error(res.data.message ||"重试失败");
    }
  } catch (err) {
    console.error("重试部署任务失败:", err);
    const errorMsg = err.response?.data?.detail || err.message ||"重试失败";
    error.value = `重试部署任务失败: ${errorMsg}`;
    toastError(`重试部署任务失败: ${errorMsg}`);
    // 5秒后自动清除错误提示
    setTimeout(() => {
      if (error.value && error.value.includes("重试部署任务失败")) {
        error.value = null;
      }
    }, 5000);
  } finally {
    retryingDeploy.value = null;
  }
}

// 监听任务创建事件
let taskCreatedRefreshTimer = null;
let taskFinishedRefreshTimer = null;

function handleTaskCreated(event) {
  console.log("收到任务创建事件，刷新任务列表:", event.detail);
  if (taskCreatedRefreshTimer) clearTimeout(taskCreatedRefreshTimer);
  taskCreatedRefreshTimer = setTimeout(async () => {
    taskCreatedRefreshTimer = null;
    currentPage.value = 1;
    categoryFilter.value ="";
    await ensureTeamContextForTasks();
    loadTasks();
  }, 500);
}

function handleTaskFinished(event) {
  const detail = event?.detail || {};
  if (detail.terminal === false) return;
  if (taskFinishedRefreshTimer) clearTimeout(taskFinishedRefreshTimer);
  taskFinishedRefreshTimer = setTimeout(() => {
    taskFinishedRefreshTimer = null;
    loadTasks(false);
  }, 400);
}

onMounted(async () => {

  // 监听任务创建事件
  window.addEventListener("taskCreated", handleTaskCreated);
  window.addEventListener("taskFinished", handleTaskFinished);
  window.addEventListener("team-context-changed", onTeamContextChanged);
  // 检查是否有从仪表盘传递过来的筛选条件
  const statusFilterFromStorage = sessionStorage.getItem("taskStatusFilter");
  if (statusFilterFromStorage) {
    statusFilter.value = statusFilterFromStorage;
    sessionStorage.removeItem("taskStatusFilter"); // 使用后清除
  }
  await ensureTeamContextForTasks();
  await loadTasks();
});

watch(
  () => teamStore.activeTeamId,
  (id) => {
    if (id) {
      loadTasks();
    }
  }
);

function onTeamContextChanged() {
  ensureTeamContextForTasks().then(() => loadTasks());
}

onUnmounted(() => {
  window.removeEventListener("team-context-changed", onTeamContextChanged);

  // 移除任务创建事件监听器
  window.removeEventListener("taskCreated", handleTaskCreated);
  window.removeEventListener("taskFinished", handleTaskFinished);

  if (refreshInterval) {
    clearInterval(refreshInterval);
  }
  if (taskCreatedRefreshTimer) clearTimeout(taskCreatedRefreshTimer);
  if (taskFinishedRefreshTimer) clearTimeout(taskFinishedRefreshTimer);

  listRequest?.abort();
});
</script>

<style scoped>
.task-progress { animation: reveal-progress 0s 250ms backwards; }
@keyframes reveal-progress { from { opacity: 0; } to { opacity: 1; } }
/* Keep a single set of task actions across desktop and narrow workspaces. */
@container workspace (min-width: 56rem) {
  .version-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
}
@container workspace (width < 56rem) {
  .task-list :deep(tbody tr) { grid-template-areas: "name state" "version version" "source source" "time actions"; grid-template-rows: auto auto 1fr auto; }
  .task-name { grid-area: name; }
  .task-version { grid-area: version; }
  .version-text { overflow-wrap: anywhere; }
  .no-version { display: none; }
  .task-source { grid-area: source; display: flex; align-items: center; gap: .75rem; font-size: .8rem; }
  .task-state { grid-area: state; text-align: right; }
  .task-time { grid-area: time; }
  .task-actions { grid-area: actions; }
  .task-list :deep(.task-time), .task-list :deep(.task-actions) { border-top: 1px solid hsl(var(--border)); padding-top: .75rem; }
}
@container workspace (width < 20rem) {
  .task-list :deep(tbody tr) { grid-template-areas: "name state" "version version" "source source" "time time" "actions actions"; grid-template-rows: auto; }
  .task-list :deep(.task-actions) { border: 0; padding-top: 0; }
}
</style>
