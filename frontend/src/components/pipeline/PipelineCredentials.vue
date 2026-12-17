<script setup>
import { computed, onMounted, ref, watch } from "vue";
import axios from "axios";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import { Badge } from "@/components/ui/badge";
import { showConfirm } from "@/composables/useConfirm";
import { toastError, toastSuccess } from "@/utils/notify";

const props = defineProps({ teamId: String });
const api = "/api/pipeline-credentials";
const params = { team_id: props.teamId };
const types = { text: "密文", password: "用户名和密码", access_key: "AccessKey", file: "机密文件", android: "安卓签名证书" };
const fields = { text: ["value"], password: ["username","password"], access_key: ["id","secret"], file: ["file"], android: ["file","password","alias"] };
const labels = { value: "密文", username: "用户名", password: "密码", id: "AccessKey ID", secret: "AccessKey Secret", file: "文件（最多 1 MiB）", alias: "证书别名" };
const actions = { migrate: "迁入", create: "新增", edit: "修改", rotate: "更换", enable: "启用", disable: "停用", use: "调用", publish: "发布前校验", denied: "拒绝" };
const states = { active: "已启用", disabled: "已停用", expired: "已过期", expiring: "30 天内到期" };
const items = ref([]), pipelines = ref([]), admin = ref(false);
const loading = ref(false), busy = ref(false), error = ref("");
const search = ref(""), filter = ref("");
const editor = ref(false), form = ref({}), material = ref({}), rotate = ref(false);
const events = ref([]), historyOpen = ref(false), selected = ref(null);
const managed = item => item.provider !== "encrypted";
const pipelineName = id => pipelines.value.find(p => p.id === id)?.name || id;
const visible = computed(() => items.value.filter(item =>
  (!filter.value || item.shared || item.pipelines.includes(filter.value)) &&
  [item.name, types[item.kind], item.description].join(" ").toLowerCase().includes(search.value.trim().toLowerCase())));
function example(item) {
  const multi = ["password","access_key"].includes(item.kind);
  return "env:\n" + fields[item.kind].map(k => "  " + k.toUpperCase() + ": $" +
    "{{ secrets." + item.name + (multi ? "." + k : "") + " }}").join("\n");
}
function message(e) {
  const detail = e.response?.data?.detail;
  return typeof detail === "string" ? detail : "操作失败，请稍后重试";
}
async function refresh() {
  if (!props.teamId) return;
  loading.value = true;
  error.value = "";
  try {
    const { data } = await axios.get(api, { params });
    items.value = data.items;
    pipelines.value = data.pipelines;
    admin.value = data.can_manage;
  } catch (e) { error.value = message(e); }
  finally { loading.value = false; }
}
onMounted(refresh);
function edit(item) {
  form.value = item ? { ...item, pipelines: [...item.pipelines] }
    : { name: "", description: "", kind: "text", expires: "", shared: false, pipelines: [] };
  rotate.value = false;
  editor.value = true;
}
watch([editor, rotate, () => form.value.kind], () => { material.value = {}; });
async function save() {
  const f = form.value;
  if (!f.shared && !f.pipelines.length) return toastError("请选择授权流水线");
  if (f.shared && !(await showConfirm({ message: "团队内所有受支持的工作流都可读取此凭证，确认共享吗？" }))) return;
  busy.value = true;
  try {
    const body = { description: f.description, expires: f.expires || null, shared: f.shared,
      pipelines: f.shared ? [] : f.pipelines };
    if (!f.id || rotate.value) {
      body.material = { ...material.value };
      if (fields[f.kind].includes("file")) {
        const file = body.material.file;
        if (!file?.size || file.size > 1048576) return toastError("请选择 1 B 到 1 MiB 的文件");
        body.material.file = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(",")[1]);
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
      }
    }
    if (f.id) await axios.put(api + "/" + f.id, { ...body, revision: f.revision }, { params });
    else await axios.post(api, { ...body, name: f.name.trim(), kind: f.kind }, { params });
    editor.value = false;
    toastSuccess("凭证已保存");
    await refresh();
  } catch (e) { toastError(message(e)); }
  finally { busy.value = false; }
}
async function change(item, remove = false) {
  const action = remove ? "永久删除" : item.enabled ? "停用" : "启用";
  const hint = managed(item) && item.enabled ? "停用后安卓 QA 签名和 DEBUG 发布将被阻止。" : "";
  if (!(await showConfirm({ message: "确认" + action + "「" + item.name + "」？" + hint, danger: remove || item.enabled }))) return;
  busy.value = true;
  try {
    const path = api + "/" + item.id;
    if (remove) await axios.delete(path, { params: { ...params, revision: item.revision } });
    else await axios.put(path, { revision: item.revision, enabled: !item.enabled }, { params });
    toastSuccess("凭证已" + action);
    await refresh();
  } catch (e) { toastError(message(e)); }
  finally { busy.value = false; }
}
async function history(item) {
  try {
    const { data } = await axios.get(api + "/" + item.id + "/history", { params });
    selected.value = item;
    events.value = data;
    historyOpen.value = true;
  } catch (e) { toastError(message(e)); }
}
</script>

<template>
  <section class="space-y-4">
    <div class="flex flex-wrap items-center gap-2">
      <Input v-model="search" class="max-w-xs" aria-label="搜索凭证" placeholder="搜索名称、类型或说明" />
      <UiNativeSelect v-model="filter" aria-label="筛选授权流水线" class="max-w-xs">
        <option value="">全部流水线</option>
        <option v-for="p in pipelines" :key="p.id" :value="p.id">{{ p.name }}</option>
      </UiNativeSelect>
      <Button variant="outline" :disabled="loading || busy" @click="refresh">刷新</Button>
      <Button v-if="admin" class="sm:ml-auto" :disabled="busy" @click="edit()">新增凭证</Button>
    </div>
    <p v-if="!teamId">请选择团队</p>
    <p v-else-if="error" class="text-destructive">{{ error }}</p>
    <p v-else-if="loading" class="text-muted-foreground">正在加载凭证…</p>
    <div v-else class="overflow-x-auto rounded-lg border">
      <UiTable>
        <UiTableHeader><UiTableRow>
          <UiTableHead>凭证</UiTableHead><UiTableHead>授权范围</UiTableHead>
          <UiTableHead>状态 / 到期日</UiTableHead><UiTableHead>调用次数</UiTableHead>
          <UiTableHead v-if="admin" class="text-right">操作</UiTableHead>
        </UiTableRow></UiTableHeader>
        <UiTableBody>
          <UiTableRow v-if="!visible.length"><UiTableCell colspan="5" class="p-8 text-center text-muted-foreground">暂无匹配的凭证</UiTableCell></UiTableRow>
          <UiTableRow v-for="item in visible" :key="item.id">
            <UiTableCell class="min-w-56 max-w-sm space-y-1">
              <div class="font-medium break-all">{{ item.name }}</div>
              <div class="text-xs text-muted-foreground">{{ types[item.kind] }}{{ managed(item) ? " · NUC 隔离托管" : "" }}</div>
              <div class="break-all text-xs text-muted-foreground">{{ item.description }}</div>
              <details v-if="item.fingerprint || !managed(item)" class="text-xs">
                <summary class="cursor-pointer text-primary">{{ item.kind === "file" ? "指纹和引用示例" : item.fingerprint ? "查看指纹" : "引用示例" }}</summary>
                <p v-if="item.fingerprint" class="my-2 break-all font-mono">SHA-256 {{ item.fingerprint }}</p>
                <pre v-if="!managed(item) && item.kind !== 'android'" class="my-2 whitespace-pre-wrap break-all">{{ example(item) }}</pre>
              </details>
            </UiTableCell>
            <UiTableCell class="max-w-xs break-words">{{ item.shared ? "团队共享" : item.pipelines.map(pipelineName).join("、") }}</UiTableCell>
            <UiTableCell class="whitespace-nowrap">
              <Badge :variant="({active:'success',expiring:'warning',expired:'danger',disabled:'default'})[item.status]">{{ states[item.status] }}</Badge>
              <div class="mt-1 text-xs text-muted-foreground">{{ item.expires || "未设到期日" }}</div>
            </UiTableCell>
            <UiTableCell>{{ item.uses }}</UiTableCell>
            <UiTableCell v-if="admin" class="whitespace-nowrap text-right">
              <Button variant="ghost" size="sm" @click="history(item)">使用记录</Button>
              <Button v-if="!managed(item)" variant="ghost" size="sm" :disabled="busy" @click="edit(item)">编辑</Button>
              <Button variant="outline" size="sm" :disabled="busy" @click="change(item)">{{ item.enabled ? "停用" : "启用" }}</Button>
              <Button v-if="!managed(item) && !item.enabled" variant="ghost" size="sm" class="text-destructive" :disabled="busy" @click="change(item,true)">删除</Button>
            </UiTableCell>
          </UiTableRow>
        </UiTableBody>
      </UiTable>
    </div>
    <p class="text-sm text-muted-foreground">凭证保存后无法查看明文。NUC 隔离托管的凭证仅供原安卓流水线使用，密钥更换需在签名环境完成。</p>
    <FormDialog v-model="editor" :title="form.id ? '编辑凭证' : '新增凭证'" size="lg">
      <div v-if="editor" class="space-y-4">
        <UiLabel class="grid gap-2">名称<Input v-model="form.name" :disabled="!!form.id" maxlength="64" placeholder="以字母或下划线开头，可含数字和短横线" /></UiLabel>
        <UiLabel class="grid gap-2">类型<UiNativeSelect v-model="form.kind" :disabled="!!form.id">
          <option v-for="(title,key) in types" :key="key" :value="key">{{ title }}</option>
        </UiNativeSelect></UiLabel>
        <UiLabel class="grid gap-2">说明<Input v-model="form.description" maxlength="240" placeholder="选填，请勿填写密钥" /></UiLabel>
        <UiLabel v-if="form.id" class="flex items-center gap-2"><UiCheckbox v-model="rotate" />更换凭证内容</UiLabel>
        <p v-if="form.kind === 'android'" class="text-sm text-muted-foreground">仅支持 P12，自动读取证书到期日。新证书仅加密保存，不会替换 NUC 签名证书，也无法通过工作流读取。</p>
        <UiLabel v-else class="grid gap-2">到期日（可选，UTC）<Input v-model="form.expires" type="date" /></UiLabel>
        <div v-if="!form.id || rotate" :key="form.kind" class="space-y-3">
          <UiLabel v-for="field in fields[form.kind]" :key="field" class="grid gap-2">{{ labels[field] }}
            <Input v-if="field === 'file'" type="file" @change="material.file = $event.target.files[0]" />
            <Input v-else v-model="material[field]" type="password" autocomplete="new-password" />
          </UiLabel>
        </div>
        <UiLabel class="flex items-center gap-2"><UiCheckbox v-model="form.shared" />团队共享</UiLabel>
        <div v-if="!form.shared" class="space-y-2">
          <div class="text-sm font-medium">授权流水线</div>
          <div class="max-h-36 space-y-2 overflow-y-auto rounded-md border p-3">
            <UiLabel v-for="p in pipelines" :key="p.id" class="flex items-center gap-2"><UiCheckbox v-model="form.pipelines" :value="p.id" />{{ p.name }}</UiLabel>
            <p v-if="!pipelines.length" class="text-sm">请先创建流水线</p>
          </div>
        </div>
        <p class="text-xs text-muted-foreground">仅 GitHub Actions 工作流可在 run 步骤中引用通用凭证。请仅授权可信的仓库、分支和工作流。</p>
      </div>
      <template #footer><Button variant="outline" @click="editor=false">取消</Button><Button :disabled="busy" @click="save">保存</Button></template>
    </FormDialog>
    <FormDialog v-model="historyOpen" :title="(selected?.name || '') + ' · 使用记录'" size="lg">
      <div class="text-sm text-muted-foreground">最近 100 条操作与调用记录</div>
      <div v-for="(event,i) in events" :key="i" class="space-y-1 border-b py-3 text-sm">
        <div class="flex justify-between gap-3"><strong>{{ actions[event.action] }}</strong>{{ new Date(event.created).toLocaleString() }}</div>
        <p v-if="event.pipeline_id">{{ pipelineName(event.pipeline_id) }}</p>
        <p v-if="event.task_id" class="break-all text-xs">任务 {{ event.task_id }}</p>
        <p v-if="event.actor" class="break-all text-xs">操作人 {{ event.actor }}</p>
      </div>
    </FormDialog>
  </section>
</template>
