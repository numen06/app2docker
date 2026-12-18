<script setup>
import {computed, ref, watch} from "vue";
import axios from "axios";
import Button from "@/components/ui/button/Button.vue";
import Label from "@/components/ui/label/Label.vue";
import Input from "@/components/ui/input/Input.vue";
import Textarea from "@/components/ui/textarea/Textarea.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import {fileModes, isFileCI} from "@/utils/fileCI";
import {applyPipelineYaml, pipelineYaml, stages, groups} from "@/utils/pipelineFlow";
import {taskLocation} from "@/composables/useTaskNavigation";

const props = defineProps({form: Object, section: String, task: String});
const info = ref(null), failure = ref(""), draft = ref(""), yamlError = ref("");
const detail = computed(() => props.task ? info.value?.run : null);
const repo = computed(() => props.form.flow?.source === "repository");
const options = computed(() => info.value?.options || {});
const plan = computed(() => detail.value?.plan || {});
const connections = computed(() => {
  if (detail.value) return detail.value.repository || plan.value.flow || {};
  return repo.value ? info.value?.repository?.flow || {} : props.form.flow;
});
const nodes = computed(() => groups.flatMap(kind => (connections.value?.[kind] || [])
  .map(row => ({...row, kind, target: options.value[kind]?.[row.ref]}))));
const kind = computed(() => detail.value ? plan.value.project || detail.value.project : props.form.project_type);
const files = computed(() => isFileCI({project_type:kind.value}));
const outputs = computed(() => {
  if (kind.value === "feige-android") return ["apk", "symbols"];
  if (kind.value === "feige-gateway") return ["linux-arm"];
  if (kind.value === "github_actions") return [];
  const names = detail.value ? plan.value.services : props.form.selected_services;
  return names?.length ? names : ["image"];
});
const labels = {unverified:"未确认",manual:"手动",cli:"CLI",webhook:"Webhook",cron:"定时",scheduled:"定时",unknown:"未记录",
  completed:"成功",success:"成功",running:"运行中",pending:"等待中",failed:"失败",skipped:"跳过",stopped:"已停止",
  notified:"回调已接受",ignored:"条件未命中",restricted:"无权查看",started:"已创建任务",disabled:"已禁用",healthy:"健康"};
const strategy = {select_branches:"分支白名单", filter_match:"匹配配置分支", use_push:"推送分支", use_configured:"配置分支",all:"全部分支"};
const label = key => labels[key] || key || "未记录";
const tone = status => (["success","completed","healthy"].includes(status) ? "text-emerald-700" :
  status==="failed" ? "text-destructive" : ["pending","running","started"].includes(status) ? "text-blue-600" : "text-muted-foreground");
const endpoint = computed(() => "/api/pipelines/" + props.form.pipeline_id + "/flow");
let serial = 0;
async function refresh() {
  const n = ++serial;
  failure.value = "";
  try {
    const {data} = await axios.get(endpoint.value, {params: {task_id: props.task || undefined}});
    if (n === serial) info.value = data;
  } catch (err) {
    if (n === serial) failure.value = err.response?.data?.detail || "流程读取失败";
  }
}
watch([endpoint, () => props.task], () => {info.value = null; refresh()}, {immediate:true});
const rendered = computed(() => pipelineYaml(props.form, repo.value ? connections.value : props.form.flow));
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
const branch = computed(() => detail.value ? detail.value.branch : props.form.branch);
const short = value => value?.slice(0,12);
</script>

<template>
  <section class="flow space-y-4 text-sm">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="font-semibold">{{ task ? "本次流程 · " + short(task) : section === "flow" ? "流程预览" : section === "yaml" ? "流水线 YAML" : "构建后的关联" }}</h2>
      <Button v-if="task" size="sm" variant="outline" @click="refresh">刷新结果</Button>
      <NativeSelect v-if="section==='links'" class="w-auto" v-model="form.flow.source" aria-label="关联来源">
        <option value="platform">App2Docker 管理</option><option value="repository">仓库托管关联</option>
      </NativeSelect>
    </div>
    <p v-if="failure" class="text-destructive">{{ failure }}</p>
    <p v-if="!info && !failure" class="text-muted-foreground">正在读取流程…</p>
    <p v-if="!task && repo" class="rounded-lg bg-muted p-3">从本次提交的 .app2docker.yaml 读取关联。{{ info?.repository ? "下方展示最近一次读取结果 · " + short(info.repository.task_id) : "尚未读取仓库关联。" }}</p>
    <template v-if="section==='yaml'">
      <p class="text-muted-foreground">与配置表单共用一次保存。build.ref 指向当前流水线，分支使用 Git 配置，trigger.push 与 Webhook 规则同步。凭证由目标管理。</p>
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
        <RouterLink class="text-primary" :to="{name:'pipeline-detail', params:{pipelineId:form.pipeline_id}, query:{tab:'flow'}}">查看当前配置</RouterLink>
        <RouterLink class="text-primary" :to="taskLocation(task)">构建详情</RouterLink>
      </div>
      <div class="path">
        <article>
          <small>01　触发</small>
          <strong>{{ detail ? label(detail.trigger) : form.enabled ? "已启用" : "已禁用" }}</strong>
          <p>{{ branch || "未固定分支" }}</p>
          <p v-if="detail?.commit">提交 {{ short(detail.commit) }}</p>
          <template v-if="!task">
            <p v-if="form.webhook_token">{{ strategy[form.webhook_branch_strategy] || 'Webhook' }}</p>
            <p v-if="form.trigger_schedule">{{ form.cron_expression }}</p>
            <p v-if="form.webhook_branch_strategy==='select_branches'">{{ form.branch_tag_mapping?.map(r=>[r.branch,r.tag].filter(Boolean).join(" → ")).filter(Boolean).join("、") || form.webhook_allowed_branches?.join("、") }}</p>
          </template>
        </article>
        <article>
          <small>02　编译</small>
          <strong>{{ fileModes[kind] || kind || '历史配置未记录' }}</strong>
          <p v-if="detail?.builder">{{ detail.builder }}</p>
          <p>{{ task ? plan.workflow || plan.dockerfile : form.workflow_path || (!files ? form.dockerfile_name : "") }}</p>
          <p v-if="(task ? plan.profile : form.profile)">Profile · {{ task ? plan.profile : form.profile }}</p>
        </article>
        <article>
          <small>03　产物</small>
          <strong>{{ files ? "文件归档" : kind ? "镜像" : "构建输出" }}</strong>
          <p v-if="!task">{{ outputs.join(" · ") || "由工作流声明" }}</p>
          <p v-if="!task && !files">{{ form.image_name }}{{ form.tag ? ':' + form.tag : '' }} · {{ form.push ? "推送仓库" : "仅构建" }}</p>
          <p v-if="task && !files && detail.image">{{ detail.image }}:{{ detail.tag }}</p>
          <p v-for="image in detail?.images" :key="image.name">{{ image.repository }}@{{ image.digest }}</p>
          <p v-for="item in detail?.artifacts" :key="item.id">{{ Object.keys(item.files).join(' · ') }} · {{ short(item.id) }}</p>
          <p v-for="item in detail?.received" :key="item.sha256">已接收 {{ item.name }} · {{ short(item.sha256) }}</p>
          <p v-if="detail?.artifacts_unavailable">归档索引不可用</p>
        </article>
      </div>
      <details v-for="job in detail?.jobs" :key="job.name" class="rounded-lg border p-3">
        <summary class="cursor-pointer font-medium">{{ job.name }} · <span :class="tone(job.status)">{{ label(job.status) }}</span></summary>
        <p v-for="(step,i) in job.steps" :key="i" class="mt-2" :class="tone(step.status)">{{ step.name }} · {{ label(step.status) }} {{ step.duration_ms != null ? step.duration_ms+' ms' : '' }}</p>
      </details>
      <h3 class="font-semibold">04　发布与部署</h3>
      <p v-if="!nodes.length && !info.hooks.length && !detail?.publications?.length && !info.channel" class="text-muted-foreground">{{ task ? "无已关联的下游记录" : "尚未关联发布、部署或下游流水线" }}</p>
      <div class="branches">
        <article v-if="info.channel">
          <small>已有发布规则 · {{ info.channel.condition }}</small>
          <strong>{{ options.publish?.[info.channel.ref]?.name }}</strong>
          <p>{{ info.channel.configured ? "已配置签名执行器，按原策略校验" : "签名执行器未启用，仅归档" }}</p>
        </article>
        <article v-for="pub in detail?.publications" :key="pub.name">
          <small>签名发布 · 本次执行</small>
          <strong>{{ pub.name }}</strong>
          <p :class="tone(pub.status)">{{ pub.status === 'success' ? '发布成功，清单回读一致' : '发布与回读 · '+label(pub.status) }}</p>
        </article>
        <article v-for="(node,idx) in nodes" :key="node.kind+idx" class="border-dashed">
          <small>{{ stages[node.kind] }} · {{ node.mode==='auto' ? "自动" : "手动" }} · 仅预演</small>
          <strong>{{ node.target?.name || "目标不可用" }}</strong>
          <p v-if="!task && node.kind==='deploy' && info.hooks.some(h=>h.ref===node.ref)" class="text-amber-700">已存在同目标回调，请避免重复触发</p>
          <p v-if="node.artifact">来源 · {{ node.artifact }}</p>
          <p v-for="(output,service) in node.artifacts" :key="service">{{ output }} → {{ service }}</p>
          <template v-if="task">
            <p v-for="alias in node.artifacts ? Object.values(node.artifacts) : [node.artifact]" :key="alias"
              class="font-mono text-xs text-muted-foreground">{{ detail.bindings?.[alias] || "本次没有唯一可核验的产物" }}</p>
          </template>
          <p v-for="(target,i) in task ? plan.targets?.[node.ref] : node.target?.targets" :key="i">↳ {{ target.name }} · {{ target.type }}</p>
          <RouterLink v-if="node.target && node.kind!=='publish'" class="text-primary" :to="node.kind==='deploy'?'/app/deploy/'+node.ref:'/app/pipeline/'+node.ref+'?tab=flow'">查看配置 →</RouterLink>
        </article>
        <article v-for="(hook,i) in info.hooks" :key="i">
          <small>构建后回调 · {{ strategy[hook.strategy] || "Webhook" }} {{ hook.branches?.join("、") }}</small>
          <strong>{{ options.deploy?.[hook.ref]?.name || (hook.status==="restricted" ? "受限目标" : "外部 Webhook") }}</strong>
          <p :class="tone(hook.status)">{{ task ? label(hook.status) : hook.enabled ? "已配置" : "已禁用" }}</p>
          <p v-if="!task" v-for="(target,j) in options.deploy?.[hook.ref]?.targets" :key="j">↳ {{ target.name }} · {{ target.type }}</p>
          <RouterLink v-if="hook.deploy_task_id" class="text-primary" :to="'/app/tasks/deploy/'+hook.deploy_task_id">部署 {{ short(hook.deploy_task_id) }} · {{ label(hook.deployment_status) }} →</RouterLink>
          <RouterLink v-if="!task && hook.ref" class="text-primary" :to="'/app/deploy/'+hook.ref">查看部署配置 →</RouterLink>
          <p v-if="hook.deploy_task_id">部署版本未核实</p>
          <p v-for="(result,j) in hook.results" :key="j" :class="tone(result.status)">↳ {{ result.name }} · {{ label(result.status) }} · 健康检查 {{ label(result.health) }}</p>
        </article>
      </div>
    </template>
  </section>
</template>
<style scoped>
.flow { overflow-wrap:anywhere; }
.flow label { display:grid; gap:.375rem; min-width:0; }
.flow article { display:flex; flex-direction:column; gap:.45rem; min-width:0; border-width:1px; padding:1rem; border-radius:.75rem; background:var(--card); }
.flow small { font-size:.75rem; color:var(--muted-foreground); }
.flow strong { font-weight:600; }
.path,.branches { display:grid; gap:1.7rem; grid-template-columns:repeat(3,minmax(0,1fr)); }
.path article { position:relative; }
.path article+article:before { content:"→"; position:absolute; top:45%; left:-1.35rem; color:var(--muted-foreground); }
.branches { grid-template-columns:repeat(auto-fit,minmax(min(16rem,100%),1fr)); gap:.75rem; }
@container workspace (width < 48rem) {
  .path { grid-template-columns:1fr; }
  .path article+article:before { content:"↓"; top:-1.55rem; left:50%; }
}
</style>
