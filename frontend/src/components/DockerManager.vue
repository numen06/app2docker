<template>
  <div class="docker-manager">
    <!-- Docker 服务信息区域 -->
    <div class="rounded-lg border border-border bg-background shadow-sm mb-3">
      <div
        class="border-b border-border bg-muted/50 px-4 py-3 bg-primary text-primary-foreground flex justify-between items-center py-2"
      >
        <div>
          <AppIcon  name="server" />
          <strong class="ms-1">Docker 服务信息</strong>
          <small
            v-if="dockerInfo && dockerInfo.cached_at"
            class="ms-3 opacity-75"
          >
            <AppIcon  name="clock" />
            缓存时间: {{ formatTime(dockerInfo.cached_at) }}
            <span v-if="dockerInfo.cache_age_minutes" class="ms-1">
              ({{ dockerInfo.cache_age_minutes }}分钟前)
            </span>
          </small>
        </div>
        <div class="flex gap-2">
          <UiButton variant="ghost" size="compact"
            class="inline-flex min-h-10 items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium transition hover:bg-muted/50 disabled:pointer-events-none disabled:opacity-50 min-h-9 py-1.5 text-xs border border-border bg-background text-foreground"
            @click="refreshDockerInfo(false)"
            :disabled="loadingInfo"
            title="刷新（使用缓存）"
          >
            <AppIcon name="sync-alt" />
          </UiButton>
          <UiButton variant="ghost" size="compact"
            class="inline-flex min-h-10 items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium transition hover:bg-muted/50 disabled:pointer-events-none disabled:opacity-50 min-h-9 py-1.5 text-xs border border-amber-400 bg-amber-400 text-foreground hover:bg-amber-500"
            @click="forceRefreshDockerInfo()"
            :disabled="loadingInfo"
            title="强制刷新（重新获取）"
          >
            <AppIcon  v-if="loadingInfo" name="sync-alt" spin />
            <AppIcon  v-else name="redo" />
            <span class="ms-1 hidden md:inline">强制刷新</span>
          </UiButton>
        </div>
      </div>
      <div class="p-4 py-2">
        <div v-if="loadingInfo" class="text-center py-3">
          <AppIcon name="spinner" spin />
          <span class="ms-2">正在获取 Docker 信息...</span>
        </div>

        <div v-else-if="dockerInfo" class="grid grid-cols-1 gap-3 md:grid-cols-12 gap-2">
          <!-- 第一行：基本信息 -->
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">连接状态</div>
              <div class="info-value">
                <span
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium"
                  :class="dockerInfo.connected ? 'bg-green-600 text-white' : 'bg-red-600 text-white'"
                >
                  {{ dockerInfo.connected ?"已连接" :"未连接" }}
                </span>
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">Docker 版本</div>
              <div class="info-value">{{ dockerInfo.version ||"-" }}</div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">API 版本</div>
              <div class="info-value">{{ dockerInfo.api_version ||"-" }}</div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">构建器类型</div>
              <div class="info-value">
                <span
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium"
                  :class="getBuilderBadgeClass(dockerInfo.builder_type)"
                >
                  {{ getBuilderLabel(dockerInfo.builder_type) }}
                </span>
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">Buildx 支持</div>
              <div class="info-value">
                <span
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium"
                  :class="dockerInfo.buildx_available ? 'bg-green-600 text-white' : 'bg-amber-400 text-foreground'"
                >
                  {{ dockerInfo.buildx_available ?"✓ 支持" :"✗ 不支持" }}
                </span>
                <small
                  v-if="dockerInfo.buildx_version"
                  class="block text-muted-foreground mt-1"
                >
                  {{ dockerInfo.buildx_version }}
                </small>
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2" v-if="dockerInfo.remote_host">
            <div class="info-item">
              <div class="info-label">远程主机</div>
              <div class="info-value text-sm">{{ dockerInfo.remote_host }}</div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">操作系统</div>
              <div class="info-value">
                {{ dockerInfo.os_type ||"-" }} {{ dockerInfo.arch ||"" }}
              </div>
            </div>
          </div>

          <!-- 第二行：资源统计 -->
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">镜像数量</div>
              <div class="info-value">{{ dockerInfo.images_count || 0 }}</div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">容器(运行/总)</div>
              <div class="info-value">
                <span class="text-green-600">{{
                  dockerInfo.containers_running || 0
                }}</span>
                / {{ dockerInfo.containers_total || 0 }}
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">存储驱动</div>
              <div class="info-value">
                {{ dockerInfo.storage_driver ||"-" }}
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">数据根目录</div>
              <div
                class="info-value text-sm truncate"
                :title="dockerInfo.docker_root"
              >
                {{ dockerInfo.docker_root ||"-" }}
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">已停止容器</div>
              <div class="info-value">
                {{ dockerInfo.containers_stopped ?? "—" }}
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">已暂停容器</div>
              <div class="info-value">
                {{ dockerInfo.containers_paused ?? "—" }}
              </div>
            </div>
          </div>

          <!-- 第三行：系统信息 -->
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">CPU 核心</div>
              <div class="info-value">{{ dockerInfo.ncpu ||"-" }}</div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">总内存</div>
              <div class="info-value">
                {{ formatBytes(dockerInfo.mem_total) }}
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">内核版本</div>
              <div class="info-value text-sm">
                {{ dockerInfo.kernel_version ||"-" }}
              </div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">运行时</div>
              <div class="info-value">{{ dockerInfo.runtime ||"-" }}</div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">数据卷数量</div>
              <div class="info-value">{{ dockerInfo.volumes_count || 0 }}</div>
            </div>
          </div>
          <div class="col-span-6 md:col-span-2">
            <div class="info-item">
              <div class="info-label">网络数量</div>
              <div class="info-value">{{ dockerInfo.networks_count || 0 }}</div>
            </div>
          </div>
        </div>

        <div v-else class="rounded-md border px-3 py-2 text-sm border-amber-200 bg-amber-50 text-amber-900 mb-0">
          <AppIcon  name="exclamation-triangle" />
          无法获取 Docker 信息，请检查服务状态
        </div>

        <!-- 编译方式限制说明 -->
        <div v-if="dockerInfo" class="rounded-md border px-3 py-2 text-sm border-sky-200 bg-sky-50 text-sky-900 px-2 py-1 text-xs mb-0 mt-2">
          <div class="flex items-start">
            <AppIcon  name="info-circle" class="me-2 mt-1" />
            <div class="flex-1">
              <strong>编译方式说明：</strong>
              <ul class="mb-0 mt-1 text-sm">
                <li>
                  <strong>容器内编译（本地 Docker）：</strong>
                  通过挂载的 docker.sock 连接本地
                  Docker，仅支持简单的编译任务，适用于基础项目构建
                </li>
                <li>
                  <strong>远程 Docker：</strong>
                  通过 TCP 或 TLS 连接远程 Docker 服务器进行构建。 TCP
                  模式（默认端口 2375）为明文传输，TLS 模式（默认端口
                  2376）为加密传输。
                  支持完整的编译功能，适用于复杂项目构建和生产环境
                </li>
              </ul>
              <div
                v-if="dockerInfo.builder_type === 'local'"
                class="mt-2 text-sm text-muted-foreground"
              >
                <AppIcon  name="check-circle" class="text-green-600" />
                当前模式：<strong>容器内编译（本地 Docker）</strong>
                <span v-if="dockerInfo.buildx_available" class="ms-2">
                  <AppIcon  name="check" class="text-green-600" /> Buildx:
                  {{ dockerInfo.buildx_version }}
                </span>
                <span v-else class="ms-2">
                  <AppIcon  name="exclamation-triangle" class="text-amber-600" />
                  Buildx 不可用
                </span>
              </div>
              <div
                v-else-if="
                  dockerInfo.builder_type === 'remote' && dockerInfo.remote_host"
                class="mt-2 text-sm text-muted-foreground"
              >
                <AppIcon  name="check-circle" class="text-green-600" />
                当前模式：<strong>{{ getCurrentBuildMode() }}</strong> ({{
                  dockerInfo.remote_host
                }})
                <span v-if="dockerInfo.buildx_available" class="ms-2">
                  <AppIcon  name="check" class="text-green-600" /> Buildx:
                  {{ dockerInfo.buildx_version }}
                </span>
                <span v-else class="ms-2">
                  <AppIcon  name="exclamation-triangle" class="text-amber-600" />
                  Buildx 不可用
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 容器和镜像 Tab 管理 -->
    <div class="rounded-lg border border-border bg-background shadow-sm">
      <div class="border-b border-border bg-muted/50 px-4 py-3 bg-background py-0">
        <UiTabs class="mb-4" v-model="activeTab" :items="[
        { value: 'containers', label: '容器管理', icon: 'cubes', count: containerLastSync ? containerTotal : undefined },
        { value: 'images', label: '镜像管理', icon: 'images', count: imageLastSync ? imageTotal : undefined }
      ]" />
      </div>

      <!-- 容器 Tab -->
      <div v-show="activeTab === 'containers'" class="p-4 p-0">
        <!-- 搜索和操作栏 -->
        <div
          class="flex flex-col gap-2 border-b border-border bg-slate-50/70 p-3 lg:flex-row lg:items-center lg:justify-between"
        >
          <div class="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-center">
            <div class="relative w-full sm:max-w-xs">
              <AppIcon name="search" class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <UiInput
                type="text"
                class="h-9 w-full rounded-md border border-border bg-background py-1 pl-9 pr-3 text-sm text-foreground shadow-sm placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
                v-model="containerSearch"
                placeholder="搜索容器名称/镜像..."
              />
            </div>
            <UiNativeSelect
              class="h-9 w-full rounded-md border border-border bg-background px-3 py-1 text-sm text-foreground shadow-sm focus:outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
              v-model="containerStatusFilter"
            >
              <option value="">全部状态</option>
              <option value="running">运行中</option>
              <option value="exited">已停止</option>
              <option value="paused">已暂停</option>
            </UiNativeSelect>
            <small v-if="containerLastSync" class="whitespace-nowrap text-muted-foreground">
              <AppIcon  name="clock" /> {{ formatTime(containerLastSync) }}
            </small>
          </div>
          <div class="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              @click="pruneContainers"
              :disabled="loadingContainers"
              title="清理已停止的容器"
            >
              <AppIcon  name="broom" /> 清理
            </Button>
            <Button
              size="sm"
              aria-label="刷新容器列表"
              @click="loadContainers(true)"
              :disabled="loadingContainers"
            >
              <AppIcon
               name="sync-alt" />
            </Button>
          </div>
        </div>

        <div v-if="loadingContainers" class="text-center py-4">
          <AppIcon name="spinner" spin />
          <span class="ms-2">正在读取容器列表<span v-if="containerWait"> · 已等待 {{ containerWait }} 秒</span></span>
        </div>

        <AlertBanner v-else-if="containerError" :message="containerError" />
        <div
          v-else-if="containers.length === 0"
          class="text-center text-muted-foreground py-4"
        >
          <AppIcon  name="cube" />
          {{
            containerSearch || containerStatusFilter
              ?"未找到匹配的容器"
              :"暂无容器"
          }}
        </div>

        <Table v-else min-width-class="min-w-[48rem]">
          <TableHeader>
            <TableRow>
              <TableHead>容器名称</TableHead>
              <TableHead>镜像</TableHead>
              <TableHead>状态</TableHead>
              <TableHead>端口</TableHead>
              <TableHead>创建时间</TableHead>
              <TableHead class="text-end">操作</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow v-for="c in containers" :key="c.id">
              <TableCell>
                <code class="text-sm text-foreground">{{ c.name }}</code>
              </TableCell>
              <TableCell class="max-w-xs">
                <div class="truncate text-sm text-muted-foreground" :title="c.image">
                  {{ c.image }}
                </div>
              </TableCell>
              <TableCell>
                <Badge :variant="getStatusBadgeVariant(c.state)">{{ c.status }}</Badge>
              </TableCell>
              <TableCell class="text-sm text-muted-foreground">{{ c.ports ||"-" }}</TableCell>
              <TableCell class="whitespace-nowrap text-sm text-muted-foreground">{{ formatTime(c.created) }}</TableCell>
              <TableCell class="text-end">
                <div class="flex flex-wrap justify-end gap-1">
                  <Button v-if="c.state !== 'running'" variant="outline" size="sm" class="text-green-700" @click="startContainer(c)" title="启动">
                    <AppIcon name="play" />
                  </Button>
                  <Button v-if="c.state === 'running'" variant="outline" size="sm" class="text-amber-800" @click="stopContainer(c, false)" title="停止">
                    <AppIcon name="stop" />
                  </Button>
                  <Button v-if="c.state === 'running'" variant="outline" size="sm" class="text-red-700" @click="stopContainer(c, true)" title="强制停止">
                    <AppIcon name="power-off" />
                  </Button>
                  <Button v-if="c.state === 'running'" variant="outline" size="sm" class="text-sky-700" @click="restartContainer(c)" title="重启">
                    <AppIcon name="redo" />
                  </Button>
                  <Button variant="outline" size="sm" class="text-red-700" @click="removeContainer(c)" title="删除">
                    <AppIcon name="trash" />
                  </Button>
                </div>
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
        <!-- 容器分页 -->
        <PaginationBar
          v-if="containerTotalPages > 1"
          :page="containerPage"
          class="border-t border-border px-3 pb-3"
          :page-size="containerPageSize"
          :total="containerTotal"
          :total-pages="containerTotalPages"
          @update:page="changeContainerPage"
        />
      </div>

      <!-- 镜像 Tab -->
      <div v-show="activeTab === 'images'" class="p-4 p-0">
        <!-- 搜索和操作栏 -->
        <div
          class="flex flex-col gap-2 border-b border-border bg-slate-50/70 p-3 lg:flex-row lg:items-center lg:justify-between"
        >
          <div class="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-center">
            <UiNativeSelect v-model="imageScope" aria-label="镜像范围" class="h-9 w-auto">
              <option value="running">运行中容器引用</option>
              <option value="repository">按仓库查询</option>
              <option value="all">全部镜像</option>
            </UiNativeSelect>
            <div class="relative w-full sm:max-w-xs">
              <AppIcon name="search" class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <UiInput
                type="text"
                class="h-9 w-full rounded-md border border-border bg-background py-1 pl-9 pr-3 text-sm text-foreground shadow-sm placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
                v-model="imageSearch"
                :placeholder="imageScope === 'repository' ? '完整仓库名，不含标签' : '搜索镜像名称或标签'"
                @keydown.enter.prevent="filterImages"
              />
            </div>
            <Button v-if="imageScope === 'repository'" size="sm" @click="filterImages" :disabled="!imageSearch.trim()">查询</Button>
            <UiNativeSelect
              class="h-9 w-full rounded-md border border-border bg-background px-3 py-1 text-sm text-foreground shadow-sm focus:outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
              v-model="imageTagFilter"
            >
              <option value="">全部标签</option>
              <option value="latest">latest</option>
              <option value="none">&lt;none&gt;</option>
            </UiNativeSelect>
            <small v-if="imageLastSync" class="whitespace-nowrap text-muted-foreground">
              <AppIcon  name="clock" /> {{ formatTime(imageLastSync) }}
            </small>
          </div>
          <div class="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              v-if="imageScope === 'all'"
              @click="pruneImages"
              :disabled="loadingImages || imageStale || !!imageError"
              title="清理未使用镜像"
            >
              <AppIcon  name="broom" /> 清理
            </Button>
            <Button
              size="sm"
              aria-label="刷新镜像列表"
              @click="loadImages(true)"
              :disabled="loadingImages"
            >
              <AppIcon
               name="sync-alt" />
            </Button>
          </div>
        </div>

        <p v-if="imageScope === 'running'" class="px-3 py-2 text-xs text-muted-foreground">显示容器启动时使用的镜像引用。查询当前标签、大小和创建时间，请切换到按仓库查询。</p>
        <p v-if="imageScope === 'all'" class="px-3 py-2 text-xs text-muted-foreground">镜像较多时，全量读取可能需要数分钟。可切换到按仓库查询。</p>
        <div v-if="imageScope === 'repository' && !repositoryQuery" class="py-4 text-center text-muted-foreground">输入完整仓库名，按回车或点击查询。</div>
        <div v-else-if="loadingImages" class="text-center py-4">
          <AppIcon name="spinner" spin />
          <span class="ms-2">正在读取镜像列表<span v-if="imageWait"> · 已等待 {{ imageWait }} 秒</span></span>
        </div>

        <AlertBanner v-if="imageError" :message="imageError" />
        <p v-if="imageStale" class="px-3 py-2 text-sm text-muted-foreground">当前显示上次成功读取的镜像快照，刷新成功前不可删除或清理。</p>
        <template v-if="imageStale || (!loadingImages && !imageError && (imageScope !== 'repository' || repositoryQuery))">
        <div
          v-if="images.length === 0"
          class="text-center text-muted-foreground py-4"
        >
          <AppIcon  name="box-open" />
          {{ imageSearch || imageTagFilter ?"未找到匹配的镜像" :"暂无镜像" }}
        </div>

        <Table v-else min-width-class="min-w-[48rem]">
          <TableHeader>
            <TableRow>
              <TableHead>镜像名称</TableHead>
              <TableHead>标签</TableHead>
              <TableHead>镜像 ID</TableHead>
              <TableHead>大小</TableHead>
              <TableHead>创建时间</TableHead>
              <TableHead class="text-end">操作</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow v-for="img in images" :key="JSON.stringify([img.id, img.repository, img.tag])">
              <TableCell>
                <code class="text-sm text-foreground">{{ img.repository ||"&lt;none&gt;" }}</code>
              </TableCell>
              <TableCell>
                <Badge variant="info">{{ img.tag ||"&lt;none&gt;" }}</Badge>
              </TableCell>
              <TableCell>
                <code class="text-xs text-muted-foreground">{{ img.id ? img.id.substring(7, 19) :"-" }}</code>
              </TableCell>
              <TableCell class="whitespace-nowrap text-sm text-muted-foreground">{{ img.size == null ? "—" : formatBytes(img.size) }}</TableCell>
              <TableCell class="whitespace-nowrap text-sm text-muted-foreground">{{ img.created ? formatTime(img.created) : "—" }}</TableCell>
              <TableCell class="text-end">
                <span v-if="imageScope === 'running'" class="text-xs text-muted-foreground">使用中</span>
                <Button v-else :disabled="imageStale || loadingImages" variant="outline" size="sm" class="text-red-700" @click="deleteImage(img)" title="删除镜像">
                  <AppIcon name="trash" />
                </Button>
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
        </template>
        <!-- 镜像分页 -->
        <PaginationBar
          v-if="imageTotalPages > 1 && (!loadingImages || imageStale)"
          :page="imagePage"
          class="border-t border-border px-3 pb-3"
          :page-size="imagePageSize"
          :total="imageTotal"
          :total-pages="imageTotalPages"
          @update:page="changeImagePage"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
import { toastSuccess, toastError, toastInfo, toastApiError } from "@/utils/notify";
import { showConfirm } from "@/composables/useConfirm";
import { Badge } from "@/components/ui/badge";
import Button from "@/components/ui/button/Button.vue";
import PaginationBar from "@/components/ui/PaginationBar.vue";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import axios from "axios";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import { watchDebounced } from "@vueuse/core";
import { onMounted, onBeforeUnmount, ref, watch } from "vue";

// === Tab 控制 ===
const activeTab = ref("containers");

// === Docker 服务信息 ===
const dockerInfo = ref(null);
const loadingInfo = ref(false);
const infoLastSync = ref(null);
const infoCacheTimeout = 5 * 60 * 1000;

async function refreshDockerInfo(force = false) {
  loadingInfo.value = true;
  try {
    // 使用新的缓存API，force参数控制是否强制刷新
    const res = await axios.get("/api/docker/info", {
      params: { force_refresh: force },
    });
    dockerInfo.value = res.data;
    infoLastSync.value = dockerInfo.value.cached_at || new Date().toISOString();
  } catch (error) {
    console.error("获取 Docker 信息失败:", error);
    dockerInfo.value = null;
  } finally {
    loadingInfo.value = false;
  }
}

async function forceRefreshDockerInfo() {
  loadingInfo.value = true;
  try {
    // 使用强制刷新API
    const res = await axios.post("/api/docker/info/refresh");
    if (res.data.success && res.data.info) {
      dockerInfo.value = res.data.info;
      infoLastSync.value =
        dockerInfo.value.cached_at || new Date().toISOString();
      toastInfo("Docker信息已强制刷新");
    }
  } catch (error) {
    console.error("强制刷新 Docker 信息失败:", error);
    toastError("强制刷新失败:" + (error.response?.data?.detail || error.message));
  } finally {
    loadingInfo.value = false;
  }
}

const containerWait = ref(0);
const imageWait = ref(0);

async function inventory(kind, params, force, current, elapsed, showSnapshot) {
  elapsed.value = 0;
  while (current()) {
    const result = await axios.get("/api/docker/" + kind, {
      params: { ...params, poll: true, force }, timeout: 16000,
    });
    if (result.status !== 202 || !current()) return result;
    elapsed.value = result.data.elapsed;
    if (showSnapshot && result.data.stale) showSnapshot(result.data);
    if (elapsed.value > (params.scope === "all" ? 1210 : 490)) throw new Error("Docker 读取超时");
    force = false;
    await new Promise(resolve => setTimeout(resolve, 2000));
  }
}

onBeforeUnmount(() => { containerRequest++; imageRequest++; });

// === 容器管理 ===
const containers = ref([]);
const loadingContainers = ref(false);
const containerError = ref("");
let containerRequest = 0;
const containerLastSync = ref(null);
const containerPage = ref(1);
const containerPageSize = ref(10);
const containerTotal = ref(0);
const containerTotalPages = ref(0);
const containerSearch = ref("");
const containerStatusFilter = ref("running");

// 切换容器页码
function changeContainerPage(page) {
  if (
    page < 1 ||
    page > containerTotalPages.value ||
    page === containerPage.value
  )
    return;
  containerPage.value = page;
  loadContainers();
}

function filterContainers() {
  containerPage.value = 1;
  loadContainers();
}

async function loadContainers(force = false) {
  const request = ++containerRequest;
  containerError.value = "";
  loadingContainers.value = true;
  try {
    // 使用后台分页，传递搜索和状态过滤参数
    const params = {
      page: containerPage.value,
      page_size: containerPageSize.value,
    };
    if (containerSearch.value) {
      params.search = containerSearch.value;
    }
    if (containerStatusFilter.value) {
      params.state = containerStatusFilter.value;
    }

    const res = await inventory("containers", params, force, () => request === containerRequest, containerWait);
    if (request !== containerRequest) return;
    containers.value = res.data.containers || [];
    containerTotal.value = res.data.total || 0;
    containerTotalPages.value = res.data.total_pages || 0;
    containerLastSync.value = new Date().toISOString();
  } catch (error) {
    if (request !== containerRequest) return;
    containerError.value = error.response?.data?.detail || "容器列表请求失败，请稍后刷新重试";
    containerLastSync.value = null;
    containers.value = [];
    containerTotal.value = 0;
    containerTotalPages.value = 0;
  } finally {
    if (request === containerRequest) loadingContainers.value = false;
  }
}

async function startContainer(c) {
  try {
    await axios.post(`/api/docker/containers/${c.id}/start`);
    loadContainers(true);
  } catch (e) {
    toastApiError(e,"启动容器失败");
  }
}

async function stopContainer(c, force = false) {
  try {
    await axios.post(`/api/docker/containers/${c.id}/stop`, null, {
      params: { force },
    });
    loadContainers(true);
  } catch (e) {
    toastApiError(e,"停止容器失败");
  }
}

async function restartContainer(c) {
  try {
    await axios.post(`/api/docker/containers/${c.id}/restart`);
    loadContainers(true);
  } catch (e) {
    toastApiError(e,"重启容器失败");
  }
}

async function removeContainer(c) {
  if (!(await showConfirm({ message: `确定要删除容器 ${c.name} 吗？`, danger: true }))) return;
  try {
    await axios.delete(`/api/docker/containers/${c.id}`);
    loadContainers(true);
  } catch (e) {
    toastApiError(e,"删除容器失败");
  }
}

async function pruneContainers() {
  if (!(await showConfirm({ message:"确定要清理所有已停止的容器吗？", danger: true }))) return;
  try {
    const res = await axios.post("/api/docker/containers/prune");
    toastSuccess(`已清理 ${res.data.deleted || 0} 个容器`);
    loadContainers(true);
    refreshDockerInfo(true);
  } catch (e) {
    toastApiError(e,"清理容器失败");
  }
}

// === 镜像管理 ===
const images = ref([]);
const loadingImages = ref(false);
const imageError = ref("");
let imageRequest = 0;
const imageLastSync = ref(null);
const imagePage = ref(1);
const imagePageSize = ref(10);
const imageTotal = ref(0);
const imageTotalPages = ref(0);
const imageStale = ref(false);
function displayImages(data) {
  images.value = data.images || [];
  imageTotal.value = data.total || 0;
  imageTotalPages.value = data.total_pages || 0;
  imageLastSync.value = data.snapshot_at || new Date().toISOString();
  imageStale.value = !!data.stale;
}
const imageScope = ref("running");
const repositoryQuery = ref("");
const imageSearch = ref("");
const imageTagFilter = ref("");

// 切换镜像页码
function changeImagePage(page) {
  if (page < 1 || page > imageTotalPages.value || page === imagePage.value)
    return;
  imagePage.value = page;
  loadImages();
}

function filterImages() {
  repositoryQuery.value = imageScope.value === "repository" ? imageSearch.value.trim() : "";
  imagePage.value = 1;
  loadImages();
}

async function loadImages(force = false) {
  const request = ++imageRequest;
  imageStale.value = false;
  imageLastSync.value = null;
  if (imageScope.value === "repository" && !repositoryQuery.value) {
    images.value = [];
    imageTotal.value = imageTotalPages.value = 0;
    imageLastSync.value = null;
    loadingImages.value = false;
    return;
  }
  imageError.value = "";
  loadingImages.value = true;
  try {
    // 使用后台分页，传递搜索和标签过滤参数
    const params = {
      page: imagePage.value,
      page_size: imagePageSize.value,
    };
    params.scope = imageScope.value;
    params.search = repositoryQuery.value || imageSearch.value || undefined;
    if (imageTagFilter.value) {
      params.tag_filter = imageTagFilter.value;
    }

    const res = await inventory("images", params, force, () => request === imageRequest, imageWait, displayImages);
    if (request !== imageRequest) return;
    displayImages(res.data);
    if (res.data.refresh_failed) imageError.value = "刷新失败，可稍后重试。";
  } catch (error) {
    if (request !== imageRequest) return;
    imageError.value = error.response?.data?.detail || "镜像列表请求失败，请稍后刷新重试";
    if (imageStale.value) return;
    imageLastSync.value = null;
    images.value = [];
    imageTotal.value = 0;
    imageTotalPages.value = 0;
  } finally {
    if (request === imageRequest) loadingImages.value = false;
  }
}

async function deleteImage(img) {
  const imgName =
    img.repository && img.tag ? `${img.repository}:${img.tag}` : img.id;
  if (!(await showConfirm({ message: `确定要删除镜像 ${imgName} 吗？`, danger: true }))) return;
  try {
    await axios.delete("/api/docker/images", { data: { image_id: img.id } });
    loadImages(true);
    refreshDockerInfo(true);
  } catch (e) {
    toastApiError(e,"删除镜像失败");
  }
}

async function pruneImages() {
  if (!(await showConfirm({ message:"确定要清理所有未使用的镜像吗？这将释放磁盘空间。", danger: true }))) return;
  try {
    const res = await axios.post("/api/docker/images/prune");
    toastSuccess(`已清理，释放空间: ${formatBytes(res.data.space_reclaimed || 0)}`);
    loadImages(true);
    refreshDockerInfo(true);
  } catch (e) {
    toastApiError(e,"清理镜像失败");
  }
}

// === 工具函数 ===
function formatBytes(bytes) {
  if (!bytes) return"-";
  const units = ["B","KB","MB","GB","TB"];
  let idx = 0,
    value = bytes;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx++;
  }
  return `${value.toFixed(1)} ${units[idx]}`;
}

function formatTime(timeStr) {
  if (!timeStr) return"-";
  try {
    return new Date(timeStr).toLocaleString("zh-CN", {
      month:"2-digit",
      day:"2-digit",
      hour:"2-digit",
      minute:"2-digit",
    });
  } catch {
    return timeStr;
  }
}

function getBuilderBadgeClass(type) {
  return (
    { local:"bg-green-600 text-white", remote:"bg-primary text-primary-foreground", mock:"bg-amber-400 text-foreground" }[type] ||"bg-slate-500 text-white"
  );
}

function getBuilderLabel(type) {
  return { local:"本地", remote:"远程", mock:"模拟" }[type] ||"未知";
}

function getStatusBadgeVariant(state) {
  return (
    {
      running:"success",
      exited:"default",
      paused:"warning",
      created:"info",
    }[state] ||"default"
  );
}

// 获取当前编译模式名称
function getCurrentBuildMode() {
  if (!dockerInfo.value || dockerInfo.value.builder_type !=="remote") {
    return"";
  }
  // 优先使用 remote_config，如果没有则从 remote_host 解析
  const remoteConfig = dockerInfo.value.remote_config;
  if (remoteConfig) {
    if (remoteConfig.use_tls) {
      return"远程 Docker 主机（TLS）";
    } else if (remoteConfig.port === 2375) {
      return"TCP 2375 编译";
    } else {
      // 统一显示为"远程 Docker"
      const protocol = remoteConfig.use_tls ?"TLS" :"TCP";
      const port = remoteConfig.port || (remoteConfig.use_tls ? 2376 : 2375);
      return `远程 Docker (${protocol}://${remoteConfig.host}:${port})`;
    }
  } else {
    // 兼容旧格式：从 remote_host 解析
    const remoteHost = dockerInfo.value.remote_host ||"";
    const portMatch = remoteHost.match(/:(\d+)$/);
    if (portMatch) {
      const port = parseInt(portMatch[1]);
      const protocol = port === 2376 ?"TLS" :"TCP";
      return `远程 Docker (${protocol}://${remoteHost})`;
    }
    return remoteHost ? `远程 Docker (${remoteHost})` :"远程 Docker";
  }
}

watchDebounced(containerSearch, filterContainers, { debounce: 300 });
watch(imageSearch, value => {
  if (imageScope.value === "repository" && repositoryQuery.value !== value.trim()) {
    repositoryQuery.value = "";
    loadImages();
  }
});
watchDebounced(imageSearch, () => {
  if (imageScope.value !== "repository") filterImages();
}, { debounce: 300 });
watch(imageScope, () => {
  imageSearch.value = "";
  imageTagFilter.value = "";
  filterImages();
});
watch(containerStatusFilter, filterContainers);
watch(imageTagFilter, () => { imagePage.value = 1; loadImages(); });
watch(activeTab, tab => {
  if (tab === "images" && !imageLastSync.value && !loadingImages.value) loadImages();
});
onMounted(() => {
  refreshDockerInfo();
  loadContainers();
});
</script>

<style scoped>
.docker-manager {
  animation: fadeIn 0.3s;
}
@keyframes fadeIn {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}

/* Docker 信息卡片 */
.info-item {
  padding: 0.5rem;
  background: #f8f9fa;
  border-radius: 0.25rem;
  height: 100%;
}
.info-label {
  font-size: 0.75rem;
  color: #6c757d;
  margin-bottom: 0.15rem;
}
.info-value {
  font-size: 0.9rem;
  color: #212529;
  font-weight: 600;
}

</style>
