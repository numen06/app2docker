<template>
  <div>
    <PageToolbar title="镜像仓库配置" icon="box">
      <template #actions>
        <Button variant="outline" size="sm" :disabled="loadingRegistries" @click="loadRegistries">
          <AppIcon name="sync-alt" />
          刷新
        </Button>
        <Button
          variant="outline"
          size="sm"
          class="w-full sm:w-auto"
          title="添加 Docker Hub 演示源（DaoCloud 加速，无需账号）"
          :disabled="loadingRegistries || creatingDemoRegistry"
          @click="createDemoPublicRegistry"
        >
          <AppIcon  name="cloud" />
          新建公共仓库
        </Button>
        <Button size="sm" class="w-full sm:w-auto" @click="showCreateRegistryModal">
          <AppIcon  name="plus" />
          新建仓库
        </Button>
      </template>
    </PageToolbar>

    <div v-if="loadingRegistries" class="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
      <AppIcon  name="spinner" spin />
      加载中…
    </div>

    <EmptyState
      v-else-if="!registries.length"
      message='暂无镜像仓库，点击「新建仓库」添加'
      icon="box"
    />

    <div v-else class="grid grid-cols-1 gap-4 [overflow-wrap:anywhere] @min-[49rem]/workspace:grid-cols-2 @min-[76rem]/workspace:grid-cols-3">
      <Card
        v-for="(registry, index) in registries"
        :key="registry.registry_id || index"
        :class="registry.active ? 'ring-2 ring-ring ring-offset-1' : ''"
        class="resource-card transition-shadow hover:shadow-md"
      >
        <CardHeader class="resource-card-head border-b border-border p-4">
          <div class="flex items-start justify-between gap-2">
            <CardTitle class="min-w-0 truncate text-base" :title="registry.name">{{ registry.name }}</CardTitle>
            <Badge v-if="registry.active" class="shrink-0" variant="info">激活</Badge>
          </div>
          <div class="flex flex-wrap gap-1">
            <Button variant="outline" size="sm" class="flex-1" title="编辑" @click="editRegistry(index)">
              <AppIcon  name="edit" />
            </Button>
            <Button
              variant="outline"
              size="sm"
              class="flex-1"
              :disabled="testingRegistry === index"
              title="测试连接" @click="testRegistryLogin(index)"
            >
              <AppIcon name="vial" />
            </Button>
            <Button
              variant="outline"
              size="sm"
              class="flex-1"
              title="成员授权"
              @click="openResourcePermission(registry)"
            >
              <AppIcon  name="user-shield" />
            </Button>
            <Button
              variant="destructive"
              size="sm"
              class="flex-1"
              title="删除" @click="removeRegistry(registry)"
            >
              <AppIcon  name="trash" />
            </Button>
          </div>
        </CardHeader>
        <CardContent class="space-y-3 p-4 text-sm">
          <div class="flex gap-2 text-muted-foreground">
            <AppIcon  name="server" class="mt-0.5 w-4 shrink-0 text-muted-foreground" />
            <code class="truncate font-mono text-xs text-foreground" :title="registry.registry">{{
              registry.registry
            }}</code>
          </div>
          <div class="flex min-w-0 gap-2 text-muted-foreground">
            <AppIcon  name="tag" class="mt-0.5 w-4 shrink-0 text-muted-foreground" />
            <span class="truncate" :title="registry.registry_prefix">前缀：{{ registry.registry_prefix || "—" }}</span>
          </div>
          <div class="flex gap-2 text-muted-foreground">
            <AppIcon  name="shield-alt" class="mt-0.5 w-4 shrink-0 text-muted-foreground" />
            <span>{{
              !registry.username && !registry.has_password
                ?"无需认证（公开仓库）"
                : registry.username && registry.has_password
                  ?"已配置认证"
                  :"认证不完整"
            }}</span>
          </div>
          <div
            v-if="registry.username || registry.has_password"
            class="flex gap-2 text-muted-foreground"
          >
            <AppIcon  name="user" class="mt-0.5 w-4 shrink-0 text-muted-foreground" />
            <span class="truncate" :title="registry.username">账号：{{ registry.username ||"未设置" }}</span>
          </div>
          <div
            v-if="registry.username || registry.has_password"
            class="flex gap-2 text-muted-foreground"
          >
            <AppIcon  name="key" class="mt-0.5 w-4 shrink-0 text-muted-foreground" />
            <span>密码：{{ registry.has_password ?"已设置" :"未设置" }}</span>
          </div>
          <AlertBanner
            v-if="registryTestResult[index]"
            :message="registryTestResult[index].message"
            :variant="registryTestResult[index].success ? 'success' : 'danger'"
            :show-icon="true"
            class="!mt-0"
          />
        </CardContent>
      </Card>
    </div>

    <FormDialog
      v-model="showRegistryModal"
      :title="editingRegistryId ? '编辑镜像仓库' : '新建镜像仓库'"
      icon="box"
      size="lg"
    >
      <form class="space-y-4" @submit.prevent="saveRegistry">
        <div class="space-y-2">
          <Label>仓库名称 <span class="text-red-500">*</span></Label>
          <Input v-model="registryForm.name" placeholder="如：Docker Hub" required />
        </div>
        <div class="space-y-2">
          <Label>Registry 地址 <span class="text-red-500">*</span></Label>
          <Input v-model="registryForm.registry" placeholder="docker.io" required />
        </div>
        <div class="space-y-2">
          <Label>镜像前缀（可选）</Label>
          <Input v-model="registryForm.registry_prefix" placeholder="your-namespace" />
          <p class="text-xs text-muted-foreground">用于自动生成镜像名称的前缀</p>
        </div>
        <div class="space-y-2">
          <Label>认证信息（可选）</Label>
          <p class="text-xs text-muted-foreground">公开仓库可留空；私有仓库需填写用户名和密码</p>
        </div>
        <div class="space-y-2">
          <Label>账号</Label>
          <Input v-model="registryForm.username" placeholder="用户名（可选）" />
        </div>
        <div class="space-y-2">
          <Label>密码</Label>
          <div class="flex gap-2">
            <Input v-model="registryForm.password" type="password" placeholder="密码（可选）" class="flex-1" />
            <Button
              type="button"
              variant="outline"
              :disabled="testingRegistry === 'current'"
              @click="testCurrentRegistryLogin"
            >
              <AppIcon name="vial" />
              {{ testingRegistry ==="current" ?"测试中…" :"测试" }}
            </Button>
          </div>
          <AlertBanner
            v-if="registryTestResult['current']"
            :message="registryTestResult['current'].message"
            :variant="registryTestResult['current'].success ? 'success' : 'danger'"
          />
          <ul
            v-if="registryTestResult['current']?.suggestions?.length"
            class="list-inside list-disc text-xs text-muted-foreground"
          >
            <li v-for="(s, idx) in registryTestResult['current'].suggestions" :key="idx">{{ s }}</li>
          </ul>
        </div>
        <UiLabel class="flex cursor-pointer items-start gap-2 text-sm">
          <UiCheckbox
            v-model="registryForm.active"
            type="checkbox"
            class="mt-1 h-4 w-4 rounded border-input"
          />
          <span>
            <span class="font-medium text-foreground">设为激活仓库</span>
            <span class="mt-0.5 block text-xs text-muted-foreground">激活的仓库将作为默认推送目标</span>
          </span>
        </UiLabel>
      </form>
      <template #footer>
        <Button variant="outline" type="button" @click="closeRegistryModal">取消</Button>
        <Button
          type="button"
          :disabled="!registryForm.name || !registryForm.registry || savingRegistries"
          @click="saveRegistry"
        >
          <AppIcon  name="save" />
          保存
        </Button>
      </template>
    </FormDialog>

    <ResourceMemberPermissionDialog
      v-model="permissionDialogOpen"
      resource-type="registry"
      :resource-id="permissionTarget?.registry_id || ''"
      :team-id="teamStore.activeTeamId"
      :resource-name="permissionTarget?.name || ''"
    />
  </div>
</template>

<script setup>
import { toastSuccess, toastError, toastInfo, toastApiError } from "@/utils/notify";
import { showConfirm } from "@/composables/useConfirm";

import axios from "axios";
import { onMounted, onUnmounted, ref, watch } from "vue";
import { useTeamStore } from "@/stores/team";
import ResourceMemberPermissionDialog from "@/components/team/ResourceMemberPermissionDialog.vue";

const teamStore = useTeamStore();
const permissionDialogOpen = ref(false);
const permissionTarget = ref(null);

function openResourcePermission(registry) {
  permissionTarget.value = registry;
  permissionDialogOpen.value = true;
}
import PageToolbar from "@/components/ui/PageToolbar.vue";
import EmptyState from "@/components/ui/EmptyState.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";
import { Badge } from "@/components/ui/badge";
import Card from "@/components/ui/card/Card.vue";
import CardHeader from "@/components/ui/card/CardHeader.vue";
import CardTitle from "@/components/ui/card/CardTitle.vue";
import CardContent from "@/components/ui/card/CardContent.vue";

const registries = ref([]);
const loadingRegistries = ref(false);
const creatingDemoRegistry = ref(false);
const savingRegistries = ref(false);
const testingRegistry = ref(null);
const registryTestResult = ref({});
const showRegistryModal = ref(false);
const editingRegistryId = ref(null);
const registryForm = ref({
  name:"",
  registry:"",
  registry_prefix:"",
  username:"",
  password:"",
  active: false,
});

async function loadRegistries() {
  loadingRegistries.value = true;
  try {
    const res = await axios.get("/api/registries");
    registries.value = res.data.registries || [];
  } catch (error) {
    console.error("加载镜像仓库配置失败:", error);
    toastError("加载镜像仓库配置失败");
  } finally {
    loadingRegistries.value = false;
  }
}

async function createDemoPublicRegistry() {
  const teamId = teamStore.activeTeamIdForApi || teamStore.ensureActiveTeam();
  if (!teamId) {
    toastError("请先在顶部选择当前团队");
    return;
  }

  creatingDemoRegistry.value = true;
  try {
    const res = await axios.post("/api/registries/demo-public", null, {
      params: { team_id: teamId },
    });
    await loadRegistries();
    const msg = res.data?.message ||"";
    if (res.data?.created) {
      toastSuccess(msg ||"已创建演示公共仓库");
    } else {
      toastInfo(msg ||"演示仓库已存在，未重复创建");
    }
  } catch (error) {
    console.error("创建演示公共仓库失败:", error);
    toastApiError(error,"创建演示公共仓库失败");
  } finally {
    creatingDemoRegistry.value = false;
  }
}

function showCreateRegistryModal() {
  editingRegistryId.value = null;
  registryForm.value = {
    name:"",
    registry:"docker.io",
    registry_prefix:"",
    username:"",
    password:"",
    active: false,
  };
  registryTestResult.value = {};
  showRegistryModal.value = true;
}

function editRegistry(index) {
  const registry = registries.value[index];
  editingRegistryId.value = registry.registry_id || null;
  registryForm.value = {
    name: registry.name,
    registry: registry.registry,
    registry_prefix: registry.registry_prefix ||"",
    username: registry.username ||"",
    password: registry.has_password ?"******" :"",
    active: registry.active,
  };
  registryTestResult.value = {};
  showRegistryModal.value = true;
}

function closeRegistryModal() {
  showRegistryModal.value = false;
  editingRegistryId.value = null;
  registryForm.value = {
    name:"",
    registry:"",
    registry_prefix:"",
    username:"",
    password:"",
    active: false,
  };
  registryTestResult.value = {};
}

async function saveRegistry() {
  if (!registryForm.value.name || !registryForm.value.registry) {
    toastError("请填写仓库名称和 Registry 地址");
    return;
  }

  const teamId = teamStore.activeTeamIdForApi || teamStore.ensureActiveTeam();
  if (!teamId) {
    toastError("请先在顶部选择当前团队");
    return;
  }

  savingRegistries.value = true;
  try {
    const passwordUnchanged = registryForm.value.password ==="******";
    const payload = {
      name: registryForm.value.name,
      registry: registryForm.value.registry,
      registry_prefix: registryForm.value.registry_prefix ||"",
      username: registryForm.value.username ||"",
      active: registryForm.value.active,
    };
    if (!passwordUnchanged && registryForm.value.password) {
      payload.password = registryForm.value.password;
    } else if (!passwordUnchanged) {
      payload.password ="";
    }

    if (editingRegistryId.value) {
      await axios.put(`/api/registries/${editingRegistryId.value}`, payload);
    } else {
      await axios.post("/api/registries", {
        ...payload,
        team_id: teamId,
      });
    }
    await loadRegistries();
    closeRegistryModal();
  } catch (error) {
    console.error("保存镜像仓库失败:", error);
    toastApiError(error,"保存镜像仓库失败");
  } finally {
    savingRegistries.value = false;
  }
}

async function testCurrentRegistryLogin() {
  if (!registryForm.value.registry) {
    toastError("请先填写 Registry 地址");
    return;
  }
  const username = (registryForm.value.username ||"").trim();
  const password = registryForm.value.password;
  const hasPassword = Boolean(password && password !=="******");
  if ((username && !hasPassword) || (!username && hasPassword)) {
    toastInfo("用户名和密码需同时填写，或均留空（公开仓库）");
    return;
  }
  const withAuth = Boolean(username && hasPassword);

  testingRegistry.value ="current";
  registryTestResult.value["current"] = null;

  try {
    const payload = {
      name: registryForm.value.name ||"",
      registry_id: editingRegistryId.value ||"",
      registry: registryForm.value.registry,
      username: registryForm.value.username ||"",
    };
    if (withAuth) {
      payload.password = registryForm.value.password;
    }
    const teamId = teamStore.activeTeamIdForApi || teamStore.ensureActiveTeam();
    const res = await axios.post("/api/registries/test", payload, {
      params: teamId ? { team_id: teamId } : {},
    });
    registryTestResult.value["current"] = {
      success: res.data.success,
      message: res.data.message,
      details: res.data.details,
      suggestions: res.data.suggestions,
    };
  } catch (error) {
    const errorData = error.response?.data || {};
    registryTestResult.value["current"] = {
      success: false,
      message: errorData.message || errorData.detail ||"测试失败",
      suggestions: errorData.suggestions,
    };
  } finally {
    testingRegistry.value = null;
  }
}

async function removeRegistry(registry) {
  if (!registry?.registry_id) return;
  if (!(await showConfirm({ message: `确定删除镜像仓库「${registry.name}」吗？`, danger: true }))) return;
  try {
    await axios.delete(`/api/registries/${registry.registry_id}`);
    await loadRegistries();
  } catch (error) {
    toastApiError(error,"删除失败");
  }
}

async function testRegistryLogin(index) {
  const registry = registries.value[index];
  if (!registry.registry) {
    toastError("请先填写 Registry 地址");
    return;
  }
  if (registry.username && !registry.has_password) {
    toastError("已填写用户名但未配置密码，请补全或清空用户名");
    return;
  }

  testingRegistry.value = index;
  registryTestResult.value[index] = null;

  try {
    const teamId = teamStore.activeTeamIdForApi || teamStore.ensureActiveTeam();
    const res = await axios.post("/api/registries/test",
      {
        name: registry.name ||"",
        registry_id: registry.registry_id ||"",
        registry: registry.registry,
        username: registry.username ||"",
      },
      { params: teamId ? { team_id: teamId } : {} },
    );
    registryTestResult.value[index] = {
      success: res.data.success,
      message: res.data.message,
      suggestions: res.data.suggestions,
    };
  } catch (error) {
    const errorData = error.response?.data || {};
    registryTestResult.value[index] = {
      success: false,
      message: errorData.message || errorData.detail ||"测试失败",
      suggestions: errorData.suggestions,
    };
  } finally {
    testingRegistry.value = null;
  }
}

function onTeamContextChanged() {
  loadRegistries();
}

watch(
  () => teamStore.activeTeamId,
  (next, prev) => {
    if (next && next !== prev) {
      loadRegistries();
    }
  }
);

onMounted(() => {
  loadRegistries();
  window.addEventListener("team-context-changed", onTeamContextChanged);
});

onUnmounted(() => {
  window.removeEventListener("team-context-changed", onTeamContextChanged);
});
</script>
