<template>
  <FormDialog :model-value="!!task" title="运行追踪" @update:model-value="!$event && emit('close')">
    <div v-if="ci" class="space-y-4 text-sm">
      <div class="space-y-1 break-all">
        <div class="flex flex-wrap items-center gap-2">
          <Badge>{{ task.task_id ? '第 ' + ci.attempt + ' 次执行' : '触发事件' }}</Badge>
          <span>{{ ci.actor || task.trigger_source }}</span>
          <span class="text-muted-foreground">{{ formatDateTime(task.triggered_at) }}</span>
        </div>
        <p>{{ ci.ref }} · <code>{{ ci.commit || '无提交' }}</code></p>
        <p v-if="task.status === 'running' && ci.jobs?.length === 0" class="text-muted-foreground">等待 NUC 执行器或准备构建环境</p>
        <p v-if="ci.reason">{{ ci.reason }}</p>
        <p v-if="task.error" class="text-destructive">{{ task.error }}</p>
      </div>
      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2 text-xs">
        <template v-for="[name, value] in fields" :key="name">
          <dt class="text-muted-foreground">{{ name }}</dt>
          <dd class="break-all font-mono">{{ value }}</dd>
        </template>
      </dl>
      <section v-for="(job, i) in ci.jobs" :key="i" class="rounded-md border">
        <div v-for="(row, n) in [job, ...job.steps]" :key="n"
          class="flex items-center gap-3 border-b px-3 py-2 last:border-0"
          :class="n === 0 ? 'bg-muted/50 font-medium' : 'pl-5 text-xs'">
          <span class="min-w-0 flex-1 break-words">{{ n ? n + '. ' : '' }}{{ row.name }}</span>
          <span v-if="row.duration_ms != null" class="tabular-nums text-muted-foreground">
            {{ row.duration_ms < 1000 ? row.duration_ms + ' ms' : (row.duration_ms / 1000).toFixed(1) + ' s' }}
          </span>
          <Badge :variant="state(row)[1]">{{ state(row)[0] }}</Badge>
        </div>
      </section>
    </div>
    <template #footer>
      <Button v-if="ci?.jobs" variant="outline" @click="emit('attempts', ci.run_id)">查看同次运行</Button>
      <Button variant="secondary" @click="emit('close')">关闭</Button>
    </template>
  </FormDialog>
</template>
<script setup>
import { computed } from "vue";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import Badge from "@/components/ui/badge/Badge.vue";
import Button from "@/components/ui/button/Button.vue";
import { formatDateTime } from "@/utils/pipelineDisplay";

const props = defineProps({ task: Object });
const emit = defineEmits(["close", "attempts"]);
const ci = computed(() => props.task?.ci);
const fields = computed(() => [
  [props.task.task_id ? "运行 ID" : "事件 ID", ci.value.run_id],
  ["触发平台", ci.value.delivery?.platform], ["投递 ID", ci.value.delivery?.delivery_id],
  ["任务 ID", props.task.task_id], ["上次任务", ci.value.parent_task_id],
  ["原任务", ci.value.original_task_id], ["构建节点", ci.value.builder],
  ["源码 SHA256", ci.value.source_sha256], ["配置 SHA256", ci.value.config_sha256],
].filter(([, value]) => value));
function state(row) {
  if (row.status === "running" && !["pending", "running"].includes(props.task.status)) return ["已中断", "warning"];
  return { running: ["运行中", "info"], success: ["成功", "success"], failure: ["失败", "danger"],
    skipped: ["跳过", "default"] }[row.status] || ["未知", "default"];
}
</script>
