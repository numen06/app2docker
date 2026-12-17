<script setup>
const { detail } = defineProps({ detail: { type: Object, required: true } });
const actions = { migrate: "迁入", create: "新增", edit: "修改", rotate: "更换", enable: "启用", disable: "停用", use: "调用", publish: "发布前校验", denied: "拒绝" };
const events = detail.events;
const pipelineName = id => detail.pipelines.find(p => p.id === id)?.name || id;
</script>
<template>
  <h2 class="mb-2 font-semibold">{{ detail.name }}</h2>
      <div class="text-sm text-muted-foreground">最近 100 条操作与调用记录</div>
      <div v-for="(event,i) in events" :key="i" class="space-y-1 border-b py-3 text-sm">
        <div class="flex justify-between gap-3"><strong>{{ actions[event.action] || event.action }}</strong>{{ new Date(event.created).toLocaleString() }}</div>
        <p v-if="event.pipeline_id">{{ pipelineName(event.pipeline_id) }}</p>
        <RouterLink v-if="event.task_id" :to="{name:'build-task', params:{taskId:event.task_id}}" class="break-all text-xs">任务 {{ event.task_id }}</RouterLink>
        <p v-if="event.actor" class="break-all text-xs">操作人 {{ event.actor }}</p>
      </div>
  <p v-if="!events.length" class="py-5 text-sm text-muted-foreground">暂无使用记录</p>
</template>
