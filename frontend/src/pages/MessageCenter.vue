<script setup>
import { computed, ref } from "vue";
import { Bell, CheckCheck, RefreshCw } from "lucide-vue-next";
import Button from "@/components/ui/button/Button.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import EmptyState from "@/components/ui/EmptyState.vue";

const props = defineProps({ items: Array, unread: Number, loading: Boolean, error: String });
const emit = defineEmits(["read", "refresh"]);
const tab = ref("all");
const unreadOnly = ref(false);
const labels = { build: "构建任务", deploy: "部署任务", export: "导出任务", approval: "团队申请" };
const states = {
  pending: ["待审批", "bg-amber-50 text-amber-800"],
  approved: ["已通过", "bg-emerald-50 text-emerald-800"],
  running: ["执行中", "bg-blue-50 text-blue-700"],
  completed: ["已完成", "bg-emerald-50 text-emerald-800"],
  rejected: ["已拒绝", "bg-red-50 text-red-700"],
  failed: ["失败", "bg-red-50 text-red-700"],
  stopped: ["已停止", "bg-slate-100 text-slate-700"],
};
const visible = computed(() => props.items.filter(item =>
  (!unreadOnly.value || !item.read) &&
  (tab.value === "all" || (tab.value === "team") === (item.kind === "approval"))
));

function target(item) {
  if (item.kind === "approval") return { name: "request-info", params: { resourceId: item.resource_id } };
  if (item.kind === "export") return { path: "/app/tasks", query: { category: "export" } };
  return { name: item.kind === "deploy" ? "deploy-task" : "build-task", params: { taskId: item.resource_id } };
}
</script>

<template>
  <div class="mx-auto max-w-5xl space-y-4">
    <div class="flex flex-wrap items-center gap-2">
      <UiTabs v-model="tab" :items="[
        { value: 'all', label: '全部' }, { value: 'tasks', label: '任务提醒' }, { value: 'team', label: '团队申请' }
      ]" />
      <div class="flex flex-wrap items-center gap-2 sm:ml-auto">
        <Button size="sm" :variant="unreadOnly ? 'default' : 'outline'" :aria-pressed="unreadOnly"
          @click="unreadOnly = !unreadOnly">只看未读</Button>
        <Button size="sm" variant="outline" :disabled="!unread"
          @click="emit('read', items.filter(i => !i.read).map(i => i.id))"><CheckCheck />全部已读</Button>
        <Button size="icon" variant="ghost" aria-label="刷新消息" @click="emit('refresh')"><RefreshCw /></Button>
      </div>
    </div>
    <AlertBanner :message="error" />
    <p v-if="loading" role="status" class="text-sm text-muted-foreground">正在加载消息…</p>
    <EmptyState v-else-if="!visible.length && !error" icon="inbox" :message="unreadOnly ? '暂无未读消息' : '暂无消息'" />
    <ul v-else class="panel divide-y">
      <li v-for="item in visible" :key="item.id">
        <RouterLink :to="target(item)" @click="!item.read && emit('read', [item.id])"
          class="flex items-start gap-3 p-4 text-foreground hover:bg-muted/50 hover:no-underline">
          <span class="relative mt-0.5 grid size-8 shrink-0 place-items-center rounded-full bg-muted">
            <Bell class="size-4 text-muted-foreground" />
            <span v-if="!item.read" class="absolute right-0 top-0 size-2.5 rounded-full bg-primary ring-2 ring-card"><span class="sr-only">未读</span></span>
          </span>
          <div class="min-w-0 grow">
            <div class="flex flex-wrap items-center gap-2 text-sm">
              <span class="font-medium">{{ labels[item.kind] }}</span>
              <span class="rounded px-1.5 text-xs leading-5" :class="states[item.status]?.[1]">{{ states[item.status]?.[0] || item.status }}</span>
              <time class="text-xs tabular-nums text-muted-foreground sm:ml-auto" :datetime="item.time">{{ item.time.slice(0, 16).replace('T', ' ') }}</time>
            </div>
            <p class="mt-1 line-clamp-2 text-sm [overflow-wrap:anywhere]" :class="item.read ? 'text-muted-foreground' : 'font-medium'">{{ item.title }}</p>
          </div>
        </RouterLink>
      </li>
    </ul>
  </div>
</template>
