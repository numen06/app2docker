<template>
  <Button v-if="team.canManageTeam" size="sm" variant="outline" @click="open = true">
    <AppIcon name="terminal" />一键接入
  </Button>
  <FormDialog v-if="open" v-model="open" title="一键接入主机" icon="terminal" size="lg">
    <div class="min-w-0 space-y-4 text-sm">
      <p class="break-all">接入团队 · <strong>{{ team.activeTeam?.name }}</strong></p>
      <UiTabs v-model="kind" :items="types" />
      <fieldset v-if="kind === 'agent'" class="space-y-2" :disabled="busy || !!current">
        <legend class="font-medium">主机用途</legend>
        <div class="grid grid-cols-2 gap-2">
          <Button v-for="item in purposes" :key="item.value" type="button"
            :aria-pressed="purpose === item.value" :variant="purpose === item.value ? 'default' : 'outline'"
            :disabled="busy || !!current" @click="purpose = item.value">
            {{ item.label }}
          </Button>
        </div>
        <p class="text-xs leading-5 text-muted-foreground">
          {{ purpose === 'build' ? '只接收本团队的单架构 Docker 镜像构建，每次一项。会收到构建上下文及参数，镜像回传服务端，不能作为部署目标。' : '作为部署目标，不分配构建任务。实际发布需单独授权。' }}
        </p>
      </fieldset>
      <p v-else class="font-medium">主机用途 · 部署</p>
      <p class="text-muted-foreground">{{ descriptions[kind] }}</p>
      <p v-if="kind === 'agent'" class="text-xs text-muted-foreground">
        仅在可信 Linux 主机使用。客户端需要访问 Docker 套接字，默认关闭业务发布。已有同名容器会停止安装。安装后可在卡片切换用途，自动提示本机 Portainer。
      </p>
      <p v-else class="text-xs text-muted-foreground">只登记连接信息，不安装软件。接入后请在主机卡片上测试连接。</p>
      <AlertBanner :message="error" />
      <template v-if="current">
        <div class="flex flex-wrap items-center gap-2">
          <Badge variant="secondary">{{ remaining }} 秒内有效</Badge>
          <span v-if="current.architecture">Linux / {{ current.architecture }}</span>
          <Button size="sm" variant="ghost" :disabled="busy" @click="requestTicket(true)">撤销命令</Button>
        </div>
        <div class="rounded-lg bg-slate-950 p-3 font-mono text-xs leading-6 text-slate-100 [overflow-wrap:anywhere]">
          <code>{{ reveal ? current.command : current.command.replace(/code=[\w-]+/, 'code=••••••••') }}</code>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <Button size="sm" @click="copy"><AppIcon name="copy" />复制完整命令</Button>
          <Button size="sm" variant="outline" @click="reveal = !reveal">{{ reveal ? '隐藏接入码' : '显示接入码' }}</Button>
        </div>
      </template>
      <Button v-else :disabled="busy" :loading="busy" @click="requestTicket(false)">生成接入命令</Button>
      <p class="text-xs leading-5 text-muted-foreground">在目标机终端运行一次。命令 10 分钟内有效，签发即授权这台主机加入。重新生成会替换你在当前团队签发的同类型旧命令，请勿转发。</p>
    </div>
  </FormDialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from "vue";
import axios from "axios";
import { useTeamStore } from "@/stores/team";
import { copyToClipboard } from "@/utils/clipboard";
import { toastSuccess } from "@/utils/notify";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import Button from "@/components/ui/button/Button.vue";
import Badge from "@/components/ui/badge/Badge.vue";

const emit = defineEmits(["refresh"]);
const team = useTeamStore();
const open = ref(false);
const kind = ref("agent");
const purpose = ref("deploy");
const purposes = [{value:"deploy",label:"部署"}, {value:"build",label:"分担构建"}];
const types = [{value:"agent",label:"Agent"}, {value:"ssh",label:"SSH"}, {value:"portainer",label:"Portainer"}];
const descriptions = {
  agent: "在有 curl 和 Docker 权限的目标机运行。自动加载 Rust Agent 镜像，以主机名登记并启动容器。",
  ssh: "在已启用 SSH 的主机运行。确认服务端可访问的地址、端口和账号，按提示输入 SSH 密码。私钥方式请用手动添加。",
  portainer: "在 Portainer 主机运行。确认 HTTPS 地址、环境 Endpoint ID，按提示输入 API Key。",
};
const busy = ref(false);
const error = ref("");
const reveal = ref(false);
const tickets = ref({});
const now = ref(Date.now());
const remaining = computed(() => Math.max(0, Math.ceil(((tickets.value[kind.value]?.deadline || 0) - now.value) / 1000)));
const current = computed(() => remaining.value ? tickets.value[kind.value] : null);
let timer;

watch(() => team.activeTeamIdForApi, () => { open.value = false; });
watch([kind, open], () => { reveal.value = false; error.value = ""; });
watch(open, value => {
  clearInterval(timer);
  if (value) {
    kind.value = "agent";
    purpose.value = "deploy";
    now.value = Date.now();
    timer = setInterval(() => {
      now.value = Date.now();
      for (const [type, item] of Object.entries(tickets.value)) {
        if (item.deadline <= now.value) delete tickets.value[type];
      }
    }, 1000);
  } else {
    tickets.value = {};
    emit("refresh");
  }
});
onBeforeUnmount(() => clearInterval(timer));

async function requestTicket(cancel) {
  const type = kind.value;
  const team_id = team.activeTeamIdForApi;
  busy.value = true;
  error.value = "";
  try {
    if (cancel) {
      await axios.delete("/api/host-join/tickets/" + current.value.ticket_id, { params: { team_id } });
      delete tickets.value[type];
      reveal.value = false;
    } else {
      const { data } = await axios.post("/api/host-join/tickets", null, { params: { team_id, kind: type, purpose: type === "agent" ? purpose.value : "deploy" } });
      if (open.value && team.activeTeamIdForApi === team_id) {
        tickets.value[type] = { ...data, deadline: Date.now() + data.expires_in * 1000 };
      }
    }
  } catch (e) {
    error.value = e.response?.data?.detail || "接入命令请求失败，请重试";
  } finally {
    busy.value = false;
  }
}
async function copy() {
  if (!current.value) return;
  if (await copyToClipboard(current.value.command)) toastSuccess("已复制，请在目标主机执行");
  else error.value = "复制失败，请显示接入码并手动复制";
}
</script>
