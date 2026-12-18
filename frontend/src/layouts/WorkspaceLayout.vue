<template>
  <div class="flex min-h-dvh bg-canvas text-foreground">
    <Sidebar v-model:open="sidebarOpen" :mobile="isMobile" :collapsed="sidebarCollapsed"
      :groups="navigation" :active="sidebarActiveTab" :expanded="expandedGroupIds"
      :version="appVersion" :update="updateStatus.hasUpdate"
      @navigate="goTab" @group="toggleGroup" @version="openVersionModal"/>
    <div class="min-w-0 flex-1">
      <header class="sticky top-0 z-30 flex h-16 items-center gap-1 border-b bg-card/95 px-2 backdrop-blur sm:gap-2 sm:px-5 lg:px-7">
        <Button variant="ghost" size="icon" :aria-label="isMobile?'打开菜单':'展开或收起侧边栏'" @click="toggleSidebar"><PanelLeft/></Button>
        <div class="mx-1 hidden h-5 w-px bg-border sm:block" />
        <div class="flex min-w-0 flex-1 items-center gap-2">
          <span class="hidden shrink-0 text-sm text-muted-foreground lg:inline">{{ sectionTitle }}</span>
          <ChevronRight class="hidden size-3.5 shrink-0 text-muted-foreground/60 lg:block" aria-hidden="true"/>
          <h1 class="truncate text-base font-semibold tracking-tight">{{ pageTitle }}</h1>
        </div>
        <RouterLink :to="helpPath(sidebarActiveTab, route.name, route.query)" target="_blank" rel="noopener"
          aria-label="当前模块帮助" title="当前模块帮助" class="hidden shrink-0 items-center gap-1.5 rounded-md p-2 text-sm sm:flex text-muted-foreground hover:bg-muted hover:text-primary hover:no-underline">
          <BookOpen class="size-4"/><span class="hidden lg:inline">技术支持</span>
        </RouterLink>
        <DropdownMenu v-if="teamStore.memberships.length">
          <template #trigger>
            <Button variant="outline" size="sm" class="max-sm:px-1.5" :disabled="teamSwitching" :title="activeTeamMenuTitle" aria-label="切换团队">
              <UsersRound/><span class="hidden max-w-40 truncate sm:inline">{{ activeTeamDisplayName }}</span><ChevronsUpDown class="hidden sm:block"/>
            </Button>
          </template>
          <DropdownMenuItem v-for="m in teamStore.memberships" :key="m.team.team_id" class="gap-2" :title="teamOptionTitle(m)" @select="selectTeam(m.team.team_id)">
            <Check v-if="m.team.team_id===teamStore.activeTeamId" class="size-4 text-primary"/>
            {{m.team.name}} <span class="ml-auto text-xs text-muted-foreground">{{ teamRoleLabel(m.role) }}</span>
          </DropdownMenuItem>
        </DropdownMenu>
        <RouterLink v-else-if="!authStore.isGlobalAdmin" class="text-sm text-primary" to="/onboarding">加入团队</RouterLink>
        <DropdownMenu>
          <template #trigger>
            <Button variant="ghost" size="sm" class="max-sm:px-1" aria-label="运行任务" :title="'运行任务 '+runningTasksCount"><Activity/>{{ runningTasksCount }}</Button>
          </template>
          <DropdownMenuItem v-if="!runningTasksCount" disabled>暂无运行任务</DropdownMenuItem>
          <DropdownMenuItem v-for="task in runningTasksList.slice(0,10)" :key="task.task_id" class="max-w-72 gap-3" @select="openRunningTask(task)">
            <span class="truncate">{{ task.task_name || task.image || getTaskTypeLabel(task.task_category) }}</span>
            <code class="ml-auto text-xs">{{task.task_id?.slice(0,8)}}</code>
          </DropdownMenuItem>
          <DropdownMenuItem v-if="hasPermission('menu.tasks')" @select="goToRunningTasks">查看任务管理</DropdownMenuItem>
        </DropdownMenu>
        <Button variant="ghost" size="icon" aria-label="消息中心" :title="'消息中心 · ' + unread + ' 条未读'"
          class="relative shrink-0" :class="activeTab === 'messages' && 'bg-primary/10 text-primary'" @click="goTab('messages')">
          <Bell />
          <span v-if="unread" class="absolute -right-1 -top-0.5 rounded-full bg-red-600 px-1 text-[10px] leading-4 text-white">
            {{ unread > 99 ? '99+' : unread }}
          </span>
        </Button>
        <DropdownMenu>
          <template #trigger><Button variant="ghost" size="sm" class="h-10 gap-2 px-1.5 sm:px-2" aria-label="账户菜单">
            <span class="grid size-8 place-items-center rounded-full bg-primary/10 font-semibold text-primary">{{ username.slice(0, 1).toUpperCase() }}</span>
            <span class="hidden max-w-28 truncate md:inline">{{ username }}</span>
            <ChevronDown class="hidden text-muted-foreground md:block"/>
          </Button></template>
          <DropdownMenuItem @select="openUserCenter('password')">用户中心</DropdownMenuItem>
          <DropdownMenuItem @select="openUserCenter('appkeys')">CLI 认证</DropdownMenuItem>
          <DropdownMenuItem class="sm:hidden" @select="router.push(helpPath(sidebarActiveTab, route.name, route.query))">当前模块帮助</DropdownMenuItem>
          <DropdownMenuItem @select="goTab('logs')">操作日志</DropdownMenuItem>
          <DropdownMenuItem class="border-t text-destructive" @select="handleLogout">退出登录</DropdownMenuItem>
        </DropdownMenu>
      </header>
      <main v-if="!signingOut" :key="panelContentKey" class="@container/workspace mx-auto w-full min-w-0 max-w-[106rem] p-3 pb-8 sm:p-5 lg:p-7 lg:pb-10">
        <template v-if="route.meta.resource && permissionsLoaded">
          <ResourceDetailPage v-if="hasPermission(route.meta.resource.permission)" />
          <p v-else role="alert" class="text-sm text-destructive">当前团队无权查看此页面。</p>
        </template>
        <UserCenterPage v-if="activeTab === 'user-center'" :username="username" />
        <DashboardPanel
          v-if="
            activeTab === 'dashboard' && hasPermission('menu.dashboard')"
          @navigate="handleNavigate"
        />
        <StepBuildPanel
          v-if="activeTab === 'step-build' && hasPermission('menu.build')"
        />
        <ExportPanel
          v-if="activeTab === 'export' && hasPermission('menu.export')"
        />
        <ImageMigrationPanel
          v-if="activeTab === 'image-migration' && hasPermission('menu.migration')"
        />
        <TemplatePanel
          v-if="activeTab === 'template' && hasPermission('menu.template')"
        />
        <OperationLogs v-if="activeTab === 'logs'" />
        <DockerManager
          v-if="activeTab === 'docker' && hasPermission('menu.docker')"
        />
        <PipelineCreatePage
          v-if="isPipelineCreateRoute && hasPermission('menu.pipeline')"
        />
        <PipelineConfigPage
          v-if="isPipelineDetailRoute && hasPermission('menu.pipeline')"
        />
        <PipelineHistoryPage
          v-if="isPipelineHistoryRoute && hasPermission('menu.pipeline')"
        />
        <template v-if="activeTab === 'artifacts' && permissionsLoaded">
          <ArtifactLibrary v-if="hasPermission('menu.pipeline') && teamStore.activeTeamIdForApi"
            :key="teamStore.activeTeamIdForApi" :team-id="teamStore.activeTeamIdForApi" />
          <p v-else role="alert">请先选择有流水线访问权限的团队。</p>
        </template>
        <template v-if="activeTab === 'credentials' && permissionsLoaded">
          <PipelineCredentials v-if="hasPermission('menu.pipeline')" :team-id="teamStore.activeTeamIdForApi" />
          <p v-else role="alert" class="text-sm text-destructive">当前团队没有查看流水线凭证的权限。</p>
        </template>
        <PipelinePanel
          v-if="
            activeTab === 'pipeline' &&
            !isPipelinePipelineSubRoute &&
            hasPermission('menu.pipeline')"
        />
        <DataSourcePanel
          v-if="
            activeTab === 'datasource' && hasPermission('menu.datasource')"
        />
        <RegistryPanel
          v-if="activeTab === 'registry' && hasPermission('menu.registry')"
        />
        <template v-if="isBuildTaskRoute && permissionsLoaded">
          <TaskDetails v-if="hasPermission('menu.tasks') || hasPermission('menu.pipeline')"
            :task-id="String(route.params.taskId)" :allow-config="hasPermission('menu.tasks')"
            :allow-pipeline="hasPermission('menu.pipeline')" />
          <p v-else role="alert" class="text-sm text-destructive">当前团队没有查看任务的权限。</p>
        </template>
        <template v-if="isDeployTaskRoute && permissionsLoaded">
          <TaskDetails v-if="hasPermission('menu.tasks')" :task-id="String(route.params.taskId)" deployment allow-config />
          <p v-else role="alert" class="text-sm text-destructive">当前团队没有查看部署任务的权限。</p>
        </template>
        <TaskManager
          v-if="activeTab === 'tasks' && hasPermission('menu.tasks')"
        />
        <ResourcePackagePanel
          v-if="
            activeTab === 'resource-package' &&
            hasPermission('menu.resource-package')"
        />
        <AgentHostManager
          v-if="activeTab === 'host' && hasPermission('menu.host')"
        />
        <DeployTaskManager
          v-if="(activeTab === 'deploy' || (isDeployConfigRoute && permissionsLoaded)) && hasPermission('menu.deploy')"
          :config-id="isDeployConfigRoute ? String(route.params.configId) : ''"
          :allow-history="hasPermission('menu.tasks')"
        />
        <p v-if="isDeployConfigRoute && permissionsLoaded && !hasPermission('menu.deploy')" role="alert" class="text-sm text-destructive">
          当前团队没有查看部署配置的权限。
        </p>
        <UserManagement
          v-if="activeTab === 'users' && hasPermission('menu.users')"
        />
        <TeamManagement
          v-if="activeTab === 'teams' && hasPermission('menu.users')"
        />
        <RoleManagement
          v-if="activeTab === 'roles' && hasPermission('menu.users')"
        />
        <ApiDocsPanel v-if="activeTab === 'api-docs'" />
        <template v-if="activeTab === 'team' && permissionsLoaded">
          <UiTabs v-if="hasPermission('menu.team-requests')" class="mb-4"
            :model-value="route.query.tab === 'requests' ? 'requests' : 'settings'"
            :items="[{ value: 'settings', label: '团队信息' }, { value: 'requests', label: '团队申请' }]"
            @update:model-value="value => router.replace({ path: '/app/team', query: value === 'requests' ? { tab: value } : {} })" />
          <template v-if="route.query.tab === 'requests'">
            <TeamApprovalRequestsPanel v-if="hasPermission('menu.team-requests')" />
            <p v-else role="alert" class="text-sm text-destructive">没有查看团队申请的权限。</p>
          </template>
          <TeamSettings v-else />
        </template>
        <MessageCenter v-if="activeTab === 'messages'" :key="teamStore.activeTeamId"
          :items="messages" :loading="messagesLoading" :error="messagesError" :unread="unread"
          @refresh="refreshMessages" @read="readMessages" />
      </main>
    </div>
      <FormDialog
        v-model="versionDialogOpen"
        title="版本与更新"
        icon="code-branch"
        size="lg"
      >
        <div>
          <div v-if="checkLoading" class="py-6 text-center text-sm text-muted-foreground">
            <AppIcon  name="spinner" class="mr-2" spin />正在检查…
          </div>
          <template v-else>
            <dl class="grid grid-cols-1 gap-2 text-sm sm:grid-cols-[auto_1fr]">
              <dt class="font-medium text-muted-foreground">当前版本</dt>
              <dd>{{ displayCurrentVersion }}</dd>
              <dt class="font-medium text-muted-foreground">Gitee 最新</dt>
              <dd>{{ updateStatus.latestVersion ||"—" }}</dd>
              <template v-if="updateStatus.releaseName">
                <dt class="font-medium text-muted-foreground">Release</dt>
                <dd>{{ updateStatus.releaseName }}</dd>
              </template>
            </dl>
            <div
              v-if="!updateStatus.checkSuccess"
              class="mt-3 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800"
            >
              {{ updateStatus.checkMessage ||"检查更新失败" }}
            </div>
            <div
              v-else-if="updateStatus.hasUpdate"
              class="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
            >
              <strong>发现新版本</strong>，请前往 Gitee Release 拉取镜像或按说明升级。
            </div>
            <div
              v-else-if="updateStatus.latestVersion"
              class="mt-3 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-900"
            >
              已是最新版本。
            </div>
            <div v-if="updateStatus.checkSuccess && updateStatus.releaseBody" class="mt-3">
              <div class="mb-1 text-sm font-semibold text-foreground">发行说明</div>
              <pre
                class="max-h-60 overflow-y-auto whitespace-pre-wrap rounded-md border border-border bg-muted/50 p-3 text-xs text-foreground"
              >{{ updateStatus.releaseBody }}</pre>
            </div>
            <div
              v-else-if="updateStatus.checkSuccess && updateStatus.latestVersion"
              class="mt-3 text-xs text-muted-foreground"
            >
              本 Release 暂无正文，可点击「在 Gitee 查看」。
            </div>
            <div class="mt-3 flex flex-wrap gap-3 text-sm">
              <a
                href="https://gitee.com/numen06/app2docker/releases"
                target="_blank"
                rel="noopener noreferrer"
                class="text-primary hover:underline"
                >全部发行版</a
              >
              <a
                href="https://gitee.com/numen06/app2docker/tree/master/release-notes"
                target="_blank"
                rel="noopener noreferrer"
                class="text-primary hover:underline"
                >仓库内版本说明（release-notes）</a
              >
            </div>
          </template>
        </div>
        <template #footer>
          <UiButton variant="ghost" size="compact"
            type="button"
            class="w-full rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground hover:bg-muted/50 sm:w-auto sm:py-1.5"
            @click="versionDialogOpen = false"
          >
            关闭
          </UiButton>
          <UiButton variant="ghost" size="compact"
            type="button"
            class="w-full rounded-md border border-blue-200 bg-background px-3 py-2 text-sm text-primary hover:bg-primary/5 disabled:opacity-50 sm:w-auto sm:py-1.5"
            :disabled="checkLoading"
            @click="refreshVersionCheck"
          >
            <AppIcon name="sync-alt" />
            重新检查
          </UiButton>
          <UiButton variant="ghost" size="compact"
            type="button"
            class="w-full rounded-md bg-primary px-3 py-2 text-sm font-medium text-white hover:bg-primary/90 disabled:opacity-50 sm:w-auto sm:py-1.5"
            :disabled="checkLoading"
            @click="openReleaseUrl"
          >
            在 Gitee 查看
          </UiButton>
        </template>
      </FormDialog>

      <ToastHost />
      <ConfirmHost />

      <transition name="fade">
        <div
          v-if="updateSnackVisible"
          class="fixed bottom-4 left-4 right-4 z-[2100] max-w-sm rounded-lg border border-border bg-background p-4 shadow-xl sm:left-auto"
          role="status"
        >
          <div class="flex items-start gap-2">
            <AppIcon  name="bell" class="mt-0.5 text-primary" />
            <div class="flex-1 text-sm text-foreground">{{ updateSnackMessage }}</div>
            <UiButton variant="ghost" size="compact"
              type="button"
              class="rounded p-1 text-muted-foreground hover:bg-muted"
              aria-label="关闭"
              @click="dismissUpdateSnack"
            >
              <AppIcon  name="times" />
            </UiButton>
          </div>
        </div>
      </transition>
    </div>
</template>

<script setup>
import { helpPath } from "@/help/catalog";
import { Bell, BookOpen, PanelLeft, Activity, ChevronDown, ChevronRight, UsersRound, Check, ChevronsUpDown } from "lucide-vue-next";
import Button from "@/components/ui/button/Button.vue";
import DropdownMenu from "@/components/ui/dropdown/DropdownMenu.vue";
import DropdownMenuItem from "@/components/ui/dropdown/DropdownMenuItem.vue";
import Sidebar from "@/components/ui/Sidebar.vue";
import { showConfirm } from "@/composables/useConfirm";

import axios from "axios";
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import ToastHost from "@/components/ui/ToastHost.vue";
import ConfirmHost from "@/components/ui/ConfirmHost.vue";
import { useTaskCompletionWatcher } from "@/composables/useTaskCompletionWatcher";
import { useAuthStore } from "@/stores/auth";
import { useTeamStore } from "@/stores/team";
import { getToken, getUsername, logout } from "@/utils/auth";

const UserCenterPage = defineAsyncComponent(() => import("@/pages/UserCenterPage.vue"));
import { clearPermissionsCache, getUserPermissions } from "@/utils/permissions";

const ApiDocsPanel = defineAsyncComponent(() => import("@/components/ApiDocsPanel.vue"));
const DashboardPanel = defineAsyncComponent(() => import("@/components/DashboardPanel.vue"));
const DataSourcePanel = defineAsyncComponent(() => import("@/components/DataSourcePanel.vue"));
const DeployTaskManager = defineAsyncComponent(() => import("@/components/DeployTaskManager.vue"));
const DockerManager = defineAsyncComponent(() => import("@/components/DockerManager.vue"));
const ExportPanel = defineAsyncComponent(() => import("@/components/ExportPanel.vue"));
const ImageMigrationPanel = defineAsyncComponent(() => import("@/components/ImageMigrationPanel.vue"));
const OperationLogs = defineAsyncComponent(() => import("@/components/OperationLogs.vue"));
import { useInbox } from "@/composables/useInbox";
const MessageCenter = defineAsyncComponent(() => import("@/pages/MessageCenter.vue"));
const ArtifactLibrary = defineAsyncComponent(() => import("@/components/ArtifactLibrary.vue"));
const PipelineCredentials = defineAsyncComponent(() => import("@/components/pipeline/PipelineCredentials.vue"));
const PipelinePanel = defineAsyncComponent(() => import("@/components/PipelinePanel.vue"));
const PipelineConfigPage = defineAsyncComponent(() => import("@/pages/PipelineConfigPage.vue"));
const PipelineCreatePage = defineAsyncComponent(() => import("@/pages/PipelineCreatePage.vue"));
const PipelineHistoryPage = defineAsyncComponent(() => import("@/pages/PipelineHistoryPage.vue"));
const RegistryPanel = defineAsyncComponent(() => import("@/components/RegistryPanel.vue"));
const ResourcePackagePanel = defineAsyncComponent(() => import("@/components/ResourcePackagePanel.vue"));
const RoleManagement = defineAsyncComponent(() => import("@/components/RoleManagement.vue"));
const StepBuildPanel = defineAsyncComponent(() => import("@/components/StepBuildPanel.vue"));
const ResourceDetailPage = defineAsyncComponent(() => import("@/pages/ResourceDetailPage.vue"));
const TaskDetails = defineAsyncComponent(() => import("@/components/TaskDetails.vue"));
const TaskManager = defineAsyncComponent(() => import("@/components/TaskManager.vue"));
const TemplatePanel = defineAsyncComponent(() => import("@/components/TemplatePanel.vue"));
const TeamApprovalRequestsPanel = defineAsyncComponent(() => import("@/components/TeamApprovalRequestsPanel.vue"));
const TeamManagement = defineAsyncComponent(() => import("@/components/TeamManagement.vue"));
const TeamSettings = defineAsyncComponent(() => import("@/components/team/TeamSettings.vue"));
const AgentHostManager = defineAsyncComponent(() => import("@/components/AgentHostManager.vue"));
const UserManagement = defineAsyncComponent(() => import("@/components/UserManagement.vue"));

/** 侧边栏二级分组（仪表盘单独「首页」一级入口，其余为分组 + 二级菜单） */
const SIDEBAR_GROUPS = [
  {
    id:"cicd",
    label:"构建与交付",
    icon:"gears",
    children: [
      {
        id:"step-build",
        perm:"menu.build",
        label:"镜像构建",
        icon:"list-ol",
      },
      {
        id:"export",
        perm:"menu.export",
        label:"导出镜像",
        icon:"file-export",
      },
      {
        id:"image-migration",
        perm:"menu.migration",
        label:"镜像迁移",
        icon:"right-left",
      },
      {
        id:"tasks",
        perm:"menu.tasks",
        label:"任务管理",
        icon:"list-check",
      },
      {
        id:"pipeline",
        perm:"menu.pipeline",
        label:"流水线",
        icon:"project-diagram",
      },
      { id: "artifacts", perm: "menu.pipeline", label: "产物管理", icon: "archive" },
      { id: "credentials", perm: "menu.pipeline", label: "流水线凭证", icon: "key" },
    ],
  },
  {
    id:"resources",
    label:"资源与模板",
    icon:"folder-tree",
    children: [
      {
        id:"datasource",
        perm:"menu.datasource",
        label:"数据源",
        icon:"database",
      },
      {
        id:"registry",
        perm:"menu.registry",
        label:"镜像仓库",
        icon:"box",
      },
      {
        id:"template",
        perm:"menu.template",
        label:"模板管理",
        icon:"layer-group",
      },
      {
        id:"resource-package",
        perm:"menu.resource-package",
        label:"资源包",
        icon:"archive",
      },
    ],
  },
  {
    id:"runtime",
    label:"运行与部署",
    icon:"network-wired",
    children: [
      { id:"host", perm:"menu.host", label:"主机管理", icon:"server" },
      {
        id:"docker",
        perm:"menu.docker",
        label:"Docker 管理",
        icon:"docker",
        iconPrefix:"",
      },
      {
        id:"deploy",
        perm:"menu.deploy",
        label:"部署管理",
        icon:"rocket",
      },
    ],
  },
  {
    id:"system",
    label:"系统与安全",
    icon:"shield-halved",
    children: [
      {
        id:"users",
        perm:"menu.users",
        label:"用户管理",
        icon:"users",
      },
      {
        id:"teams",
        perm:"menu.users",
        label:"团队管理",
        icon:"people-group",
      },
      {
        id:"roles",
        perm:"menu.users",
        label:"角色管理",
        icon:"user-shield",
      },
      { id:"logs", perm: null, label:"操作日志", icon:"history" },
      { id:"api-docs", perm: null, label:"接口说明", icon:"book" },
    ],
  },
];

const PAGE_TITLES = {
  "user-center": "用户中心",
  artifacts: "产物管理",
  credentials: "流水线凭证",
  messages: "消息中心",
  dashboard:"仪表盘","step-build":"镜像构建",
  export:"导出镜像","image-migration":"镜像迁移",
  tasks:"任务管理",
  pipeline:"流水线",
  datasource:"数据源",
  registry:"镜像仓库",
  template:"模板管理","resource-package":"资源包",
  host:"主机管理",
  docker:"Docker 管理",
  deploy:"部署管理",
  users:"用户管理",
  teams:"团队管理",
  roles:"角色管理",
  logs:"操作日志","api-docs":"接口说明",
  team:"我的团队",
};

const SIDEBAR_STORAGE_KEY ="app2docker-admin-sidebar-collapsed";

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const teamStore = useTeamStore();

const teamSwitching = ref(false);

const ACTIVE_TAB_STORAGE_KEY ="app2docker-active-tab";

const username = computed(() => authStore.username || getUsername() ||"User");

const isDeployTaskRoute = computed(() => route.name === "deploy-task");
const isDeployConfigRoute = computed(() => route.name === "deploy-config");
const isBuildTaskRoute = computed(() => route.name === "build-task");
const isPipelineCreateRoute = computed(() => route.name ==="pipeline-create");

const isPipelineDetailRoute = computed(() => route.name ==="pipeline-detail");

const isPipelineHistoryRoute = computed(() => route.name ==="pipeline-history");

const isPipelinePipelineSubRoute = computed(
  () =>
    isPipelineCreateRoute.value ||
    isPipelineDetailRoute.value ||
    isPipelineHistoryRoute.value
);

const activeTab = computed(() => {
  if (route.name === "user-center") return "user-center";
  if (route.meta.resource) return "";
  if (isBuildTaskRoute.value || isDeployTaskRoute.value || isDeployConfigRoute.value || isPipelinePipelineSubRoute.value) {
    return"";
  }
  const p = route.params.tab;
  return typeof p ==="string" && p.length ? p :"dashboard";
});

const sidebarActiveTab = computed(() => {
  if (route.name === "request-info") return "team";
  if (route.name === "credential-history") return "credentials";
  if (route.meta.resource) return route.meta.resource.section;
  if (isDeployConfigRoute.value) return "deploy";
  if (isDeployTaskRoute.value) return "tasks";
  if (isBuildTaskRoute.value) return hasPermission("menu.tasks") ? "tasks" : "pipeline";
  if (isPipelinePipelineSubRoute.value) return"pipeline";
  return activeTab.value;
});

// 勿将 activeTeamId 编入 key：403 时拦截器可能短暂清空团队导致整页反复重挂载；切换团队由 team-context-changed 刷新数据
// 流水线子路由的 query.tab 仅作 UI 状态，勿编入 key，否则切换配置 Tab 会 remount 并清空未保存表单
const panelContentKey = computed(() => {
  // 个人页切换标签时仅替换表单，保持账号栏、返回按钮和标签焦点稳定。
  if (route.name === "user-center") return route.path;
  if (
    route.meta.resource || isBuildTaskRoute.value || isDeployTaskRoute.value || isDeployConfigRoute.value ||
    isPipelineDetailRoute.value ||
    isPipelineHistoryRoute.value ||
    isPipelineCreateRoute.value
  ) {
    return [teamStore.activeTeamId, route.path].join("/");
  }
  return [teamStore.activeTeamId, route.fullPath].join("/");
});

const MOBILE_BREAKPOINT = 768;
const isMobile = ref(
  typeof window !=="undefined" ? window.innerWidth < MOBILE_BREAKPOINT : false
);
const sidebarOpen = ref(false);

function updateMobileState() {
  const mobile = window.innerWidth < MOBILE_BREAKPOINT;
  if (isMobile.value && !mobile) {
    sidebarOpen.value = false;
  }
  isMobile.value = mobile;
}

function closeMobileSidebar() {
  if (isMobile.value) {
    sidebarOpen.value = false;
  }
}

function goTab(tabId) {
  closeMobileSidebar();
  if (activeTab.value !== tabId) {
    router.push(`/app/${tabId}`);
  }
}

const runningTasksCount = ref(0);
const runningTasksList = ref([]);
const permissionsLoaded = ref(false);
const userPermissions = ref(new Set());
const globalPermissions = ref(new Set());
const SYSTEM_TABS = new Set(["users","teams","roles"]);
let runningTasksTimer = null;

const sidebarCollapsed = ref(
  typeof localStorage !=="undefined" &&
    localStorage.getItem(SIDEBAR_STORAGE_KEY) ==="1"
);

function toggleSidebar() {
  if (isMobile.value) {
    sidebarOpen.value = !sidebarOpen.value;
    return;
  }
  sidebarCollapsed.value = !sidebarCollapsed.value;
  try {
    localStorage.setItem(
      SIDEBAR_STORAGE_KEY,
      sidebarCollapsed.value ?"1" :"0"
    );
  } catch {
    /* ignore */
  }
}

const visibleSidebarGroups = computed(() =>
  SIDEBAR_GROUPS.map((g) => {
    if (g.id ==="system" && !authStore.isGlobalAdmin) {
      return { ...g, children: [] };
    }
    return {
      ...g,
      children: g.children.filter((c) => {
        if (g.id ==="system") {
          if (c.perm ==="menu.users") {
            return globalPermissions.value.has("menu.users");
          }
          if (!c.perm) return true;
        }
        return !c.perm || hasPermission(c.perm);
      }),
    };
  }).filter((g) => g.children.length > 0)
);


const navigation = computed(() => [
  { id: "home", label: "工作台", icon: "home", children: [
    ...(hasPermission("menu.dashboard") ? [{ id: "dashboard", label: "首页", icon: "home" }] : []),
    { id: "team", label: "我的团队", icon: "users" },
  ] },
  ...visibleSidebarGroups.value,
]);
// 权限刷新只决定哪些菜单可见，保留用户主动收起的分组。
const expandedGroupIds = ref(SIDEBAR_GROUPS.map(group => group.id));

function toggleGroup(groupId) {
  const cur = expandedGroupIds.value;
  const i = cur.indexOf(groupId);
  expandedGroupIds.value =
    i >= 0 ? cur.filter((id) => id !== groupId) : [...cur, groupId];
}

function expandGroupForTab(tab) {
  const g = SIDEBAR_GROUPS.find((grp) =>
    grp.children.some((c) => c.id === tab)
  );
  if (!g) return;
  if (!expandedGroupIds.value.includes(g.id)) {
    expandedGroupIds.value = [...expandedGroupIds.value, g.id];
  }
}

watch(
  sidebarActiveTab,
  (newTab) => {
    try {
      sessionStorage.setItem(ACTIVE_TAB_STORAGE_KEY, newTab);
    } catch {
      /* ignore */
    }
    expandGroupForTab(newTab);
  },
  { immediate: true }
);

const sectionTitle = computed(() =>
  SIDEBAR_GROUPS.find(group => group.children.some(item => item.id === sidebarActiveTab.value))?.label || "工作台"
);

const pageTitle = computed(() => {
  if (route.meta.resource) return route.meta.resource.title;
  if (isDeployConfigRoute.value) return "部署配置详情";
  if (isDeployTaskRoute.value) return "部署任务详情";
  if (isBuildTaskRoute.value) return "构建任务详情";
  if (route.name ==="pipeline-create") return"新建流水线";
  if (route.name ==="pipeline-detail") return"流水线配置";
  if (route.name ==="pipeline-history") return"历史构建";
  return PAGE_TITLES[activeTab.value] ||"App2Docker";
});

const GITEE_REPO_URL ="https://gitee.com/numen06/app2docker";

const appVersion = ref("");
const checkLoading = ref(false);
const versionDialogOpen = ref(false);
const updateSnackVisible = ref(false);
const updateSnackMessage = ref("");
let updateSnackTimer = null;
const signingOut = ref(false);
const taskCompletionWatcher = useTaskCompletionWatcher();
const { messages, messagesLoading, messagesError, unread, refreshMessages, readMessages } =
  useInbox(() => permissionsLoaded.value && !signingOut.value && teamStore.activeTeamIdForApi,
    () => activeTab.value === "messages");
const updateStatus = ref({
  hasUpdate: false,
  latestVersion: null,
  releaseUrl: null,
  releaseName: null,
  releaseBodySummary: null,
  currentVersion: null,
  releaseBody: null,
  checkSuccess: true,
  checkMessage:"",
});

const displayCurrentVersion = computed(() => {
  return updateStatus.value.currentVersion || appVersion.value ||"—";
});

async function loadSystemVersion() {
  try {
    const res = await axios.get("/api/system/version");
    if (res.data?.success && res.data.version) {
      appVersion.value = res.data.version;
    }
  } catch (e) {
    console.error("获取系统版本失败:", e);
  }
}

function dismissUpdateSnack() {
  updateSnackVisible.value = false;
  if (updateSnackTimer) {
    clearTimeout(updateSnackTimer);
    updateSnackTimer = null;
  }
}

function showUpdateToastOnce(resData) {
  const key = `update-notified-${resData.latest_version ||"unknown"}`;
  if (sessionStorage.getItem(key)) return;
  sessionStorage.setItem(key,"1");
  const summary = resData.release_body_summary
    ? `\n${resData.release_body_summary}`
    :"";
  updateSnackMessage.value = `当前 ${resData.current_version ||"-"}，最新 ${resData.latest_version ||"-"}${summary}`;
  updateSnackVisible.value = true;
  if (updateSnackTimer) clearTimeout(updateSnackTimer);
  updateSnackTimer = setTimeout(() => {
    dismissUpdateSnack();
  }, 8000);
}

async function loadUpdateCheck(options = {}) {
  const { showLoading = false, force = false } = options;
  if (showLoading) checkLoading.value = true;
  try {
    const res = await axios.get("/api/system/version/check-update", {
      params: force ? { force: true } : undefined,
    });
    const d = res.data || {};
    updateStatus.value = {
      hasUpdate: !!d.has_update,
      latestVersion: d.latest_version || null,
      releaseUrl: d.release_url || null,
      releaseName: d.release_name || null,
      releaseBodySummary: d.release_body_summary || null,
      currentVersion: d.current_version || null,
      releaseBody: d.release_body || null,
      checkSuccess: !!d.success,
      checkMessage: d.message ||"",
    };
    if (d.success && d.has_update) {
      showUpdateToastOnce(d);
    }
  } catch (e) {
    console.error("检查系统更新失败:", e);
    const detail =
      e?.response?.data?.detail ||
      e?.message ||"网络错误，检查更新失败";
    updateStatus.value = {
      ...updateStatus.value,
      checkSuccess: false,
      checkMessage: typeof detail ==="string" ? detail :"检查更新失败",
    };
  } finally {
    if (showLoading) checkLoading.value = false;
  }
}

function openVersionModal() {
  versionDialogOpen.value = true;
  loadUpdateCheck({ showLoading: true });
}

function refreshVersionCheck() {
  loadUpdateCheck({ showLoading: true, force: true });
}

function openReleaseUrl() {
  const url =
    updateStatus.value.releaseUrl || `${GITEE_REPO_URL}/releases`;
  window.open(url,"_blank","noopener,noreferrer");
}

function hasPermission(permissionCode) {
  if (!permissionsLoaded.value) {
    return true;
  }
  return userPermissions.value.has(permissionCode);
}

async function refreshEffectivePermissions() {
  try {
    const global = await getUserPermissions();
    globalPermissions.value = global;

    const onSystemTab = SYSTEM_TABS.has(sidebarActiveTab.value);
    if (authStore.isGlobalAdmin && onSystemTab) {
      userPermissions.value = new Set(global);
      return;
    }

    if (teamStore.activeTeamId) {
      await teamStore.fetchMenuPermissions(teamStore.activeTeamId);
      const merged = new Set(teamStore.menuPermissions);
      if (!merged.size) {
        for (const p of global) {
          if (p.startsWith("menu.")) merged.add(p);
        }
        if (!global.has("menu.users")) merged.delete("menu.users");
      }
      if (authStore.isGlobalAdmin && global.has("menu.users")) {
        merged.add("menu.users");
      }
      userPermissions.value = merged;
    } else if (authStore.isGlobalAdmin) {
      userPermissions.value = new Set(global);
    } else {
      userPermissions.value = new Set(teamStore.menuPermissions || []);
    }
  } catch (error) {
    console.error("刷新菜单权限失败:", error);
    userPermissions.value = new Set();
  }
}

function handleNavigate(tab, params) {
  goTab(tab);
  if (params && params.status) {
    sessionStorage.setItem("taskStatusFilter", params.status);
  }
}

function teamRoleLabel(role) {
  const map = { owner:"所有者", admin:"管理员", member:"成员" };
  return map[role] || role;
}

const activeMembership = computed(() =>
  teamStore.memberships.find((m) => m.team?.team_id === teamStore.activeTeamId)
);

const activeTeamDisplayName = computed(
  () => activeMembership.value?.team?.name ||"选择团队"
);

const activeTeamMenuTitle = computed(() => {
  const m = activeMembership.value;
  if (!m?.team?.name) return"切换当前团队";
  return `${m.team.name} · ${teamRoleLabel(m.role)}`;
});

function teamOptionTitle(m) {
  return `${m.team?.name ||""} · ${teamRoleLabel(m.role)}`;
}

async function selectTeam(nextId) {
  if (!nextId || nextId === teamStore.activeTeamId) return;
  teamSwitching.value = true;
  try {
    await teamStore.setCurrentTeam(nextId);
    if (route.meta.resource) {
      await router.replace(route.name === "credential-history" ? "/app/credentials" : "/app/" + route.meta.resource.section);
    } else if (isDeployConfigRoute.value || isDeployTaskRoute.value) {
      await router.replace(isDeployConfigRoute.value ? "/app/deploy" : "/app/tasks");
    }
    if (permissionsLoaded.value) {
      await refreshEffectivePermissions();
    }
    window.dispatchEvent(
      new CustomEvent("team-context-changed", { detail: { teamId: nextId } })
    );
  } finally {
    teamSwitching.value = false;
  }
}

function openUserCenter(tab) {
  const target = { name: "user-center", query: tab === "appkeys" ? { tab } : {} };
  if (route.name === "user-center") router.replace(target);
  else router.push(target);
}

function openRunningTask(task) {
  if (task.task_category === "deploy" && task.task_id) {
    router.push({ name: "deploy-task", params: { taskId: task.task_id } });
  } else if (task.task_category === "build" && task.task_id) {
    router.push({ name: "build-task", params: { taskId: task.task_id } });
  } else {
    goToRunningTasks();
  }
}

function goToRunningTasks() {
  handleNavigate("tasks", { status:"running" });
}

async function updateRunningTasksCount() {
  if (!getToken()) return;
  const teamId = teamStore.activeTeamIdForApi;
  if (!teamId) {
    runningTasksCount.value = 0;
    runningTasksList.value = [];
    return;
  }
  try {
    const res = await axios.get("/api/tasks/running", {
      params: { team_id: teamId },
    });
    const tasks = (res.data.tasks || [])
      .filter((t) => t.status ==="running" || t.status ==="pending")
      .sort((a, b) => {
        const timeA = new Date(a.created_at || 0).getTime();
        const timeB = new Date(b.created_at || 0).getTime();
        return timeB - timeA;
      });
    runningTasksCount.value = tasks.length;
    runningTasksList.value = tasks;
  } catch (error) {
    console.error("获取运行任务数量失败:", error);
  }
}

let globalTaskCreatedDebounce = null;

function handleGlobalTaskCreated() {
  if (globalTaskCreatedDebounce) clearTimeout(globalTaskCreatedDebounce);
  globalTaskCreatedDebounce = setTimeout(() => {
    globalTaskCreatedDebounce = null;
    updateRunningTasksCount();
  }, 400);
}

function getTaskTypeLabel(type) {
  const map = {
    build:"构建",
    export:"导出",
    deploy:"部署",
  };
  return map[type] || type;
}

function getTaskTypeBadge(type) {
  const map = {
    build:"bg-primary",
    export:"bg-cyan-600",
    deploy:"bg-emerald-600",
  };
  return map[type] ||"bg-slate-500";
}

function startRunningTasksTimer() {
  if (runningTasksTimer) {
    clearInterval(runningTasksTimer);
  }
  updateRunningTasksCount();
  runningTasksTimer = setInterval(() => {
    updateRunningTasksCount();
  }, 10000);
}

function stopRunningTasksTimer() {
  if (runningTasksTimer) {
    clearInterval(runningTasksTimer);
    runningTasksTimer = null;
  }
}

async function handleLogout() {
  if (!(await showConfirm({ message:"确定要退出登录吗？", danger: true }))) return;
  // Unmount panels before clearing the team, so their mount hooks cannot refetch after logout.
  signingOut.value = true;
  taskCompletionWatcher.stop();
  stopRunningTasksTimer();
  await logout();
  authStore.clearSession();
  teamStore.reset();
  permissionsLoaded.value = false;
  userPermissions.value = new Set();
  globalPermissions.value = new Set();
  clearPermissionsCache();
  runningTasksCount.value = 0;
  runningTasksList.value = [];
  dismissUpdateSnack();
  await router.replace("/login");
}


watch(
  () => teamStore.activeTeamId,
  async () => {
    if (!permissionsLoaded.value) return;
    await refreshEffectivePermissions();
  }
);

watch(activeTab, async () => {
  if (!permissionsLoaded.value) return;
  await refreshEffectivePermissions();
});

let unmounted = false;
onMounted(async () => {
  window.addEventListener("navigate", handleNavigateEvent);
  window.addEventListener("taskCreated", handleGlobalTaskCreated);
  window.addEventListener("resize", updateMobileState);
  updateMobileState();
  authStore.syncUsernameFromStorage();
  authStore.applyAxiosAuthHeader();

  try {
    await authStore.fetchMe().catch(() => {});
    await teamStore.fetchTeams().catch(() => {});
    const qTeam = route.query.team_id;
    if (typeof qTeam ==="string" && qTeam) {
      const ok = teamStore.memberships.some((m) => m.team?.team_id === qTeam);
      if (ok) await teamStore.setCurrentTeam(qTeam);
    }
    await refreshEffectivePermissions();
  } catch (error) {
    console.error("获取用户权限失败:", error);
    userPermissions.value = new Set();
  } finally {
    permissionsLoaded.value = true;
  }

  if (unmounted || signingOut.value) return;
  startRunningTasksTimer();
  taskCompletionWatcher.start();

  await loadSystemVersion();
  if (!unmounted && !signingOut.value) await loadUpdateCheck();
});

function handleNavigateEvent(e) {
  if (e.detail && e.detail.tab) {
    goTab(e.detail.tab);
  }
}

onUnmounted(() => {
  unmounted = true;
  clearTimeout(globalTaskCreatedDebounce);
  taskCompletionWatcher.stop();
  stopRunningTasksTimer();
  dismissUpdateSnack();
  window.removeEventListener("navigate", handleNavigateEvent);
  window.removeEventListener("taskCreated", handleGlobalTaskCreated);
  window.removeEventListener("resize", updateMobileState);
});

</script>
