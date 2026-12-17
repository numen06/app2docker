<template>
  <div class="min-h-[400px]">
    <PageToolbar :title="dashboardTitle" icon="chart-line">
      <template #actions>
        <Button variant="outline" size="sm" :disabled="loading" @click="loadDashboard(true)">
          <AppIcon name="sync-alt" :spin="loading"/>刷新
        </Button>
      </template>
    </PageToolbar>

    <div v-if="loading && !stats" class="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
      <AppIcon  name="spinner" spin />
      加载中…
    </div>

    <template v-else>
      <div class="mb-5 grid grid-cols-2 gap-3 sm:gap-4 @min-[42rem]/workspace:grid-cols-3">
        <StatCard title="任务总数" :value="stats?.totalTasks" icon="tasks" accent="blue">
          <template #footer>
            <div class="grid grid-cols-2 gap-1 text-center text-xs sm:text-sm">
              <div>
                <p class="text-muted-foreground">运行中</p>
                <p class="font-semibold text-amber-600">{{ stats?.runningTasks || 0 }}</p>
              </div>
              <div>
                <p class="text-muted-foreground">已完成</p>
                <p class="font-semibold text-green-600">{{ stats?.completedTasks || 0 }}</p>
              </div>
            </div>
          </template>
        </StatCard>

        <StatCard title="流水线总数" :value="stats?.pipelines" icon="project-diagram" accent="sky">
          <template #footer>
            <div class="grid grid-cols-2 gap-1 text-center text-xs sm:text-sm">
              <div>
                <p class="text-muted-foreground">已启用</p>
                <p class="font-semibold text-green-600">{{ stats?.enabledPipelines || 0 }}</p>
              </div>
              <div>
                <p class="text-muted-foreground">已禁用</p>
                <p class="font-semibold text-muted-foreground">{{ stats?.disabledPipelines || 0 }}</p>
              </div>
            </div>
          </template>
        </StatCard>

        <StatCard class="col-span-2 @min-[42rem]/workspace:col-span-1"
          title="存储使用"
          :value="formatStorage(stats?.totalStorage || 0)"
          icon="hdd"
          accent="blue"
        >
          <template #footer>
            <div class="space-y-1 text-sm">
              <div class="flex justify-between gap-2">
                <span class="text-muted-foreground">构建目录</span>
                <span class="font-medium text-foreground">{{ formatStorage(stats?.buildStorage || 0) }}</span>
              </div>
              <div class="flex justify-between gap-2">
                <span class="text-muted-foreground">导出目录</span>
                <span class="font-medium text-foreground">{{ formatStorage(stats?.exportStorage || 0) }}</span>
              </div>
            </div>
          </template>
        </StatCard>
      </div>

      <section class="panel mb-5 px-4 py-5 sm:px-5" aria-labelledby="resource-summary">
        <h3 id="resource-summary" class="mb-4 font-semibold">团队资源</h3>
        <dl class="grid grid-cols-2 gap-4 @min-[34rem]/workspace:grid-cols-3 @min-[52rem]/workspace:grid-cols-5">
          <div v-for="resource in resources" :key="resource.key" class="relative min-w-0 pl-12">
            <dt class="text-sm text-muted-foreground">
              <span class="toolbar-icon absolute left-0 top-1/2 -translate-y-1/2"><AppIcon :name="resource.icon"/></span>
              {{ resource.label }}
            </dt>
            <dd class="text-xl font-semibold tabular-nums">{{ stats?.[resource.key] ?? 0 }}</dd>
          </div>
        </dl>
      </section>

      <Card>
        <CardHeader class="border-b border-border pb-3">
          <CardTitle class="flex items-center gap-2 text-base">
            <AppIcon  name="info-circle" class="text-sky-600" />
            系统信息
          </CardTitle>
        </CardHeader>
        <CardContent class="p-4">
          <div v-if="systemInfo" class="space-y-4 text-sm">
            <div class="grid grid-cols-1 gap-3 @min-[34rem]/workspace:grid-cols-2 @min-[62rem]/workspace:grid-cols-4">
              <InfoBlock title="Docker 状态" icon="docker" icon-class="text-sky-600">
                <Badge :variant="systemInfo.connected ? 'success' : 'danger'">
                  {{ systemInfo.connected ?"已连接" :"未连接" }}
                </Badge>
                <div v-if="systemInfo.builder_type" class="mt-2 space-y-1 text-muted-foreground">
                  <p>
                    类型:
                    <span class="font-medium text-foreground">{{
                      systemInfo.builder_type ==="local"
                        ?"本地"
                        : systemInfo.builder_type ==="remote"
                          ?"远程"
                          :"模拟"
                    }}</span>
                  </p>
                  <p v-if="systemInfo.remote_host">
                    地址: <span class="font-medium">{{ systemInfo.remote_host }}</span>
                  </p>
                </div>
                <p
                  v-if="systemInfo.connection_error"
                  class="mt-2 rounded-md border border-red-200 bg-red-50 px-2 py-1 text-xs text-red-700"
                >
                  <AppIcon  name="exclamation-triangle" /> {{ systemInfo.connection_error }}
                </p>
              </InfoBlock>

              <InfoBlock title="版本信息" icon="code-branch" icon-class="text-primary">
                <p v-if="!systemInfo.version && !systemInfo.api_version && !systemInfo.runtime && !systemInfo.buildx_available" class="text-muted-foreground">暂无版本信息</p>
                <div class="space-y-1 text-muted-foreground">
                  <p v-if="systemInfo.version">
                    Docker: <span class="font-medium text-foreground">{{ systemInfo.version }}</span>
                  </p>
                  <p v-if="systemInfo.api_version">
                    API: <span class="font-medium text-foreground">{{ systemInfo.api_version }}</span>
                  </p>
                  <p v-if="systemInfo.runtime">
                    运行时: <span class="font-medium text-foreground">{{ systemInfo.runtime }}</span>
                  </p>
                  <p v-if="systemInfo.buildx_available" class="flex flex-wrap items-center gap-1">
                    <Badge variant="success">Buildx 可用</Badge>
                    <span v-if="systemInfo.buildx_version" class="text-xs text-muted-foreground">
                      v{{ systemInfo.buildx_version }}
                    </span>
                  </p>
                </div>
              </InfoBlock>

              <InfoBlock title="系统资源" icon="server" icon-class="text-green-600">
                <p v-if="!systemInfo.ncpu && !systemInfo.mem_total && !systemInfo.os_type && !systemInfo.arch" class="text-muted-foreground">暂无资源信息</p>
                <div class="space-y-1 text-muted-foreground">
                  <p v-if="systemInfo.ncpu">
                    CPU: <span class="font-medium text-foreground">{{ systemInfo.ncpu }} 核</span>
                  </p>
                  <p v-if="systemInfo.mem_total">
                    内存:
                    <span class="font-medium text-foreground">{{ formatStorage(systemInfo.mem_total) }}</span>
                  </p>
                  <p v-if="systemInfo.os_type">
                    系统: <span class="font-medium text-foreground">{{ systemInfo.os_type }}</span>
                  </p>
                  <p v-if="systemInfo.arch">
                    架构: <span class="font-medium text-foreground">{{ systemInfo.arch }}</span>
                  </p>
                </div>
              </InfoBlock>

              <InfoBlock title="资源统计" icon="cubes" icon-class="text-amber-600">
                <div class="space-y-1 text-muted-foreground">
                  <p v-if="systemInfo.images_count !== undefined">
                    镜像:
                    <span class="font-medium text-foreground">{{ systemInfo.images_count }}</span>
                    <span v-if="systemInfo.images_size > 0" class="text-xs text-muted-foreground">
                      ({{ formatStorage(systemInfo.images_size) }})
                    </span>
                  </p>
                  <p v-if="systemInfo.containers_total !== undefined">
                    容器:
                    <span class="font-medium text-foreground">{{ systemInfo.containers_total }}</span>
                    <span v-if="systemInfo.containers_running !== undefined" class="text-green-600">
                      (运行: {{ systemInfo.containers_running }})
                    </span>
                  </p>
                  <p v-if="systemInfo.volumes_count !== undefined">
                    数据卷:
                    <span class="font-medium text-foreground">{{ systemInfo.volumes_count }}</span>
                  </p>
                  <p v-if="systemInfo.networks_count !== undefined">
                    网络:
                    <span class="font-medium text-foreground">{{ systemInfo.networks_count }}</span>
                  </p>
                </div>
              </InfoBlock>
            </div>

            <div
              v-if="systemInfo.storage_driver || systemInfo.docker_root || systemInfo.kernel_version"
              class="panel-inset"
            >
              <h4 class="mb-2 flex items-center gap-2 font-medium text-foreground">
                <AppIcon  name="cog" class="text-muted-foreground" />
                系统配置
              </h4>
              <div class="grid grid-cols-1 gap-2 text-muted-foreground md:grid-cols-3">
                <p v-if="systemInfo.storage_driver">
                  存储驱动:
                  <span class="font-medium text-foreground">{{ systemInfo.storage_driver }}</span>
                </p>
                <p v-if="systemInfo.docker_root" class="break-all">
                  Docker 根目录:
                  <span class="font-mono text-xs font-medium text-foreground">{{ systemInfo.docker_root }}</span>
                </p>
                <p v-if="systemInfo.kernel_version">
                  内核版本:
                  <span class="font-medium text-foreground">{{ systemInfo.kernel_version }}</span>
                </p>
              </div>
            </div>
          </div>
          <div v-else class="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
            <AppIcon  name="spinner" spin />
            加载系统信息中…
          </div>
        </CardContent>
      </Card>
    </template>
  </div>
</template>

<script setup>
import { toastSuccess, toastError, toastInfo, toastApiError } from "@/utils/notify";

import axios from "axios";
import { computed, onMounted, ref } from "vue";
import { useTeamStore } from "@/stores/team";
import Button from "@/components/ui/button/Button.vue";
import Card from "@/components/ui/card/Card.vue";
import CardHeader from "@/components/ui/card/CardHeader.vue";
import CardTitle from "@/components/ui/card/CardTitle.vue";
import CardContent from "@/components/ui/card/CardContent.vue";
import PageToolbar from "@/components/ui/PageToolbar.vue";
import StatCard from "@/components/ui/StatCard.vue";
import { Badge } from "@/components/ui/badge";
import InfoBlock from "@/components/ui/InfoBlock.vue";

defineEmits(["navigate"]);

const teamStore = useTeamStore();
const resources = [
  { key: "datasources", label: "数据源", icon: "database" },
  { key: "registries", label: "镜像仓库", icon: "box" },
  { key: "templates", label: "模板", icon: "layer-group" },
  { key: "resourcePackages", label: "资源包", icon: "archive" },
  { key: "hosts", label: "主机", icon: "server" },
];
const dashboardTitle = computed(() => {
  const name = teamStore.activeTeam?.name;
  return name ? `${name} · 团队仪表盘` :"系统仪表盘";
});

const loading = ref(false);
const stats = ref(null);
const systemInfo = ref(null);

const defaultStats = () => ({
  totalTasks: 0,
  runningTasks: 0,
  completedTasks: 0,
  pipelines: 0,
  enabledPipelines: 0,
  disabledPipelines: 0,
  datasources: 0,
  registries: 0,
  templates: 0,
  resourcePackages: 0,
  hosts: 0,
  buildStorage: 0,
  exportStorage: 0,
  totalStorage: 0,
});

async function loadDashboard(force = false) {
  loading.value = true;
  try {
    const [dashboardRes, dockerInfoRes] = await Promise.all([
      axios.get("/api/dashboard/stats", { params: { force_refresh: force } }),
      axios.get("/api/docker/info").catch(() => ({ data: null })),
    ]);

    if (dashboardRes.data?.success) {
      stats.value = dashboardRes.data.stats;
    } else {
      stats.value = defaultStats();
    }

    systemInfo.value = dockerInfoRes?.data || null;
  } catch (error) {
    console.error("加载仪表盘数据失败:", error);
    toastError("加载仪表盘数据失败:" + (error.response?.data?.detail || error.message));
    stats.value = defaultStats();
  } finally {
    loading.value = false;
  }
}

function formatStorage(bytes) {
  if (!bytes || bytes === 0) return"0 B";
  const units = ["B","KB","MB","GB","TB"];
  let size = bytes;
  let unitIndex = 0;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex++;
  }
  return `${size.toFixed(2)} ${units[unitIndex]}`;
}

onMounted(() => {
  loadDashboard();
});
</script>
