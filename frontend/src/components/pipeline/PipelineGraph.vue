<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { onKeyStroke, useResizeObserver } from "@vueuse/core";
import { VueFlow, Handle, MarkerType } from "@vue-flow/core";
import { Background } from "@vue-flow/background";
import { expandOutputs, fileSize } from "@/utils/pipelineArtifacts";
import { pipelineLayout } from "@/utils/pipelineLayout";
import { GitBranch, Hammer, Package, UploadCloud, Webhook, Server, Layers, Workflow,
  Timer, Mail, ShieldCheck, Minus, Plus, Scan, Maximize2, Minimize2, ArrowUpRight } from "lucide-vue-next";
import "@vue-flow/core/dist/style.css";
import Button from "@/components/ui/button/Button.vue";
import { elapsed, label, tone } from "@/utils/pipelineGraph";

const emit = defineEmits(["download"]);
const props = defineProps({ downloading:Boolean, graph: { type: Object, required: true } });
const icons = { trigger: GitBranch, build: Hammer, artifact: Package, publish: UploadCloud,
  platform: Package, entry: Package, sign: ShieldCheck, notify: Mail, hook: Webhook, deploy: Layers, host: Server, downstream: Workflow };
const canvas = ref(null), api = shallowRef(null);
const width = ref(0), height = ref(0);
// The layout also controls canvas height. Never resize inside an observer delivery.
let measureFrame;
useResizeObserver(canvas, ([entry]) => {
  cancelAnimationFrame(measureFrame);
  measureFrame = requestAnimationFrame(() => {
    width.value = entry.contentRect.width;
    height.value = entry.contentRect.height;
  });
});
onBeforeUnmount(() => cancelAnimationFrame(measureFrame));
const isFullscreen = ref(false);
onKeyStroke("Escape", () => { isFullscreen.value = false; });
const selected = ref("");
const zoom = ref(null);
const vertical = computed(() => width.value < 710);
const showOutputs = ref(null);
const canExpand = computed(() => props.graph.outputs?.length > 1);
const expanded = computed(() => canExpand.value && (showOutputs.value ??
  (props.graph.nodes.length === 3 && props.graph.outputs.length <= 10)));
const visibleGraph = computed(() => expanded.value ? expandOutputs(props.graph) : props.graph);
const active = computed(() => visibleGraph.value.nodes.find(n => n.id === selected.value)?.data);
const hasPreview = computed(() => props.graph.edges.some(e => e.preview));
// Dagre depends on topology and dimensions, not log messages or statuses.
const shape = computed(() => JSON.stringify([
  vertical.value, visibleGraph.value.imported,
  visibleGraph.value.nodes.map(({id,data}) => [id, data.kind, data.section, data.parallel, data.compact]),
  visibleGraph.value.edges.map(e => e.id),
]));
const layout = computed(previous => {
  if (previous?.key === shape.value) return previous;
  return { key:shape.value, ...pipelineLayout(visibleGraph.value, vertical.value) };
});
const drawing = computed(() => {
  const box = layout.value;
  const content = new Map(visibleGraph.value.nodes.map(n => [n.id, n.data]));
  const nodes = box.nodes.map(node => node.type === "lane" ? node :
    {...node, data:{...node.data, ...content.get(node.id)}});
  const edges = visibleGraph.value.edges.map(({id, source, target, preview}) => {
    const status = content.get(target)?.status;
    const color = preview ? "#c6851e" : ["failed", "failure"].includes(status) ? "#e05454"
      : ["completed", "success", "archived"].includes(status) ? "#19a57c" : "#7393c2";
    return { id, source, target, type:vertical.value ? "smoothstep" : "default",
      style: { stroke:color, strokeWidth:2, strokeDasharray:preview ? "5 5" : undefined },
      markerEnd: { type:MarkerType.ArrowClosed, color, width:14, height:14 } };
  });
  return {...box, nodes, edges};
});
const canvasHeight = computed(() => Math.max(238, Math.min(vertical.value ? 1450 : 742, drawing.value.height + 56)));
const viewport = computed(() => {
  const box = drawing.value;
  const scale = Math.max(0.08, Math.min(1.1, (width.value - (vertical.value ? 64 : 40)) / box.width,
    (height.value - 36) / box.height));
  return { x: (width.value - scale * box.width) / 2, y: (height.value - scale * box.height) / 2, zoom:scale };
});

watch(() => visibleGraph.value.nodes, nodes => {
  if (!nodes.some(n => n.id === selected.value)) {
    selected.value = (nodes.find(n => ["failed","failure"].includes(n.data.status)) ||
      nodes.find(n => n.data.parallel || n.data.kind === "platform") ||
      nodes.find(n => n.data.kind === "deploy" && n.data.link) || nodes.at(-1))?.id;
  }
}, { immediate: true });

function initialize(instance) {
  api.value = instance;
  requestAnimationFrame(fit);
}
function fit() {
  api.value?.setViewport(viewport.value);
  zoom.value = viewport.value.zoom;
}
// A status change must not reset the pan or zoom chosen by the viewer.
watch([() => viewport.value.x, () => viewport.value.y, () => viewport.value.zoom], fit, { flush:"post" });
</script>

<template>
  <Teleport to="body" :disabled="!isFullscreen">
  <div class="pipeline-graph overflow-hidden rounded-xl border bg-card text-sm" :class="{expanded:isFullscreen}">
    <div class="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2">
      <div class="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <span class="font-semibold text-foreground">{{ visibleGraph.nodes.length }} 个节点</span>
        <span v-if="graph.imported">导入预览<span v-if="graph.nodes.some(n=>n.data.parallel)"> · 同阶段作业并列展示</span></span>
        <span v-if="elapsed(graph.duration)" class="inline-flex items-center gap-1"><Timer class="size-3.5"/>{{ graph.durationLabel }} {{ elapsed(graph.duration) }}</span>
        <Button v-if="canExpand" size="compact" variant="link" class="text-xs" :aria-expanded="expanded"
          @click="showOutputs = !expanded"><Package/>{{ expanded ? '收起产物' : '展开产物' }}</Button>
        <span v-if="hasPreview" class="inline-flex items-center gap-1.5"><i class="w-6 border-t-2 border-dashed border-amber-500"/>仅预演</span>
      </div>
      <div class="flex items-center gap-1" role="group" aria-label="画布工具">
        <Button variant="ghost" size="icon" title="缩小" aria-label="缩小" @click="api?.zoomOut()"><Minus/></Button>
        <span class="w-11 text-center text-xs tabular-nums">{{ Math.round((zoom || viewport.zoom) * 100) }}%</span>
        <Button variant="ghost" size="icon" title="放大" aria-label="放大" @click="api?.zoomIn()"><Plus/></Button>
        <Button variant="ghost" size="icon" title="适应画布" aria-label="适应画布" @click="fit"><Scan/></Button>
        <Button variant="ghost" size="icon" :title="isFullscreen?'退出全屏':'全屏'"
          :aria-label="isFullscreen?'退出全屏':'全屏'" @click="isFullscreen = !isFullscreen">
          <Minimize2 v-if="isFullscreen"/><Maximize2 v-else/>
        </Button>
      </div>
    </div>
    <div ref="canvas" class="graph-canvas bg-muted/35" :style="{height:canvasHeight + 'px'}">
      <VueFlow v-if="width && height" :default-viewport="viewport" :key="vertical ? 'vertical' : 'horizontal'"
        :nodes="drawing.nodes" :edges="drawing.edges" :pan-on-drag="!vertical || isFullscreen || zoom > viewport.zoom + 0.01" :nodes-draggable="false" :nodes-connectable="false"
        :elements-selectable="false" :edges-updatable="false" :nodes-focusable="false" :edges-focusable="false"
        :delete-key-code="null" :selection-key-code="null" :zoom-on-scroll="false" :prevent-scrolling="false"
        :zoom-on-double-click="false" :min-zoom="0.08" :max-zoom="2"
        @init="initialize" @nodes-initialized="fit" @viewport-change="zoom = $event.zoom">
        <Background :gap="18" :size="1.2" color="#9aacc25e"/>
        <template #node-lane="{ data }">
          <div class="flow-lane" :style="{width:data.width+'px',height:data.height+'px'}">
            <div class="flex items-center gap-2 px-2 py-1.5 text-xs font-semibold">
              <span class="font-mono text-primary">{{ String(data.index).padStart(2,'0') }}</span>
              <span class="truncate" :title="data.title">{{ data.title }}</span>
              <span v-if="data.count>1" class="ml-auto rounded bg-primary/10 px-1.5 text-primary">{{ data.count }}</span>
            </div>
          </div>
        </template>
        <template #node-stage="{ id, data }">
          <Handle v-if="data.input" type="target" :position="data.input" />
          <Button variant="ghost" size="compact" class="flow-step nodrag nopan" :class="{compact:vertical || data.compact,parallel:data.parallel}"
            :data-kind="data.kind" :data-status="data.status" :title="data.title"
            :style="{width:data.width+'px',height:data.height+'px'}" :aria-pressed="selected === id" @click="selected = id">
            <span class="flex w-full items-center gap-2">
              <span class="node-icon shrink-0"><component :is="icons[data.kind]"/></span>
              <span v-if="data.parallel" class="min-w-0 flex-1">
                <strong class="block truncate text-sm font-semibold [direction:rtl]"><bdi>{{ data.shortTitle }}</bdi></strong>
                <span class="block truncate text-xs text-muted-foreground">{{ data.summary }}</span>
              </span>
              <template v-else>
                <span class="min-w-0 truncate text-xs text-muted-foreground">{{ data.section }}</span>
                <span v-if="data.status" class="ml-auto shrink-0 text-xs font-semibold" :class="tone(data.status)">{{ label(data.status) }}</span>
              </template>
            </span>
            <template v-if="!data.parallel">
              <strong class="w-full shrink-0 font-semibold" :class="vertical ? 'truncate' : 'line-clamp-2 whitespace-normal leading-tight'">{{ data.title }}</strong>
              <span class="flex w-full items-center gap-1 text-xs text-muted-foreground">
                <span class="min-w-0 truncate">{{ data.caption || data.summary }}</span>
                <span v-if="elapsed(data.duration)" class="ml-auto shrink-0 font-medium tabular-nums text-foreground">{{ elapsed(data.duration) }}</span>
              </span>
            </template>
          </Button>
          <Handle v-if="data.output" type="source" :position="data.output" />
        </template>
      </VueFlow>
    </div>
    <section v-if="active" class="node-detail space-y-2 border-t p-4" aria-live="polite">
      <div class="flex flex-wrap items-center gap-2">
        <component :is="icons[active.kind]" class="size-4 text-primary"/>
        <span class="text-muted-foreground">{{ active.section }}</span>
        <strong>{{ active.title }}</strong>
        <span v-if="elapsed(active.duration)" class="text-xs tabular-nums">{{ elapsed(active.duration) }}</span>
        <span v-if="active.status" :class="tone(active.status)">{{ label(active.status) }}</span>
        <Button v-if="active.archive" size="sm" variant="outline" :disabled="downloading"
          @click="emit('download',active.archive)">下载平台包</Button>
        <Button v-if="active.link" as="RouterLink" :to="active.link" @click="isFullscreen = false" class="ml-auto" variant="link" size="compact">
          {{ active.action || "查看配置" }}<ArrowUpRight/>
        </Button>
      </div>
      <p v-if="active.summary" class="text-muted-foreground">{{ active.summary }}</p>
      <div v-for="(job,i) in active.jobs" :key="i" class="rounded-lg border px-3 text-xs">
        <div v-if="active.jobs.length > 1" class="flex gap-2 py-2 font-semibold">
          {{ job.name }}<span :class="tone(job.status)">{{ label(job.status) }}</span>{{ elapsed(job.duration_ms) }}
        </div>
        <div v-for="(step,j) in job.steps" :key="j" class="flex items-center gap-2 border-b py-2 last:border-0">
          <span class="font-mono text-muted-foreground">{{ String(j+1).padStart(2,'0') }}</span>
          <span class="flex-1">{{ step.name }}<template v-if="step.artifact && step.name === step.uses"> · {{ step.artifact }}</template>
            <code v-if="step.uses && step.name !== step.uses" class="ml-2 text-muted-foreground">{{ step.uses }}</code></span>
          <span class="tabular-nums text-muted-foreground">{{ elapsed(step.duration_ms) }}</span>
          <span :class="tone(step.status)">{{ label(step.status) }}</span>
        </div>
      </div>
      <details v-if="active.companions?.length" class="rounded-lg border px-3 py-2 text-xs">
        <summary class="cursor-pointer font-medium">配套文件 · {{ active.companions.length }}</summary>
        <div v-for="item in active.companions" :key="item.name" class="mt-2 space-y-1">
          <p>{{ item.name }} {{ fileSize(item.size) }}</p>
          <p class="font-mono text-muted-foreground">{{ item.sha256 }}</p>
        </div>
      </details>
      <dl v-if="active.fields.length" class="grid grid-cols-[minmax(4rem,auto)_1fr] gap-x-4 gap-y-1.5 text-xs leading-5">
        <template v-for="([name,value],index) in active.fields" :key="index">
          <dt class="max-w-28 sm:max-w-44 text-muted-foreground">{{ name }}</dt><dd class="min-w-0">{{ value }}</dd>
        </template>
      </dl>
    </section>
  </div>
  </Teleport>
</template>

<style scoped>
.pipeline-graph { overflow-wrap:anywhere; }
.pipeline-graph.expanded { position:fixed; z-index:100; inset:0; border-radius:0; display:flex; flex-direction:column; overscroll-behavior:contain; }
:global(body:has(.pipeline-graph.expanded)) { overflow:hidden; }
.pipeline-graph.expanded .graph-canvas { flex:1; min-height:0; }
.pipeline-graph.expanded .node-detail { max-height:30vh; overflow:auto; }
.flow-step {
  pointer-events:auto; cursor:pointer; display:flex; flex-direction:column; align-items:flex-start; justify-content:center; gap:5px;
  text-align:left; border:1px solid hsl(var(--border)); background:hsl(var(--card));
  border-radius:12px; box-shadow:0 2px 5px #1725540a; padding:8px 14px;
}
.flow-lane { pointer-events:none; border-top:2px solid hsl(var(--primary) / .45); border-radius:6px;
  background:linear-gradient(hsl(var(--primary) / .07), hsl(var(--primary) / .025)); }
.flow-step.parallel { padding:5px 12px; }
.flow-step.compact { padding-block:6px; gap:2px; }
.flow-step:hover, .flow-step[aria-pressed=true] { background:hsl(var(--card)); border-color:#548bf6; box-shadow:0 0 0 3px #2563eb1c; }
.node-icon { display:grid; place-items:center; width:26px; height:26px; border-radius:7px; color:#2563eb; background:#dbeafe; }
[data-kind=notify] .node-icon,[data-kind=trigger] .node-icon,[data-kind=hook] .node-icon { color:#7c3aed; background:#ede9fe; }
[data-kind=platform] .node-icon,[data-kind=entry] .node-icon,[data-kind=sign] .node-icon,[data-kind=artifact] .node-icon { color:#b45309; background:#fef3c7; }
[data-kind=publish] .node-icon,[data-kind=deploy] .node-icon,[data-kind=host] .node-icon { color:#047857; background:#d1fae5; }
.flow-step:is([data-status=failed],[data-status=failure]) { border-color:#e05454; }
.graph-canvas :deep(.vue-flow__node-lane) { z-index:-1 !important; pointer-events:none !important; }
.graph-canvas :deep(.vue-flow__handle) { pointer-events:none; width:7px; height:7px; border-radius:50%; background:#7094cb; }
</style>
