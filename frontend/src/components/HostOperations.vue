<script setup>
import { computed, ref, watch } from "vue";
import axios from "axios";
import { useTeamStore } from "@/stores/team";
import { showConfirm } from "@/composables/useConfirm";
import { toastSuccess, toastError } from "@/utils/notify";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import UiLabel from "@/components/ui/label/Label.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";

const props = defineProps({ agents: Array });
const emit = defineEmits(["refresh"]);
const team = useTeamStore();
const agents = computed(() => props.agents.filter(h => h.managed && h.status === "online"));
const target = ref(null), agent = ref(""), mode = ref("");
const services = ref([]), address = ref(""), endpoints = ref([]), endpoint = ref("");
const username = ref(""), credential = ref(""), busy = ref(false), error = ref("");
const selected = computed(() => services.value.find(s => s.address === address.value));
const builtin = computed(() => agents.value.some(a => a.builtin && a.host_id === agent.value));
const route = computed(() => mode.value === "route");
const additional = ref(false);
const canConnect = computed(() => selected.value && (!selected.value.joined || additional.value));
const ssh = computed(() => selected.value?.kind === "ssh");
const params = () => ({ team_id: team.activeTeamIdForApi });
const url = () => "/api/agent-ops/" + agent.value + "/services";
const detail = e => typeof e.response?.data?.detail === "string" ? e.response.data.detail : "操作失败，请检查 Agent 连接";
let generation = 0;
function clearSecret() {
  additional.value = false;
  username.value = credential.value = endpoint.value = "";
  endpoints.value = [];
  error.value = "";
}
function close() {
  generation++;
  mode.value = address.value = agent.value = "";
  services.value = [];
  target.value = null;
  busy.value = false;
  clearSecret();
}
watch(() => team.activeTeamIdForApi, close);
watch(agents, online => {
  if (mode.value === "discover" && agent.value && !online.some(a => a.host_id === agent.value)) close();
});
async function discover() {
  clearSecret();
  services.value = [];
  address.value = "";
  if (!agent.value) return;
  const id = ++generation;
  busy.value = true;
  try {
    const { data } = await axios.get(url(), { params: params() });
    if (id !== generation) return;
    services.value = data.services;
    const available = data.services.filter(s => !s.joined);
    address.value = (available.find(s => s.local && s.address.startsWith("https:")) || available.find(s => s.local && s.kind === "portainer") || available[0] || data.services[0])?.address || "";
  } catch (e) {
    if (id === generation) error.value = detail(e);
  } finally {
    if (id === generation) busy.value = false;
  }
}
async function open(action, host) {
  if (!team.canManageTeam) return;
  close();
  if (action === "purpose") {
    const id = generation;
    const build = host.purpose !== "build";
    const ok = await showConfirm({
      title: build ? "切换为构建" : "切换为部署",
      message: host.name + (build ? " 将接收团队的构建上下文和参数，暂停作为部署目标。仅在可信主机使用。"
        : " 将停止接收构建任务。业务发布仍受主机本地开关控制。"),
      confirmText: "确认切换",
    });
    if (!ok || id !== generation) return;
    try {
      const purpose = build ? "build" : "deploy";
      await axios.put("/api/agent-ops/" + host.host_id + "/purpose", null, { params: { ...params(), purpose } });
      toastSuccess("用途已更新，等待 Agent 上报");
      emit("refresh", true);
    } catch (e) { toastError(detail(e)); }
    return;
  }
  mode.value = action;
  target.value = host;
  if (route.value) agent.value = host.relay_agent_id || "";
  else {
    agent.value = host?.host_id || agents.value.find(h => h.local_portainer === "found")?.host_id || agents.value[0]?.host_id || "";
    await discover();
  }
}
defineExpose({ open });
async function save() {
  if (busy.value) return;
  const id = ++generation;
  const h = target.value;
  busy.value = true;
  error.value = "";
  try {
    if (route.value) {
      await axios.put("/api/agent-ops/routes/" + h.host_type + "/" + h.host_id, null,
        { params: { ...params(), agent_id: agent.value } });
    } else {
      const { data } = await axios.post(url(), {
        address: address.value, username: username.value, credential: credential.value,
        endpoint_id: endpoint.value || null,
      }, { params: params() });
      if (id !== generation) return;
      if (data.endpoints) {
        endpoints.value = data.endpoints;
        return;
      }
    }
    if (id !== generation) return;
    toastSuccess(route.value ? "连接方式已更新，请测试连接" : "验证通过，已接入主机");
    close();
    emit("refresh", false);
  } catch (e) {
    if (id === generation) error.value = detail(e);
  } finally {
    if (id === generation) busy.value = false;
  }
}
</script>

<template>
  <Button v-if="team.canManageTeam" size="sm" variant="outline" @click="open('discover')">发现并接入</Button>
  <FormDialog v-if="mode" :model-value="true" :title="route ? '更改连接方式' : '发现并接入'" @update:model-value="close">
    <div class="min-w-0 space-y-4 text-sm">
      <p v-if="route" class="break-all font-medium">{{ target.name }}</p>
      <div v-if="route || agents.length" class="space-y-2">
        <UiLabel for="ops-agent">{{ route ? '连接方式' : '在线 Agent' }}</UiLabel>
        <NativeSelect id="ops-agent" v-model="agent" :disabled="busy" @change="!route && discover()">
          <option v-if="route" value="">服务端直连</option>
          <option v-if="route && target.relay_agent_id && !agents.some(a => a.host_id === target.relay_agent_id)"
            :value="target.relay_agent_id" disabled>{{ target.relay_agent_name || target.relay_agent_id }} · 未连接</option>
          <option v-for="a in agents" :key="a.host_id" :value="a.host_id">{{ a.name }}</option>
        </NativeSelect>
      </div>
      <p v-if="!agents.length" class="text-muted-foreground">暂无可用的在线 Agent。请检查内置 Agent 的状态和管理权限，或通过「一键接入」安装独立 Agent 3.3.0 或更高版本。</p>
      <p v-if="route" class="text-muted-foreground">切换后将使用原凭证。请确认目标地址可信，所选 Agent 的服务清单中须包含该地址。</p>
      <template v-else-if="agents.length">
        <div class="flex items-center justify-between gap-2">
          <UiLabel for="ops-service">可用服务</UiLabel>
          <Button size="sm" variant="ghost" :disabled="busy" @click="discover">刷新</Button>
        </div>
        <NativeSelect v-if="services.length" id="ops-service" v-model="address" :disabled="busy" @change="clearSecret">
          <option v-for="s in services" :key="s.address" :value="s.address">
            {{ s.local ? '本机 ' : '' }}{{ s.kind === 'ssh' ? 'SSH' : 'Portainer' }} · {{ s.address }}{{ s.joined ? '（已接入）' : '' }}
          </option>
        </NativeSelect>
        <p v-else-if="busy" class="text-muted-foreground">正在读取服务清单…</p>
        <p v-else class="break-words text-muted-foreground">尚未发现服务。请检查本机 Portainer 容器及端口，或通过
          <code class="break-all">{{ builtin ? 'A2D_LOCAL_AGENT_RELAY_TARGETS' : 'APP2DOCKER_RELAY_TARGETS' }}</code>
          登记内网地址。约 20 秒后可刷新。</p>
        <div v-if="selected?.joined && !additional" class="space-y-2 text-muted-foreground">
          <p>该服务已通过此 Agent 接入。</p>
          <Button v-if="!ssh" variant="outline" size="sm" @click="additional = true">接入其他环境</Button>
        </div>
        <template v-else-if="selected">
          <p v-if="address.startsWith('http:')" class="text-xs text-amber-700">Agent 到 Portainer 使用 HTTP，仅在可信内网使用。建议优先选择受信任的 HTTPS 服务。</p>
          <div v-if="ssh" class="space-y-2">
            <UiLabel for="ops-user">SSH 用户名</UiLabel>
            <Input id="ops-user" v-model="username" autocomplete="off" :disabled="busy" />
          </div>
          <div class="space-y-2">
            <UiLabel for="ops-secret">{{ ssh ? 'SSH 密码' : 'Portainer API Key' }}</UiLabel>
            <Input id="ops-secret" v-model="credential" type="password" autocomplete="new-password" :disabled="busy" @input="endpoints = []; endpoint = ''" />
          </div>
          <div v-if="endpoints.length" class="space-y-2">
            <UiLabel for="ops-endpoint">Portainer 环境</UiLabel>
            <NativeSelect id="ops-endpoint" v-model="endpoint" :disabled="busy">
              <option value="" disabled>选择环境</option>
              <option v-for="e in endpoints" :key="e.id" :value="e.id">{{ e.name }}</option>
            </NativeSelect>
          </div>
        </template>
      </template>
      <AlertBanner :message="error" />
    </div>
    <template #footer>
      <Button variant="outline" @click="close">关闭</Button>
      <Button v-if="route" :disabled="busy || agent === (target.relay_agent_id || '')" @click="save">保存连接方式</Button>
      <Button v-else-if="canConnect" :loading="busy"
        :disabled="busy || !credential || (ssh && !username.trim()) || (endpoints.length && !endpoint)" @click="save">验证并接入</Button>
    </template>
  </FormDialog>
</template>
