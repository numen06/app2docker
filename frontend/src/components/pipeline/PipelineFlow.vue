<script setup>
import {computed, defineAsyncComponent, ref, shallowRef, watch} from "vue";
import axios from "axios";
import {downloadArchive} from "@/utils/downloadArchive";
import {toastError} from "@/utils/notify";
import {flowReader, isLiveFlow} from "@/utils/flowPolling";
import Button from "@/components/ui/button/Button.vue";
import Label from "@/components/ui/label/Label.vue";
import Input from "@/components/ui/input/Input.vue";
import Textarea from "@/components/ui/textarea/Textarea.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import {label, tone, outputsOf, pipelineGraph} from "@/utils/pipelineGraph";
import {applyPipelineYaml, pipelineYaml, stages, groups} from "@/utils/pipelineFlow";
import {taskLocation} from "@/composables/useTaskNavigation";

const PipelineGraph = defineAsyncComponent(() => import("./PipelineGraph.vue"));
const props = defineProps({form: Object, section: String, task: String});
const info = ref(null), failure = ref(""), draft = ref(""), yamlError = ref("");
const cacheLabels = {discarded:"构建失败，已停用该缓存", private:"凭证任务，已跳过", off:"已跳过", unavailable:"未使用", cold:"首次建立", reused:"复用目录", busy:"占用中，已跳过", legacy:"节点未升级", namespace:"已分配独立缓存", layers:"仅镜像层"};
const detail = computed(() => props.task ? info.value?.run : null);
const repo = computed(() => props.form.flow?.source === "repository");
const options = computed(() => info.value?.options || {});
const outputs = computed(() => outputsOf(props.form));
const graph = computed(() => pipelineGraph(props.form, info.value));
const endpoint = computed(() => "/api/pipelines/" + props.form.pipeline_id + "/flow");
const reader = shallowRef();
watch([endpoint, () => props.task], ([url, task], _, cleanup) => {
  info.value = null;
  failure.value = "";
  reader.value = flowReader({
    load: async signal => (await axios.get(url, {params:{task_id:task || undefined}, signal, timeout:15000})).data,
    update: data => { info.value = data; },
    error: err => { failure.value = err ? err.response?.data?.detail || "流程读取失败" : ""; },
  });
  cleanup(reader.value.stop);
  reader.value.refresh();
}, {immediate:true});
const rendered = computed(() => pipelineYaml(props.form, repo.value ? info.value?.repository?.flow || {} : props.form.flow));
watch([() => props.section, rendered], () => {
  if (props.section === "yaml" && !yamlError.value) draft.value = rendered.value;
}, {immediate:true});
function apply() {
  if (repo.value || props.section !== "yaml") return true;
  try {
    if (draft.value !== rendered.value) applyPipelineYaml(draft.value, props.form);
    yamlError.value = "";
    return true;
  } catch (err) {
    yamlError.value = err.message;
    return false;
  }
}
defineExpose({apply});
function add(group) {
  const list = props.form.flow[group] ||= [];
  list.push({ref:"", artifact:outputs.value[0] || "", mode:"manual"});
}
function moveMapping(row, key, name) {
  if (key === name || Object.hasOwn(row.artifacts,name)) return;
  row.artifacts = Object.fromEntries(Object.entries(row.artifacts).map(([k,v]) => [k===key?name:k,v]));
}
function toggle(row) {
  if (row.artifacts) {
    row.artifact = Object.values(row.artifacts)[0] || "";
    delete row.artifacts;
  } else {
    row.artifacts = { "":row.artifact };
    delete row.artifact;
  }
}
const downloading = ref(false);
async function download(item) {
  if (downloading.value) return;
  downloading.value = true;
  try {
    await downloadArchive(props.form.pipeline_id, {...item, project:detail.value.project});
  } catch {
    toastError("平台包下载失败，请检查权限和制品完整性");
  } finally {
    downloading.value = false;
  }
}
const short = value => value?.slice(0,12);
</script>

<template>
  <section class="flow space-y-4 text-sm">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="font-semibold">{{ task ? "本次流程 · " + short(task) : section === "flow" ? "流程预览" : section === "yaml" ? "流水线 YAML" : "构建后的关联" }}</h2>
      <Button v-if="task" size="sm" variant="outline" @click="reader.refresh()">刷新结果</Button>
      <NativeSelect v-if="section==='links'" class="w-auto" v-model="form.flow.source" aria-label="关联来源">
        <option value="platform">App2Docker 管理</option><option value="repository">仓库托管关联</option>
      </NativeSelect>
    </div>
    <p v-if="failure && !info" class="text-destructive">{{ failure }}</p>
    <p v-if="!info && !failure" class="text-muted-foreground">正在读取流程…</p>
    <p v-if="!task && repo" class="rounded-lg bg-muted p-3">从本次提交的 .app2docker.yaml 读取关联。{{ info?.repository ? "下方展示最近一次读取结果 · " + short(info.repository.task_id) : "尚未读取仓库关联。" }}</p>
    <template v-if="section==='yaml'">
      <p class="text-muted-foreground">与配置表单共用一次保存。build.ref 指向当前流水线，分支使用 Git 配置，trigger.push 与 Webhook 规则同步。凭证由目标管理。</p>
      <p v-if="form.flow?.build || form.project_type === 'matrix'" class="text-muted-foreground">一次构建生成多份产物时，用 build.outputs 声明文件，各平台独立归档。需要逐项执行时才用 strategy.matrix.include。<RouterLink class="text-primary" to="/support/pipeline">查看配置说明</RouterLink></p>
      <Textarea v-model="draft" :readonly="repo" spellcheck="false" class="min-h-96 font-mono text-sm" aria-label="流水线 YAML"/>
      <p v-if="yamlError" role="alert" class="text-destructive">{{ yamlError }}</p>
      <Button v-if="!repo" size="sm" variant="outline" @click="apply">校验并同步到表单</Button>
    </template>
    <template v-else-if="section==='links' && !repo">
      <p class="text-muted-foreground">选择本次构建的产物和去向。新增规则仅预演，保存不会触发发布或部署。已有构建后回调继续按原设置执行。</p>
      <datalist id="pipeline-outputs"><option v-for="output in outputs" :key="output" :value="output"/></datalist>
      <div v-for="group in groups" :key="group" class="space-y-3 rounded-lg border p-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="font-medium">{{ stages[group] }} · {{ form.flow[group]?.length || 0 }}</h3>
          <Button size="sm" variant="outline" :disabled="!Object.keys(options[group] || {}).length" @click="add(group)">＋ 添加{{ stages[group] }}</Button>
        </div>
        <p v-if="!Object.keys(options[group] || {}).length" class="text-xs text-muted-foreground">暂无可用{{ stages[group] }}</p>
        <div v-for="(row,i) in form.flow[group]" :key="i" class="space-y-3 border-t pt-3">
          <div class="grid items-end gap-2 sm:grid-cols-2 lg:grid-cols-[1fr_1.5fr_1fr_auto]">
            <Label v-if="!row.artifacts">来源产物<Input v-model="row.artifact" list="pipeline-outputs" placeholder="产物名称"/></Label>
            <span v-else>按服务映射</span>
            <Label>目标<NativeSelect v-model="row.ref"><option value="" disabled>选择{{ stages[group] }}</option>
              <option v-for="(item,id) in options[group]" :key="id" :value="id">{{ item.name }}{{ item.targets ? ' · '+item.targets.length+' 个目标' : '' }}</option>
            </NativeSelect></Label>
            <Label>执行方式<NativeSelect v-model="row.mode"><option value="manual">手动确认</option><option value="auto">构建成功后自动</option></NativeSelect></Label>
            <Button variant="outline" @click="form.flow[group].splice(i,1)">移除</Button>
          </div>
          <div v-if="group==='deploy'" class="space-y-2">
            <Button variant="link" size="sm" @click="toggle(row)">{{ row.artifacts ? "改用单个产物" : "按 Compose 服务映射" }}</Button>
            <div v-for="(value,key) in row.artifacts" :key="key" class="flex gap-2">
              <Input :model-value="key" placeholder="服务名称" @change="moveMapping(row,key,$event.target.value.trim())"/>
              <Input v-model="row.artifacts[key]" list="pipeline-outputs" placeholder="镜像产物"/>
              <Button variant="outline" :disabled="Object.keys(row.artifacts).length===1" @click="delete row.artifacts[key]">移除</Button>
            </div>
            <Button v-if="row.artifacts" variant="outline" size="sm" @click="row.artifacts[''] ??= ''">＋ 服务</Button>
          </div>
        </div>
      </div>
    </template>
    <template v-else-if="info">
      <div v-if="task" class="flex flex-wrap items-center gap-3">
        <b :class="tone(detail.status)">{{ label(detail.status) }}</b>
        <span v-if="failure" class="text-destructive" :title="failure">刷新失败，保留上次结果</span>
        <span v-else-if="isLiveFlow(info)" class="text-muted-foreground">自动刷新中</span>
        <RouterLink class="text-primary" :to="{name:'pipeline-detail', params:{pipelineId:form.pipeline_id}, query:{tab:'flow'}}">查看当前配置</RouterLink>
        <RouterLink class="text-primary" :to="taskLocation(task)">构建详情</RouterLink>
      </div>
      <PipelineGraph :key="task || form.pipeline_id" :graph="graph" :downloading="downloading" @download="download"/>
      <div v-if="detail?.caches?.length" class="space-y-2 rounded-lg border p-3">
        <h4 class="font-medium">构建缓存</h4>
        <div v-for="c in detail.caches" :key="c.job" class="flex flex-wrap gap-x-3 gap-y-1 text-sm">
          <span>{{ c.job }} · {{ c.node === "local" ? "本机" : c.node }}</span>
          <span>{{ cacheLabels[c.status] || c.status }}</span>
          <span>{{ [...c.tools,...(c.paths || [])].join(" · ") }}</span>
          <span v-if="c.engine === 'buildkit'">镜像层命中 {{ c.layers }} 次</span>
          <span v-if="c.size != null">{{ (c.size/1048576).toFixed(1) }} MiB</span>
        </div>
      </div>
      <p v-if="!graph.nodes.some(n => ['deploy','downstream','publish','hook'].includes(n.data.kind))" class="text-muted-foreground">{{ task ? "无已关联的下游记录" : "尚未关联发布、部署或下游流水线" }}</p>
    </template>
  </section>
</template>
<style scoped>
.flow { overflow-wrap:anywhere; }
.flow label { display:grid; gap:.375rem; min-width:0; }
</style>
