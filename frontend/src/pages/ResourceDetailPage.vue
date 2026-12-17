<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, ref, shallowRef } from "vue";
import { useRoute, useRouter } from "vue-router";
import axios from "axios";
import { ArrowLeft, Link2 } from "lucide-vue-next";
import { useTeamStore } from "@/stores/team";
import { copyToClipboard } from "@/utils/clipboard";
import { toastSuccess, toastError } from "@/utils/notify";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import Button from "@/components/ui/button/Button.vue";

const route = useRoute();
const router = useRouter();
const team = useTeamStore();
const id = String(route.params.resourceId);
const pipelineId = String(route.params.pipelineId || "");
const key = route.name;
const section = route.meta.resource.section;
const resource = shallowRef(null);
const error = ref("");
const pages = {
  "host-info": () => import("./HostInfo.vue"),
  "role-permissions": () => import("./RolePermissions.vue"),
  "request-info": () => import("@/components/TeamApprovalRequestsPanel.vue"),
  "template-info": () => import("./TemplateDetails.vue"),
  "source-files": () => import("@/components/DataSourcePanel.vue"),
  "credential-history": () => import("./CredentialHistory.vue"),
  "run-evidence": () => import("@/components/pipeline/detail/RunTrace.vue"),
};
const page = defineAsyncComponent(pages[key]);
const list = key === "run-evidence" ? { name: "pipeline-history", params: { pipelineId } }
  : key === "credential-history" ? { path: "/app/credentials" }
  : key === "request-info" ? { path: "/app/team", query: { tab: "requests" } }
  : { path: "/app/" + section };
const labels = { host: "主机管理", roles: "角色管理", "team-requests": "团队申请", template: "模板管理",
  datasource: "数据源", pipeline: key === "run-evidence" ? "历史构建" : "流水线凭证" };
const pageProps = computed(() => key === "run-evidence"
  ? { task: resource.value, onAttempts: run => router.push({ ...list, query: { run } }) }
  : { detail: resource.value });

function back() {
  const prev = router.options.history.state.back;
  if (prev && prev.split("?")[0] === router.resolve(list).path) router.back();
  else router.replace(list);
}

async function copyPage() {
  const query = {};
  if (key === "template-info" && route.query.tab === "parse") query.tab = "parse";
  if (team.activeTeamId && section !== "roles") query.team_id = team.activeTeamId;
  const url = new URL(router.resolve({ path: route.path, query }).href, window.location.origin);
  if (await copyToClipboard(url.href)) toastSuccess("已复制页面链接，访问时需要相应权限");
  else toastError("请复制浏览器地址栏中的链接");
}

let request;
async function load() {
  request?.abort();
  request = new AbortController();
  const { signal } = request;
  error.value = "";
  const get = async (path, params) => (await axios.get("/api/" + path, { params, signal, timeout: 30000 })).data;
  const safeId = encodeURIComponent(id);
  try {
    if (!id || id === "." || id === ".." || (key !== "template-info" && /[\\/]/.test(id))) {
      error.value = "无效的记录地址。";
      return;
    }
    let data;
    switch (key) {
      case "host-info":
        data = await get("agent-hosts/" + safeId);
        break;
      case "role-permissions": {
        const [roles, permissions] = await Promise.all([get("roles"), get("permissions")]);
        const role = roles.roles.find(r => String(r.role_id) === id);
        if (role) data = { role, names: Object.fromEntries(permissions.permissions.map(p => [p.code, p.name])) };
        break;
      }
      case "request-info":
        data = (await get("team-approval-requests/" + safeId)).request;
        break;
      case "source-files":
        data = await get("git-sources/" + safeId);
        break;
      case "template-info": {
        const template = await get("templates", { name: id });
        const metadata = await get("templates", { query: id, page_size: 50 }).catch(() => null);
        data = { ...metadata?.items?.find(t => t.name === id), ...template };
        break;
      }
      case "credential-history": {
        const params = { team_id: team.activeTeamIdForApi };
        const catalog = await get("pipeline-credentials", params);
        if (!catalog.can_manage) {
          if (!signal.aborted) error.value = "仅团队管理员可以查看凭证使用记录。";
          return;
        }
        const credential = catalog.items.find(c => String(c.id) === id);
        if (credential) data = { name: credential.name, pipelines: catalog.pipelines,
          events: await get("pipeline-credentials/" + safeId + "/history", params) };
        break;
      }
      case "run-evidence": {
        if (!/^[\w-]+$/.test(pipelineId)) break;
        const history = await get("pipelines/" + pipelineId + "/tasks", { search: id, page_size: 200 });
        data = history.tasks.find(t => (t.task_id || t.ci?.run_id) === id && t.ci?.run_id);
        break;
      }
    }
    if (signal.aborted) return;
    if (data) resource.value = data;
    else error.value = "该记录不存在，或当前团队无权查看。";
  } catch (e) {
    if (!signal.aborted) error.value = ({ 403: "当前账号或团队无权查看此记录。", 404: "记录不存在或已删除。" })[e.response?.status] || "加载详情失败，请重试。";
  }
}
load();
onBeforeUnmount(() => request?.abort());
</script>

<template>
  <section class="min-w-0 space-y-4 [overflow-wrap:anywhere]" data-resource-detail>
    <div class="flex flex-wrap items-center justify-between gap-2">
      <Button size="sm" variant="ghost" class="-ml-2" @click="back"><ArrowLeft />返回{{ labels[section] }}</Button>
      <Button size="sm" variant="outline" @click="copyPage"><Link2 />复制页面链接</Button>
    </div>
    <AlertBanner :message="error" />
    <Button v-if="error" size="sm" variant="outline" @click="load">重新加载</Button>
    <p v-else-if="!resource" class="text-sm text-muted-foreground" role="status">正在加载详情…</p>
    <div v-else class="panel p-4 sm:p-5">
      <component :is="page" v-bind="pageProps" />
    </div>
  </section>
</template>
