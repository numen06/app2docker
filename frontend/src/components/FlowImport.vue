<script setup>
import { computed } from "vue";
import Badge from "@/components/ui/badge/Badge.vue";
import Button from "@/components/ui/button/Button.vue";

const props = defineProps({ pipeline: { type: Object, required: true }, compact: Boolean });
defineEmits(["open", "back"]);
const flow = computed(() => props.pipeline.template_params.flow);
const source = computed(() => flow.value.upstream ? "上游 Flow #" + flow.value.upstream
  : flow.value.repository.split("/").pop().replace(/\.git$/, "") + " · " + flow.value.branch);
const statuses = {
  nuc: "NUC 已读取分支", provider: "仅云效已核对分支", upstream: "上游配置已导入",
  missing: "缺少上游配置", unverified: "分支待核对",
};
const triggers = { CODE_WEBHOOK: "代码事件", PIPELINE_WEBHOOK: "流水线回调", PIPELINE_LIFECYCLE: "上游状态变化" };
</script>
<template>
  <div :class="compact ? 'flex h-full flex-col gap-3 p-4' : 'space-y-4'" class="min-w-0 [overflow-wrap:anywhere]">
    <header class="flex flex-wrap items-center gap-2">
      <Button v-if="!compact" size="sm" variant="outline" @click="$emit('back')">返回</Button>
      <Badge variant="info">云效 #{{ flow.id }}</Badge>
      <Badge>{{ flow.category }} {{ flow.variant }}</Badge>
      <Badge>已禁用</Badge>
    </header>
    <h2 class="text-base font-semibold">{{ pipeline.name }}</h2>
    <div class="space-y-2 text-sm" :class="compact ? 'flex-1' : 'panel p-4'">
      <p class="font-medium">{{ compact ? source : flow.upstream ? source + ' · ' + flow.branch : flow.repository + ' · ' + flow.branch }}</p>
      <p class="flex flex-wrap items-center gap-2">
        <Badge :variant="['nuc','upstream'].includes(flow.status) ? 'success' : 'warning'">{{ statuses[flow.status] }}</Badge>
        <span class="text-xs text-muted-foreground">{{ flow.jobs.length }} 个作业 · {{ flow.steps }} 个步骤</span>
      </p>
      <template v-if="!compact">
        <p v-if="flow.commit" class="font-mono text-xs">Git {{ flow.commit }}</p>
        <p>原触发方式 · {{ flow.triggers.map(t => triggers[t] || t).join("、") || "未登记自动触发" }}</p>
        <p class="text-xs text-muted-foreground">配置版本 {{ flow.revision }} · SHA-256 {{ flow.sha256 }}</p>
      </template>
    </div>
    <Button v-if="compact" size="sm" variant="outline" class="w-full" @click="$emit('open')">查看导入详情</Button>
    <template v-else>
      <section class="panel space-y-2 p-4 text-sm">
        <h3 class="font-semibold">切换前核验</h3>
        <p>当前仅导入配置。App2Docker 不执行这些步骤，不响应触发，也不发布。云效原触发保持不变。</p>
        <ul class="list-disc space-y-1 pl-5 text-muted-foreground">
          <li v-for="reason in flow.blockers" :key="reason">{{ reason }}</li>
        </ul>
      </section>
      <section class="space-y-3">
        <h3 class="font-semibold">Flow · 原流水线作业</h3>
        <div class="flex flex-wrap items-center gap-2 text-sm">
          <Badge>{{ flow.upstream ? '上游 Flow #' + flow.upstream : 'Git · ' + flow.branch }}</Badge>
          <template v-for="(job,index) in flow.jobs" :key="index">
            <span aria-hidden="true">→</span><Badge>{{ job.stage }} · {{ job.name }}</Badge>
          </template>
        </div>
        <article v-for="(job, j) in flow.jobs" :key="j" class="panel space-y-3 p-4 text-sm">
          <h4 class="font-medium">{{ j + 1 }}. {{ job.stage }} / {{ job.name }}</h4>
          <ol class="divide-y">
            <li v-for="(step, i) in job.steps" :key="i" class="space-y-1 py-2">
              <div class="flex flex-wrap items-center gap-2"><Badge>{{ step.kind }}</Badge>{{ step.name }}</div>
              <p v-if="step.image" class="text-xs text-muted-foreground">{{ step.image }}{{ step.tag ? ':' + step.tag : '' }}</p>
              <p v-if="step.dockerfile" class="text-xs">构建文件 · {{ step.dockerfile }}</p>
              <p v-if="step.group" class="text-xs">原主机组 · {{ step.group }}</p>
              <p v-if="step.artifact" class="text-xs">制品路径 · {{ step.artifact }}</p>
            </li>
          </ol>
        </article>
      </section>
    </template>
  </div>
</template>
<style scoped>
.pipeline-card > div:only-child { grid-row: 1 / -1; }
</style>
