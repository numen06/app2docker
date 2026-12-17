<script setup>
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute } from "vue-router";
import axios from "axios";
import { formatDateTime } from "@/utils/pipelineDisplay";
import { getProjectTypeLabel } from "@/utils/projectTypes";
import { Codemirror } from "vue-codemirror";
import { oneDark } from "@codemirror/theme-one-dark";
import { StreamLanguage } from "@codemirror/language";
import { shell } from "@codemirror/legacy-modes/mode/shell";
import Badge from "@/components/ui/badge/Badge.vue";
import Button from "@/components/ui/button/Button.vue";
import Table from "@/components/ui/table/Table.vue";
import TableHeader from "@/components/ui/table/TableHeader.vue";
import TableBody from "@/components/ui/table/TableBody.vue";
import TableRow from "@/components/ui/table/TableRow.vue";
import TableHead from "@/components/ui/table/TableHead.vue";
import TableCell from "@/components/ui/table/TableCell.vue";


const props = defineProps({detail: {type:Object,required:true}});
const route = useRoute();
const size = props.detail.size ?? new Blob([props.detail.content]).size;
const parsing = computed(() => route.query.tab === "parse");
const extensions = [oneDark, StreamLanguage.define(shell)];
const parseInfo = ref(null);
const error = ref("");
let controller;
async function parse() {
  controller = new AbortController();
  const { signal } = controller;
  error.value = "";
  try {
    const {data} = await axios.get("/api/template-params", {
      params: { template: props.detail.name, project_type: props.detail.project_type }, signal, timeout:30000,
    });
    parseInfo.value = data;
  } catch {
    if (!signal.aborted) error.value = "模板解析失败";
  }
}
watch(parsing, visible => {
  if (visible && !controller) parse();
}, { immediate: true });
onBeforeUnmount(() => controller?.abort());
function formatSize(bytes) {
  if (!bytes) return"-";
  if (bytes < 1024) return bytes +" B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) +" KB";
  return (bytes / (1024 * 1024)).toFixed(1) +" MB";
}

</script>
<template>
  <div class="space-y-4">
    <h2 class="text-lg font-semibold">{{ detail.name }}</h2>
    <div class="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
      <Badge v-if="detail.type === 'builtin'">内置模板</Badge>
      <span>{{ getProjectTypeLabel(detail.project_type) }}</span>
      <span>{{ formatSize(size) }}</span>
      <span v-if="detail.updated_at">更新于 {{ formatDateTime(detail.updated_at) }}</span>
    </div>
    <nav class="flex flex-wrap gap-2 border-b pb-2" aria-label="模板详情">
      <Button as="RouterLink" replace :to="{query:{...route.query, tab:undefined}}" :variant="parsing ? 'ghost' : 'secondary'" size="sm">模板预览</Button>
      <Button as="RouterLink" replace :to="{query:{...route.query, tab:'parse'}}" :variant="parsing ? 'secondary' : 'ghost'" size="sm">解析信息</Button>
    </nav>
    <Codemirror v-if="!parsing" :model-value="detail.content" :style="{ height: '60dvh', fontSize: '13px' }"
      :disabled="true" :extensions="extensions" />
    <div v-else-if="error" role="alert">{{ error }} <Button size="sm" variant="outline" @click="parse">重试</Button></div>
    <p v-else-if="!parseInfo" role="status">正在解析模板…</p>
    <div v-else class="space-y-6">
        <section>
          <h4 class="mb-3 flex items-center gap-2 text-sm font-semibold text-foreground">
            <AppIcon  name="sliders-h" class="text-primary" />
            模板参数
            <Badge variant="default">{{ parseInfo.params?.length || 0 }} 个</Badge>
          </h4>
          <Table v-if="parseInfo.params?.length" min-width-class="min-w-0">
            <TableHeader>
              <TableRow>
                <TableHead class="w-[28%]">参数名称</TableHead>
                <TableHead>描述</TableHead>
                <TableHead class="w-[18%]">默认值</TableHead>
                <TableHead class="w-[12%]">必填</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow v-for="param in parseInfo.params" :key="param.name">
                <TableCell><code class="text-xs text-primary">{{ param.name }}</code></TableCell>
                <TableCell class="text-muted-foreground">{{ param.description ||"—" }}</TableCell>
                <TableCell>
                  <Badge v-if="param.default" variant="default">{{ param.default }}</Badge>
                  <span v-else class="text-muted-foreground">—</span>
                </TableCell>
                <TableCell>
                  <Badge :variant="param.required ? 'danger' : 'success'">
                    {{ param.required ?"是" :"否" }}
                  </Badge>
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
          <p v-else class="rounded-md border border-border bg-muted/50 p-3 text-sm text-muted-foreground">
            该模板没有可配置参数
          </p>
        </section>
        <section>
          <h4 class="mb-3 flex items-center gap-2 text-sm font-semibold text-foreground">
            <AppIcon  name="server" class="text-primary" />
            服务阶段（多阶段构建）
            <Badge variant="info">{{ parseInfo.services?.length || 0 }} 个</Badge>
          </h4>
          <Table v-if="parseInfo.services?.length" min-width-class="min-w-0">
            <TableHeader>
              <TableRow>
                <TableHead class="w-[40%]">服务名称</TableHead>
                <TableHead class="w-[30%]">端口</TableHead>
                <TableHead class="w-[30%]">用户</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow v-for="service in parseInfo.services" :key="service.name">
                <TableCell><code class="text-xs text-primary">{{ service.name }}</code></TableCell>
                <TableCell>
                  <Badge v-if="service.port" variant="default">{{ service.port }}</Badge>
                  <span v-else class="text-muted-foreground">—</span>
                </TableCell>
                <TableCell>
                  <Badge v-if="service.user" variant="info">{{ service.user }}</Badge>
                  <span v-else class="text-muted-foreground">—</span>
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
          <p v-else class="rounded-md border border-border bg-muted/50 p-3 text-sm text-muted-foreground">
            该模板不是多阶段构建，或没有服务阶段
          </p>
        </section>
    </div>
  </div>
</template>
