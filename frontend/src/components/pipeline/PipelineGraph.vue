<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { onKeyStroke, useResizeObserver } from "@vueuse/core";
import { VueFlow, Handle, Position, MarkerType } from "@vue-flow/core";
import { Background } from "@vue-flow/background";
import { graphlib, layout } from "@dagrejs/dagre";
import { GitBranch, Hammer, Package, UploadCloud, Webhook, Server, Layers, Workflow,
  Minus, Plus, Scan, Maximize2, Minimize2, ArrowUpRight } from "lucide-vue-next";
import "@vue-flow/core/dist/style.css";
import Button from "@/components/ui/button/Button.vue";
import { label, tone } from "@/utils/pipelineGraph";

const props = defineProps({ graph: { type: Object, required: true } });
const icons = { trigger: GitBranch, build: Hammer, artifact: Package, publish: UploadCloud,
  hook: Webhook, deploy: Layers, host: Server, downstream: Workflow };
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
const active = computed(() => props.graph.nodes.find(n => n.id === selected.value)?.data);
const hasPreview = computed(() => props.graph.edges.some(e => e.preview));
const drawing = computed(() => {
  const { nodes, edges } = props.graph;
  const compact = vertical.value;
  const size = {width: compact ? 208 : 196, height: compact ? 66 : 104};
  const g = new graphlib.Graph();
  g.setGraph({ rankdir: "LR", ranksep: 52, nodesep: 26 });
  for (const node of nodes) g.setNode(node.id, { ...size });
  for (const edge of [...edges].reverse()) g.setEdge(edge.source, edge.target, {});
  // On a narrow screen stack siblings along a shared branch instead of shrinking the text.
  const branch = id => compact && g.outEdges(id).length > 1;
  if (compact) {
    let row = 0, maxX = 0;
    function place(id, x) {
      const node = g.node(id);
      node.x = x + size.width / 2;
      node.y = row * (size.height + 24) + size.height / 2;
      maxX = Math.max(x, maxX);
      row++;
      for (const child of g.successors(id).reverse()) place(child, x + (branch(id) ? 20 : 0));
    }
    for (const root of g.sources()) place(root, 0);
    g.setGraph({width:maxX + size.width, height:row * (size.height + 24) - 24});
  } else {
    layout(g);
  }
  return {
    height: g.graph().height, width: g.graph().width,
    nodeStyle: { width: size.width + "px", height:size.height + "px" },
    nodes: nodes.map(({ id, data }) => {
      const { x, y } = g.node(id);
      const parent = g.predecessors(id)[0];
      const input = parent && (compact && !branch(parent) ? Position.Top : Position.Left);
      const output = g.outEdges(id).length && (compact ? branch(id) ? Position.Left : Position.Bottom : Position.Right);
      return { id, type: "stage", position: { x: x - size.width / 2, y: y - size.height / 2 },
        data: { ...data, input, output } };
    }),
    edges: edges.map(({id, source, target, preview}) => {
      const color = preview ? "#c6851e" : "#7094cb";
      return { id, source, target, type:branch(source) ? "smoothstep" : "default",
        style: { stroke:color, strokeWidth:2, strokeDasharray:preview ? "5 5" : undefined },
        markerEnd: { type:MarkerType.ArrowClosed, color, width:14, height:14 } };
    }),
  };
});
const viewport = computed(() => {
  const box = drawing.value;
  const scale = Math.max(0.08, Math.min(1.1, (width.value - (vertical.value ? 64 : 40)) / box.width,
    (height.value - 36) / box.height));
  return { x: (width.value - scale * box.width) / 2, y: (height.value - scale * box.height) / 2, zoom:scale };
});

watch(() => props.graph.nodes, nodes => {
  if (!nodes.some(n => n.id === selected.value)) {
    selected.value = (nodes.find(n => n.data.status === "failed") ||
      nodes.find(n => n.data.link && n.id !== "build") || nodes.at(-1))?.id;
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
watch(viewport, fit, { flush:"post" });
</script>

<template>
  <Teleport to="body" :disabled="!isFullscreen">
  <div class="pipeline-graph overflow-hidden rounded-xl border bg-card text-sm" :class="{expanded:isFullscreen}">
    <div class="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2">
      <div class="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <span>{{ graph.nodes.length }} 个节点</span>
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
    <div ref="canvas" class="graph-canvas bg-muted/35" :style="{height:Math.max(260, Math.min(560, drawing.height + 76)) + 'px'}">
      <VueFlow v-if="width && height" :default-viewport="viewport" :key="vertical ? 'vertical' : 'horizontal'"
        :nodes="drawing.nodes" :edges="drawing.edges" :nodes-draggable="false" :nodes-connectable="false"
        :elements-selectable="false" :edges-updatable="false" :nodes-focusable="false" :edges-focusable="false"
        :delete-key-code="null" :selection-key-code="null" :zoom-on-scroll="false" :prevent-scrolling="false"
        :zoom-on-double-click="false" :min-zoom="0.08" :max-zoom="2"
        @init="initialize" @nodes-initialized="fit" @viewport-change="zoom = $event.zoom">
        <Background :gap="18" :size="1.2" color="#9aacc25e"/>
        <template #node-stage="{ id, data }">
          <Handle v-if="data.input" type="target" :position="data.input" />
          <Button variant="ghost" size="compact" class="flow-step nodrag nopan" :class="{compact:vertical}" :data-kind="data.kind"
            :style="drawing.nodeStyle" :aria-pressed="selected === id" @click="selected = id">
            <span class="flex w-full items-center gap-2">
              <span class="node-icon"><component :is="icons[data.kind]"/></span>
              <span class="min-w-0 truncate text-xs text-muted-foreground">{{ data.section }}</span>
              <span v-if="data.status" class="ml-auto text-xs" :class="tone(data.status)">{{ label(data.status) }}</span>
            </span>
            <strong class="block w-full truncate font-semibold">{{ data.title }}</strong>
            <span v-if="!vertical" class="block w-full truncate text-xs text-muted-foreground">{{ data.summary }}</span>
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
        <span v-if="active.status" :class="tone(active.status)">{{ label(active.status) }}</span>
        <Button v-if="active.link" as="RouterLink" :to="active.link" class="ml-auto" variant="link" size="compact">
          {{ active.action || "查看配置" }}<ArrowUpRight/>
        </Button>
      </div>
      <p v-if="active.summary" class="text-muted-foreground">{{ active.summary }}</p>
      <dl v-if="active.fields.length" class="grid grid-cols-[minmax(4rem,auto)_1fr] gap-x-4 gap-y-1.5 text-xs leading-5">
        <template v-for="([name,value],index) in active.fields" :key="index">
          <dt class="max-w-44 text-muted-foreground">{{ name }}</dt><dd class="min-w-0">{{ value }}</dd>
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
  border-radius:12px; box-shadow:0 2px 5px #1725540a; padding:12px 14px;
}
.flow-step.compact { padding-block:6px; gap:2px; }
.flow-step:hover, .flow-step[aria-pressed=true] { background:hsl(var(--card)); border-color:#548bf6; box-shadow:0 0 0 3px #2563eb1c; }
.node-icon { display:grid; place-items:center; width:26px; height:26px; border-radius:7px; color:#2563eb; background:#dbeafe; }
[data-kind=trigger] .node-icon,[data-kind=hook] .node-icon { color:#7c3aed; background:#ede9fe; }
[data-kind=artifact] .node-icon { color:#b45309; background:#fef3c7; }
[data-kind=publish] .node-icon,[data-kind=deploy] .node-icon,[data-kind=host] .node-icon { color:#047857; background:#d1fae5; }
.graph-canvas :deep(.vue-flow__handle) { pointer-events:none; width:7px; height:7px; border-radius:50%; background:#7094cb; }
</style>
