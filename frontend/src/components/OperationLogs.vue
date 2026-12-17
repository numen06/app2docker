<template>
  <div class="min-w-0 space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <UiTabs v-if="auth.isGlobalAdmin" v-model="scope" :items="[
        { value: 'team', label: '团队操作' }, { value: 'system', label: '系统操作' }, { value: 'auth', label: '登录与退出' }
      ]" />
      <div class="ml-auto flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" :disabled="loading" @click="loadLogs()">
          <AppIcon name="sync-alt" :spin="loading" />刷新
        </Button>
        <DropdownMenu v-if="scope === 'team' && team.canManageTeam">
          <template #trigger>
            <Button variant="outline" size="sm"><AppIcon name="trash-alt" />清理日志<AppIcon name="chevron-down" /></Button>
          </template>
          <DropdownMenuItem v-for="days in [7,30,90]" :key="days" @select="clearLogs(days)">保留最近 {{ days }} 天</DropdownMenuItem>
          <DropdownMenuItem class="text-destructive" @select="clearLogs(null)">清空团队日志</DropdownMenuItem>
        </DropdownMenu>
      </div>
    </div>
    <div class="panel space-y-3 p-4">
      <div class="flex flex-wrap items-center justify-between gap-2 text-sm">
        <span class="text-muted-foreground">{{ authEvents ? "全局认证日志 · 仅系统管理员可见" : systemEvents ? "未归属团队的操作 · 仅系统管理员可见" : "当前团队 · 保留最近 90 天" }}</span>
        <span class="tabular-nums" role="status">{{ loading ? "正在查询…" : "共 " + totalLogs + " 条" }}</span>
      </div>
      <div class="grid min-w-0 grid-cols-1 gap-3 @min-[32rem]/workspace:grid-cols-2 @min-[64rem]/workspace:grid-cols-[1fr_1.15fr_1.15fr_1.15fr_auto]">
        <Input v-model="filterUsername" aria-label="按用户名筛选" placeholder="输入完整用户名" class="min-w-0" />
        <NativeSelect v-model="filterOperation" aria-label="操作类型" class="min-w-0">
          <option value="">全部操作</option>
          <option v-for="item in options" :key="item.value" :value="item.value">{{ item.label }}</option>
        </NativeSelect>
        <div class="flex min-w-0 items-center gap-2">
          <span class="shrink-0 text-xs text-muted-foreground">开始</span>
          <Input v-model="start" type="date" aria-label="开始日期" :max="end || undefined" class="min-w-0 flex-1" />
        </div>
        <div class="flex min-w-0 items-center gap-2">
          <span class="shrink-0 text-xs text-muted-foreground">结束</span>
          <Input v-model="end" type="date" aria-label="结束日期" :min="start || undefined" class="min-w-0 flex-1" />
        </div>
        <Button variant="ghost" :disabled="!hasFilters" @click="resetFilters">重置筛选</Button>
      </div>
    </div>
    <AlertBanner :message="error" />
    <EmptyState v-if="!loading && !error && !logs.length" :message="hasFilters ? '没有匹配的操作日志' : '暂无操作日志'" />
    <div v-if="logs.length" class="space-y-4" :aria-busy="loading">
      <Table stacked min-width-class="table-fixed [overflow-wrap:anywhere]">
        <TableHeader><TableRow>
          <TableHead class="w-44">时间</TableHead><TableHead class="w-32">操作人</TableHead>
          <TableHead class="w-44">操作</TableHead><TableHead>详情</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          <TableRow v-for="log in logs" :key="log.id">
            <TableCell data-label="时间" class="text-xs tabular-nums text-muted-foreground">{{ formatTime(log.timestamp) }}</TableCell>
            <TableCell data-label="操作人" class="font-medium">{{ log.username || "—" }}</TableCell>
            <TableCell data-label="操作">
              <span class="inline-block max-w-full rounded px-2 py-1 text-xs font-medium" :class="tone(log.operation)">
                {{ getOperationLogLabel(log.operation) }}
              </span>
            </TableCell>
            <TableCell data-label="详情" class="min-w-0">
              <details v-if="log.details && Object.keys(log.details).length" class="min-w-0 max-w-full">
                <summary class="cursor-pointer text-sm text-muted-foreground hover:text-primary">{{ summary(log.details) }}</summary>
                <RouterLink v-if="log.build_task_id" :to="{ name: 'build-task', params: { taskId: log.build_task_id } }"
                  class="mt-2 inline-flex text-sm font-medium text-primary hover:underline">查看构建任务</RouterLink>
                <pre class="mt-2 max-h-60 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs [overflow-wrap:anywhere]">{{ JSON.stringify(log.details, null, 2) }}</pre>
              </details>
              <span v-else class="text-muted-foreground">—</span>
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
      <PaginationBar :page="currentPage" :page-size="pageSize" :total="totalLogs" :total-pages="totalPages" @update:page="onPageChange" />
    </div>
  </div>
</template>

<script setup>
import { toastSuccess, toastApiError } from "@/utils/notify";
import { showConfirm } from "@/composables/useConfirm";
import { useTeamStore } from "@/stores/team";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import axios from "axios";
import { useAuthStore } from "@/stores/auth";
import EmptyState from "@/components/ui/EmptyState.vue";
import PaginationBar from "@/components/ui/PaginationBar.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import DropdownMenu from "@/components/ui/dropdown/DropdownMenu.vue";
import DropdownMenuItem from "@/components/ui/dropdown/DropdownMenuItem.vue";
import Table from "@/components/ui/table/Table.vue";
import TableHeader from "@/components/ui/table/TableHeader.vue";
import TableBody from "@/components/ui/table/TableBody.vue";
import TableRow from "@/components/ui/table/TableRow.vue";
import TableHead from "@/components/ui/table/TableHead.vue";
import TableCell from "@/components/ui/table/TableCell.vue";
import {
  OPERATION_LOG_FILTER_OPTIONS,
  getOperationLogLabel,
} from "@/constants/operationLogActions.js";

const logs = ref([]);
const loading = ref(false);
const error = ref("");
const filterUsername = ref("");
const filterOperation = ref("");
const team = useTeamStore();
const auth = useAuthStore();
const scope = ref("team");
const systemEvents = computed(() => auth.isGlobalAdmin && scope.value === "system");
const authEvents = computed(() => auth.isGlobalAdmin && scope.value === "auth");
const options = computed(() => OPERATION_LOG_FILTER_OPTIONS.filter(o => ["login","logout"].includes(o.value) === authEvents.value));
const start = ref("");
const end = ref("");
const hasFilters = computed(() => Boolean(start.value || end.value || filterUsername.value || filterOperation.value));
const currentPage = ref(1);
const pageSize = 15;
const totalLogs = ref(0);
const totalPages = ref(0);
let controller, debounce;

function resetFilters() {
  filterUsername.value = filterOperation.value = start.value = end.value = "";
}
function tone(action) {
  if (/delete|clear|reject|disable|revoke|stop/.test(action)) return "bg-red-50 text-red-700";
  if (/login|create|add|approve|complete|enable/.test(action)) return "bg-emerald-50 text-emerald-800";
  if (/update|edit|change|toggle/.test(action)) return "bg-amber-50 text-amber-800";
  return "bg-blue-50 text-blue-700";
}
function summary(details) {
  if (typeof details.task_id === "string") {
    const context = [details.pipeline_name, details.tag_name || details.branch, details.profile]
      .filter(v => typeof v === "string" && v).join(" · ");
    return [context.length > 54 ? context.slice(0, 53) + "…" : context,
      "#" + details.task_id.slice(0, 8)].filter(Boolean).join(" · ");
  }
  const parts = [details.host_type, details.name || details.app_name || details.pipeline_name ||
    details.image || details.username || details.task_id || details.host_id || details.message || details.pipeline_id || details.ip];
  const value = parts.filter(v => typeof v === "string" && v).join(" · ");
  return value ? value.slice(0, 65) + (value.length > 65 ? "…" : "") : "查看 " + Object.keys(details).length + " 项详情";
}

function onPageChange(page) {
  if (loading.value || page === currentPage.value) return;
  loadLogs(page);
}
function formatTime(value) {
  return value?.slice(0, 19).replace("T"," ") || "—";
}

async function loadLogs(page = currentPage.value) {
  clearTimeout(debounce);
  controller?.abort();
  if (start.value && end.value && start.value > end.value) {
    error.value = "开始日期不能晚于结束日期";
    logs.value = [];
    totalLogs.value = 0;
    loading.value = false;
    return;
  }
  controller = new AbortController();
  const { signal } = controller;
  loading.value = true;
  error.value = "";
  try {
    const params = { page, page_size: pageSize, username: filterUsername.value.trim() || undefined,
      auth_events: authEvents.value, system_events: systemEvents.value, operation: filterOperation.value || undefined,
      start_date: start.value || undefined, end_date: end.value || undefined };
    const { data } = await axios.get("/api/operation-logs", { params, signal });
    if (signal.aborted) return;
    if (data.total_pages && page > data.total_pages) return loadLogs(data.total_pages);
    logs.value = data.logs || [];
    totalLogs.value = data.total;
    totalPages.value = data.total_pages;
    currentPage.value = page;
  } catch (err) {
    if (signal.aborted) return;
    error.value = err.response?.data?.detail || "加载操作日志失败";
    logs.value = [];
    totalLogs.value = 0;
  } finally {
    if (!signal.aborted) loading.value = false;
  }
}

async function clearLogs(days) {
  let confirmMessage ="";
  if (days === null) {
    confirmMessage ="确定要清空当前团队的所有操作日志吗？此操作不可恢复！";
  } else {
    confirmMessage = `确定要清理操作日志吗？将保留最近 ${days} 天的日志，其他日志将被删除。`;
  }
  if (!(await showConfirm({ message: confirmMessage }))) return;

  try {
    const params = days ? { days } : {};
    const res = await axios.delete("/api/operation-logs", { params });
    toastSuccess(res.data.message ||"清理成功");
    currentPage.value = 1;
    await loadLogs();
  } catch (err) {
    toastApiError(err,"清理失败");
  }
}

watch(scope, () => {
  resetFilters();
  logs.value = [];
  totalLogs.value = 0;
});
watch([scope, filterUsername, filterOperation, start, end], (values, old) => {
  clearTimeout(debounce);
  controller?.abort();
  loading.value = true;
  debounce = setTimeout(() => loadLogs(1), values[1] && values[1] !== old[1] ? 300 : 0);
});
onMounted(() => loadLogs());
onBeforeUnmount(() => {
  clearTimeout(debounce);
  controller?.abort();
});
</script>
