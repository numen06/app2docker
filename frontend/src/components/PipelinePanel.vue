<template>
  <div class="pipeline-panel">
    <UiTabs v-model="pipelineTab" class="mb-4" :items="[
      { value: 'pipelines', label: '流水线列表' },
      { value: 'credentials', label: '凭证管理' },
    ]" />
    <PipelineCredentials v-if="pipelineTab === 'credentials'"
      :key="teamStore.activeTeamIdForApi" :team-id="teamStore.activeTeamIdForApi" />
    <template v-else>
    <div class="pipeline-toolbar flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between mb-3">
      <h5 class="mb-0"><AppIcon  name="project-diagram" /> 流水线管理</h5>
      <div class="pipeline-toolbar-actions flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:flex-wrap sm:items-center">
        <Button
          variant="outline" size="sm"
          @click="loadPipelines"
          :disabled="loading"
          title="刷新列表"
        >
          <AppIcon name="sync-alt" /> 刷新
        </Button>
        <Button size="sm" @click="goToCreate">
          <AppIcon  name="plus" /> 新建流水线
        </Button>
        <Button size="sm" @click="openJsonCreateModal">
          <AppIcon  name="code" /> 通过JSON创建
        </Button>
      </div>
    </div>

    <div
      class="mb-3 flex flex-col gap-3 rounded-lg border border-border bg-slate-50/50 p-3 sm:flex-row sm:flex-wrap sm:items-end"
    >
      <div class="min-w-[12rem] flex-1">
        <UiLabel class="mb-1 block text-xs font-medium text-muted-foreground">名称搜索</UiLabel>
        <Input
          v-model="searchQuery"
          placeholder="搜索流水线名称或描述"
          @input="onSearchInput"
        />
      </div>
      <div class="flex flex-col gap-1">
        <span class="text-xs text-muted-foreground">启用状态</span>
        <div class="flex flex-wrap gap-1 rounded-md border border-border bg-background p-0.5">
          <Button
            size="sm"
            :variant="enabledFilter === '' ? 'default' : 'ghost'"
            @click="setEnabledFilter('')"
          >
            全部
          </Button>
          <Button
            size="sm"
            :variant="enabledFilter === 'enabled' ? 'default' : 'ghost'"
            @click="setEnabledFilter('enabled')"
          >
            已启用
          </Button>
          <Button
            size="sm"
            :variant="enabledFilter === 'disabled' ? 'default' : 'ghost'"
            @click="setEnabledFilter('disabled')"
          >
            已禁用
          </Button>
        </div>
      </div>
      <div class="flex flex-col gap-1">
        <UiLabel class="text-xs text-muted-foreground">项目类型</UiLabel>
        <UiNativeSelect
          v-model="projectTypeFilter"
          class="h-9 min-w-[8rem] rounded-md border border-border bg-background px-2 text-sm"
          @change="handleFilterChange"
        >
          <option value="">全部类型</option>
          <option
            v-for="pt in projectTypesList"
            :key="pt.value"
            :value="pt.value"
          >
            {{ pt.label }}
          </option>
        </UiNativeSelect>
      </div>
    </div>

    <!-- 流水线列表 - 卡片式布局 -->
    <div v-if="loading" class="text-center py-12">
      <AppIcon  name="spinner" spin /> 加载中...
    </div>
    <div v-else-if="pipelines.length === 0" class="text-center py-12 text-muted-foreground">
      <AppIcon  name="inbox" class="text-4xl mb-3" />
      <p class="mb-0">
        {{ hasActiveFilters ?"暂无符合筛选条件的流水线" :"暂无流水线配置" }}
      </p>
    </div>
    <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
      <div
        v-for="pipeline in pipelines"
        :key="pipeline.pipeline_id"
        >
        <div class="rounded-lg border border-border bg-background shadow-sm h-full">
          <!-- 卡片头部 -->
          <div class="border-b border-border bg-muted/50 px-4 py-3 relative bg-background">
            <div class="mb-2">
              <h5 class="text-base font-semibold text-foreground mb-2">
                <strong class="break-words cursor-pointer text-primary hover:underline" @click="goToDetail(pipeline)">{{ pipeline.name }}</strong>
              </h5>
              <!-- 徽章行 -->
              <div
                class="pipeline-card-badges mb-1 flex items-center justify-between gap-2"
              >
                <div class="shrink-0">
                  <span v-if="pipeline.enabled" class="inline-flex items-center gap-1 rounded-md bg-green-100 px-2 py-0.5 text-xs font-medium text-green-800">
                    <AppIcon name="check-circle" class="h-3.5 w-3.5" /> 已启用
                  </span>
                  <span v-else class="inline-flex items-center gap-1 rounded-md bg-muted px-2 py-0.5 text-xs font-medium text-foreground">
                    <AppIcon name="times-circle" class="h-3.5 w-3.5" /> 已禁用
                  </span>
                </div>
                <span
                  class="pipeline-type-badge inline-flex min-w-0 max-w-full items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium"
                  :class="getProjectTypeBadgeClass(pipeline.project_type)"
                >
                  <AppIcon :name="getProjectTypeIcon(pipeline.project_type)" class="h-3.5 w-3.5" />
                  <span class="truncate">{{ fileModes[pipeline.project_type] || getProjectTypeLabel(pipeline.project_type) }}</span>
                </span>
              </div>
              <p
                class="text-muted-foreground mb-0 mt-1"
                v-if="pipeline.description"
                style="font-size: 0.9rem"
              >
                {{ pipeline.description }}
              </p>
            </div>
            <!-- 操作按钮行 -->
            <div class="pipeline-card-actions inline-flex items-stretch text-sm w-full flex flex-wrap gap-1">
              <Button
                variant="outline" size="sm"
                v-if="!isFileCI(pipeline)"
                @click="runPipeline(pipeline)"
                title="手动运行"
              >
                <AppIcon  name="play" />
                <AppIcon
                  v-if="running === pipeline.pipeline_id"

                 name="spinner" class="ml-1" spin />
                <span
                  v-else-if="pipeline.queue_length && pipeline.queue_length > 0"
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-sky-500 text-white ml-1"
                >
                  {{ pipeline.queue_length }}个排队
                </span>
                <span
                  v-else-if="
                    pipeline.current_task_status === 'running' ||
                    pipeline.current_task_status === 'pending'"
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-primary text-primary-foreground ml-1"
                >
                  运行中
                </span>
              </Button>
              <Button
                variant="outline" size="sm"
                @click="showHistory(pipeline)"
                 :title="isFileCI(pipeline) ? '构建与制品' : '历史构建'"
              >
                <AppIcon name="history" /><span v-if="isFileCI(pipeline)">构建与制品</span>
              </Button>
              <Button
                variant="outline" size="sm"
                @click="openPipelinePermission(pipeline)"
                title="成员授权"
              >
                <AppIcon  name="user-shield" />
              </Button>
              <Button
                variant="outline" size="sm"
                v-if="pipeline.config_source !== 'github_actions'"
                @click="copyPipeline(pipeline)"
                :disabled="copying === pipeline.pipeline_id"
                title="复制流水线"
              >
                <AppIcon
                  v-if="copying === pipeline.pipeline_id"

                 name="spinner" spin />
                <AppIcon v-else  name="copy" />
                复制
              </Button>
              <Button
                variant="outline" size="sm"
                @click="goToDetail(pipeline)"
                title="配置流水线"
              >
                <AppIcon  name="cog" /> 配置
              </Button>
            </div>
          </div>

          <!-- 卡片内容 -->
          <div class="p-4">
            <!-- Git 信息 -->
            <div class="mb-3" style="min-height: 60px">
              <div class="flex items-center mb-2">
                <AppIcon

                  style="width: 18px; flex-shrink: 0"
                 name="code-branch" class="text-muted-foreground mr-2" />
                <small
                  class="font-mono truncate flex-1"
                  :title="pipeline.git_url"
                  style="font-size: 0.9rem; min-width: 0"
                >
                  {{ formatGitUrl(pipeline.git_url) }}
                </small>
                <Button
                  variant="outline" size="sm"
                  style="
                    width: 24px;
                    height: 24px;
                    line-height: 1;
                    flex-shrink: 0;"
                  @click="copyTextWithFeedback(pipeline.git_url, 'Git 地址', $event)"
                  title="复制 Git 地址"
                >
                  <AppIcon  style="font-size: 0.7rem" name="copy" />
                </Button>
              </div>
              <div
                class="flex items-center flex-wrap gap-2 ml-4"
                style="min-height: 24px"
              >
                <span class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-slate-500 text-white" style="font-size: 0.75rem">
                  <AppIcon  name="code-branch" />
                  {{ pipeline.branch ||"默认" }}
                </span>
                <span
                  v-if="pipeline.webhook_branch_filter"
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-amber-400 text-foreground"
                  title="启用分支过滤"
                  style="font-size: 0.75rem"
                >
                  <AppIcon  name="filter" /> 分支过滤
                </span>
                <span
                  v-if="pipeline.webhook_token && (!isFileCI(pipeline) || pipeline.webhook_secret)"
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-primary text-primary-foreground"
                  title="Webhook 触发"
                  style="font-size: 0.75rem"
                >
                  <AppIcon  name="link" /> Webhook
                </span>
                <span
                  v-if="pipeline.cron_expression"
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-sky-500 text-white"
                  :title="pipeline.cron_expression"
                  style="font-size: 0.75rem"
                >
                  <AppIcon  name="clock" /> 定时
                </span>
              </div>
            </div>

            <div v-if="isFileCI(pipeline)" class="mb-3 space-y-1 text-sm text-muted-foreground">
              <p v-if="pipeline.workflow_path" class="break-all font-mono">{{ pipeline.workflow_path }}</p>
              仅构建和归档 · 业务发布关闭
            </div>
            <div v-else class="mb-3" style="min-height: 24px">
              <div class="flex items-center">
                <AppIcon

                  style="width: 18px; flex-shrink: 0"
                 name="docker" class="text-muted-foreground mr-2" />
                <small
                  v-if="pipeline.image_name" class="font-mono truncate flex-1"
                  :title="`${pipeline.image_name}:${pipeline.tag}`"
                  style="font-size: 0.9rem; min-width: 0"
                >
                  {{ pipeline.image_name }}:{{ pipeline.tag }}
                </small>
                <small v-else class="text-muted-foreground">未指定镜像名</small>
                <Button v-if="pipeline.image_name"
                  variant="outline" size="sm"
                  style="
                    width: 24px;
                    height: 24px;
                    line-height: 1;
                    flex-shrink: 0;"
                  @click="
                    copyTextWithFeedback(
                      `${pipeline.image_name}:${pipeline.tag}`,
                      '镜像名称',
                      $event
                    )"
                  title="复制镜像名称"
                >
                  <AppIcon  style="font-size: 0.7rem" name="copy" />
                </Button>
              </div>
              <!-- 多服务信息 -->
              <div
                v-if="
                  pipeline.selected_services &&
                  pipeline.selected_services.length > 0"
                class="flex items-center flex-wrap gap-2 ml-4 mt-2"
              >
                <span class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-sky-500 text-white" style="font-size: 0.75rem">
                  <AppIcon  name="layer-group" />
                  {{ pipeline.selected_services.length }} 个服务
                </span>
                <span
                  class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium"
                  :class="pipeline.push_mode === 'multi'
                      ? 'bg-green-600 text-white'
                      : 'bg-slate-500 text-white'"
                  style="font-size: 0.75rem"
                >
                  <AppIcon :name="pipeline.push_mode === 'multi' ? 'sitemap' : 'cube'" />
                  {{ pipeline.push_mode ==="multi" ?"多阶段" :"单一" }}推送
                </span>
              </div>
              <!-- 子路径 -->
              <div v-if="pipeline.sub_path" class="ml-4 mt-1">
                <small class="text-muted-foreground" style="font-size: 0.8rem">
                  <AppIcon  name="folder" /> 子路径: {{ pipeline.sub_path }}
                </small>
              </div>
              <!-- 资源包信息 -->
              <div
                v-if="
                  pipeline.resource_package_configs &&
                  pipeline.resource_package_configs.length > 0"
                class="ml-4 mt-1"
              >
                <small class="text-muted-foreground" style="font-size: 0.8rem">
                  <AppIcon  name="archive" />
                  {{ pipeline.resource_package_configs.length }} 个资源包
                </small>
              </div>
              <!-- Dockerfile 信息 -->
              <div v-if="pipeline.use_project_dockerfile" class="ml-4 mt-1">
                <small class="text-muted-foreground" style="font-size: 0.8rem">
                  <AppIcon  name="file-code" />
                  {{ pipeline.dockerfile_name ||"Dockerfile" }}
                </small>
              </div>
            </div>

            <!-- 构建状态区域 -->
            <div class="border-t border-border pt-3 mt-3">
              <!-- 最后构建状态 -->
              <div class="mb-3">
                <div
                  class="pipeline-build-header mb-2 flex min-w-0 items-center justify-between gap-3"
                >
                  <span
                    class="inline-flex shrink-0 items-center text-sm font-semibold text-muted-foreground"
                  >
                    <AppIcon name="hammer" class="mr-1 h-4 w-4" />
                    {{ isLastBuildRunning(pipeline) ?"当前任务" :"最后构建" }}
                  </span>
                  <!-- 如果最后构建是运行中或等待中，显示为当前任务 -->
                  <div
                    v-if="
                      pipeline.last_build &&
                      (pipeline.last_build.status === 'running' ||
                        pipeline.last_build.status === 'pending')"
                    class="pipeline-build-status flex min-w-0 flex-wrap items-center justify-end gap-2"
                  >
                    <span
                      v-if="pipeline.last_build.status === 'running'"
                      class="inline-flex items-center gap-1 rounded-md bg-blue-100 px-2 py-0.5 text-xs font-medium text-blue-800"
                    >
                      <AppIcon
                        name="spinner"
                        class="h-3.5 w-3.5"
                        spin
                      />
                      运行中
                    </span>
                    <span
                      v-else-if="pipeline.last_build.status === 'pending'"
                      class="inline-flex items-center gap-1 rounded-md bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900"
                    >
                      <AppIcon name="clock" class="h-3.5 w-3.5" /> 等待中
                    </span>
                    <span
                      v-else-if="
                        pipeline.queue_length && pipeline.queue_length > 0"
                      class="inline-flex items-center gap-1 rounded-md bg-sky-100 px-2 py-0.5 text-xs font-medium text-sky-800"
                    >
                      <AppIcon name="list" class="h-3.5 w-3.5" />
                      {{ pipeline.queue_length }}个排队
                    </span>
                    <Button
                      v-if="
                        pipeline.last_build &&
                        pipeline.last_build.task_id &&
                        pipeline.last_build.status !== 'deleted'"
                      variant="outline"
                      size="sm"
                      class="h-8 min-h-8 w-8 shrink-0 px-0 py-0"
                      @click.stop="
                        buildTaskLogs.viewTaskLogs(
                          pipeline.last_build.task_id,
                          pipeline.last_build
                        )"
                      title="查看日志"
                    >
                      <AppIcon name="terminal" class="h-4 w-4" />
                    </Button>
                  </div>
                  <!-- 如果最后构建已完成或失败，显示为历史构建 -->
                  <div
                    v-else-if="
                      pipeline.last_build &&
                      (pipeline.last_build.status === 'completed' ||
                        pipeline.last_build.status === 'failed')"
                    class="pipeline-build-status flex min-w-0 flex-wrap items-center justify-end gap-2"
                  >
                    <span
                      class="inline-flex min-w-0 items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium"
                      :class="{
                        'bg-green-100 text-green-800':
                          pipeline.last_build.status === 'completed',
                        'bg-red-100 text-red-800': pipeline.last_build.status === 'failed',
                      }"
                    >
                      <AppIcon
                        v-if="pipeline.last_build.status === 'completed'"
                        name="check-circle"
                        class="h-3.5 w-3.5"
                      />
                      <AppIcon
                        v-else-if="pipeline.last_build.status === 'failed'"
                        name="times-circle"
                        class="h-3.5 w-3.5"
                      />
                      {{
                        pipeline.last_build.status ==="completed"
                          ?"成功"
                          :"失败"
                      }}
                    </span>
                    <Button
                      v-if="
                        pipeline.last_build &&
                        pipeline.last_build.task_id &&
                        pipeline.last_build.status !== 'deleted'"
                      variant="outline"
                      size="sm"
                      class="h-8 min-h-8 w-8 shrink-0 px-0 py-0"
                      @click.stop="
                        buildTaskLogs.viewTaskLogs(
                          pipeline.last_build.task_id,
                          pipeline.last_build
                        )"
                      title="查看日志"
                    >
                      <AppIcon name="terminal" class="h-4 w-4" />
                    </Button>
                  </div>
                  <span v-else class="text-sm text-muted-foreground">暂无构建</span>
                </div>
                <!-- 构建详情 -->
                <div
                  v-if="pipeline.last_build"
                  class="pipeline-build-meta flex justify-between items-center ml-3 mb-2"
                >
                  <small
                    class="text-muted-foreground"
                    :title="
                      formatDateTime(
                        pipeline.last_build.completed_at ||
                          pipeline.last_build.created_at
                      )"
                    style="font-size: 0.8rem"
                  >
                    <AppIcon  name="calendar-alt" class="mr-1" />
                    {{
                      formatDateTime(
                        pipeline.last_build.completed_at ||
                          pipeline.last_build.created_at
                      )
                    }}
                  </small>
                  <small class="text-muted-foreground">
                    <AppIcon  name="hashtag" class="mr-1" />
                    <code style="font-size: 0.8rem">{{
                      pipeline.last_build.task_id?.substring(0, 8) ||"-"
                    }}</code>
                  </small>
                </div>
              </div>

              <!-- 统计指标 -->
              <div class="pipeline-stats grid grid-cols-1 gap-3 md:grid-cols-12 gap-2">
                <div class="col-span-4">
                  <div class="bg-muted/50 rounded p-2 text-center">
                    <div class="text-muted-foreground mb-1" style="font-size: 0.75rem">
                      <AppIcon  name="chart-line" /> 触发次数
                    </div>
                    <div
                      class="font-semibold"
                      style="font-size: 1.1rem; color: #0d6efd"
                    >
                      {{ pipeline.trigger_count || 0 }}
                    </div>
                  </div>
                </div>
                <div class="col-span-4">
                  <div class="bg-muted/50 rounded p-2 text-center">
                    <div class="text-muted-foreground mb-1" style="font-size: 0.75rem">
                      <AppIcon  name="check-circle" /> 成功
                    </div>
                    <div
                      class="font-semibold"
                      style="font-size: 1.1rem; color: #198754"
                    >
                      {{ pipeline.success_count || 0 }}
                    </div>
                  </div>
                </div>
                <div class="col-span-4">
                  <div class="bg-muted/50 rounded p-2 text-center">
                    <div class="text-muted-foreground mb-1" style="font-size: 0.75rem">
                      <AppIcon  name="times-circle" /> 失败
                    </div>
                    <div
                      class="font-semibold"
                      style="font-size: 1.1rem; color: #dc3545"
                    >
                      {{ pipeline.failed_count || 0 }}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <PaginationBar
      v-if="!loading && totalPages > 1"
      :page="currentPage"
      :page-size="pageSize"
      :total="totalPipelines"
      :total-pages="totalPages"
      @update:page="changePage"
    />

<!-- 手动触发分支选择模态框 -->
    <UiDialog v-model="showManualRunModal" title="手动运行">
      <div class="relative z-10 mx-auto w-full max-w-lg">
        <div class="relative z-10 flex max-h-[90vh] w-full flex-col overflow-hidden rounded-lg border border-border bg-background shadow-xl" @click.stop>
          <div class="flex shrink-0 items-center justify-between border-b border-border px-4 py-3">
            <h5 class="flex items-center gap-2 text-lg font-semibold text-foreground">
              <AppIcon  name="play" class="text-green-600" /> 手动触发流水线 -
              {{ manualRunPipeline?.name }}
            </h5>
            <UiButton variant="ghost" size="compact"
              type="button"
              class="rounded-md p-2 text-muted-foreground hover:bg-muted"
              @click="closeManualRunModal"
            ><AppIcon  name="times" /></UiButton>
          </div>
          <div class="min-h-0 flex-1 overflow-y-auto px-4 py-4">
            <div class="mb-3">
              <UiLabel class="block text-sm font-medium text-foreground">
                <strong>选择分支或标签</strong>
                <span class="text-red-500">*</span>
              </UiLabel>
              <div
                v-if="loadingManualRunBranches"
                class="rounded-md border px-3 py-2 text-sm border-sky-200 bg-sky-50 text-sky-900"
              >
                <AppIcon  name="spinner" spin /> 正在加载分支列表...
              </div>
              <div
                v-else-if="manualRunBranches.length === 0 && manualRunTags.length === 0"
                class="rounded-md border px-3 py-2 text-sm border-amber-200 bg-amber-50 text-amber-900"
              >
                <AppIcon  name="exclamation-triangle" />
                未找到可用分支，请点击刷新按钮重新加载
              </div>
              <div v-else class="flex w-full">
                <UiNativeSelect
                  v-model="manualRunSelectedBranch"

                  required
                  @change="handleBranchChange"
                >
                  <option value="">-- 请选择分支或标签 --</option>
                  <optgroup v-if="manualRunBranches.length > 0" label="分支">
                    <option
                      v-for="branch in manualRunBranches"
                      :key="`branch-${branch}`"
                      :value="makeManualRunRefValue('branch', branch)"
                    >
                      {{ branch }}
                    </option>
                  </optgroup>
                  <optgroup
                    v-if="manualRunPipeline?.tag_build_enabled && manualRunTags.length > 0"
                    label="标签"
                  >
                    <option
                      v-for="tag in manualRunTags"
                      :key="`tag-${tag}`"
                      :value="makeManualRunRefValue('tag', tag)"
                    >
                      {{ tag }}
                    </option>
                  </optgroup>
                </UiNativeSelect>
                <Button
                  variant="outline" size="sm"
                  type="button"
                  @click="refreshManualRunBranches"
                  :disabled="loadingManualRunBranches"
                  title="刷新分支列表"
                >
                  <AppIcon
                    v-if="loadingManualRunBranches"

                   name="spinner" spin />
                  <AppIcon v-else  name="sync-alt" />
                </Button>
              </div>
              <small class="text-muted-foreground block mt-1">
                <AppIcon  name="info-circle" />
                选择要用于构建的分支；启用 Tag 构建后也可选择标签，点击刷新按钮可重新加载列表
              </small>
            </div>
          </div>
          <div class="pipeline-dialog-footer flex shrink-0 justify-end gap-2 border-t border-border bg-muted/50 px-4 py-3">
            <Button
              type="button"
              variant="outline" size="sm"
              @click="closeManualRunModal"
            >
              取消
            </Button>
            <Button
              type="button"
              size="sm"
              @click="confirmManualRun"
              :disabled="!manualRunSelectedBranch"
            >
              <AppIcon  name="play" /> 确认触发
            </Button>
          </div>
        </div>
      </div>
    </UiDialog>
<!-- 通过JSON创建流水线模态框 -->
    <UiDialog v-model="showJsonCreateModal" title="通过 JSON 创建流水线">
      <div class="relative z-10 mx-auto w-full max-w-3xl">
        <div class="relative z-10 flex max-h-[90vh] w-full flex-col overflow-hidden rounded-lg border border-border bg-background shadow-xl" @click.stop>
          <div class="flex shrink-0 items-center justify-between border-b border-border px-4 py-3">
            <h5 class="flex items-center gap-2 text-lg font-semibold text-foreground">
              <AppIcon  name="code" /> 通过JSON创建流水线
            </h5>
            <UiButton variant="ghost" size="compact"
              type="button"
              class="rounded-md p-2 text-muted-foreground hover:bg-muted"
              @click="closeJsonCreateModal"
            ><AppIcon  name="times" /></UiButton>
          </div>
          <div class="min-h-0 flex-1 overflow-y-auto px-4 py-4">
            <div class="rounded-md border px-3 py-2 text-sm border-sky-200 bg-sky-50 text-sky-900">
              <AppIcon  name="info-circle" />
              <strong>提示：</strong
              >填写必要参数后，可在下方JSON中继续编辑完整配置。字段定义与"任务中另存为流水线"一致。
            </div>

            <!-- 必要参数输入框 -->
            <div class="rounded-lg border border-border bg-background shadow-sm mb-3">
              <div class="border-b border-border bg-muted/50 px-4 py-3">
                <strong>必要参数</strong>
              </div>
              <div class="p-4">
                <div class="mb-3">
                  <UiLabel class="block text-sm font-medium text-foreground"
                    >流水线名称 <span class="text-red-500">*</span></UiLabel
                  >
                  <UiInput
                    type="text"
                    v-model="jsonFormData.name"

                    placeholder="请输入流水线名称"
                    @input="updateJsonFromForm"
                    required
                  />
                </div>
                <div class="mb-3">
                  <UiLabel class="block text-sm font-medium text-foreground"
                    >Git 仓库地址 <span class="text-red-500">*</span></UiLabel
                  >
                  <UiInput
                    type="text"
                    v-model="jsonFormData.git_url"

                    placeholder="https://github.com/example/repo.git"
                    @input="updateJsonFromForm"
                    required
                  />
                </div>
              </div>
            </div>

            <!-- JSON输入框 -->
            <div class="mb-3">
              <UiLabel class="block text-sm font-medium text-foreground">流水线配置JSON：</UiLabel>
              <UiTextarea
                v-model="jsonInput"
                class="flex h-10 w-full rounded-md border border-border px-3 py-2 font-mono text-sm"
                rows="15"
                placeholder='{"name":"my_pipeline","git_url":"https://github.com/example/repo.git","branch":"main", ...}'
                style="font-size: 0.9rem"
              ></UiTextarea>
            </div>

            <div v-if="jsonError" class="rounded-md border px-3 py-2 text-sm border-red-200 bg-red-50 text-red-800">
              <AppIcon  name="exclamation-circle" /> {{ jsonError }}
            </div>
          </div>
          <div class="pipeline-dialog-footer flex shrink-0 justify-end gap-2 border-t border-border bg-muted/50 px-4 py-3">
            <Button
              type="button"
              variant="outline" size="sm"
              @click="closeJsonCreateModal"
              :disabled="savingJson"
            >
              取消
            </Button>
            <Button
              type="button"
              size="sm"
              @click="createPipelineFromJson"
              :disabled="savingJson || (!jsonFormData.name && !jsonInput)"
            >
              <AppIcon
                v-if="savingJson"

               name="spinner" class="mr-1" spin />
              <AppIcon v-else  name="save" /> 创建流水线
            </Button>
          </div>
        </div>
      </div>
    </UiDialog>

    <ResourceMemberPermissionDialog
      v-model="permissionDialogOpen"
      resource-type="pipeline"
      :resource-id="permissionPipeline?.pipeline_id"
      :team-id="teamStore.activeTeamId"
      :resource-name="permissionPipeline?.name || ''"
    />
    <BuildTaskLogModal :controller="buildTaskLogs" />
    </template>
  </div>
</template>
<script setup>
import { fileModes, isFileCI } from "@/utils/fileCI";
import { toastSuccess, toastError, toastInfo, toastApiError } from "@/utils/notify";
import { showConfirm } from "@/composables/useConfirm";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import PaginationBar from "@/components/ui/PaginationBar.vue";
import PipelineCredentials from "@/components/pipeline/PipelineCredentials.vue";
import BuildTaskLogModal from "@/components/BuildTaskLogModal.vue";
import ResourceMemberPermissionDialog from "@/components/team/ResourceMemberPermissionDialog.vue";
import { useBuildTaskLogs } from "@/composables/useBuildTaskLogs";
import { useTeamStore } from "@/stores/team";
import axios from "axios";
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { copyToClipboard } from "../utils/clipboard.js";
import { clearGitCache, setGitCache } from "../utils/gitCache.js";
import { getProjectTypes, getProjectTypesSync, getProjectTypeLabel, getProjectTypeIcon, getProjectTypeBadgeClass } from '../utils/projectTypes.js';
const projectTypesList = ref(getProjectTypesSync());
const teamStore = useTeamStore();
const router = useRouter();
const route = useRoute();
const pipelineTab = computed({
  get: () => route.query.tab === "credentials" ? "credentials" : "pipelines",
  set: tab => router.replace({ query: { ...route.query, tab: tab === "credentials" ? tab : undefined } }),
});
const buildTaskLogs = useBuildTaskLogs({
  onTaskFinished: () => loadPipelines(),
});

function goToCreate() {
  router.push("/app/pipeline/new");
}

function goToDetail(pipeline, tab ="basic") {
  router.push({
    name:"pipeline-detail",
    params: { pipelineId: pipeline.pipeline_id },
    query: { tab },
  });
}
const pipelines = ref([]);
const currentPage = ref(1);
const pageSize = ref(12);
const totalPipelines = ref(0);
const totalPages = ref(0);
const searchQuery = ref("");
const enabledFilter = ref("");
const projectTypeFilter = ref("");
const searchDebounceTimer = ref(null);
const hasActiveFilters = computed(() =>
  Boolean(
    searchQuery.value.trim() ||
      enabledFilter.value ||
      projectTypeFilter.value
  )
);
const gitSources = ref([]);
const loading = ref(false);
const running = ref(null);
const copying = ref(null);
const debounceTimers = ref({});
const queuedPipelines = ref(new Set());
const permissionDialogOpen = ref(false);
const permissionPipeline = ref(null);
const showManualRunModal = ref(false);
const manualRunPipeline = ref(null);
const manualRunSelectedBranch = ref("");
const manualRunBranches = ref([]);
const manualRunTags = ref([]);
const loadingManualRunBranches = ref(false);
const showJsonCreateModal = ref(false);
const jsonInput = ref("");
const jsonError = ref("");
const savingJson = ref(false);
const jsonFormData = ref({
  // JSON表单数据（只包含必要参数）
  name:"",
  git_url:"",
});
watch(
  () => teamStore.activeTeamId,
  () => {
    loadGitSources();
    loadPipelines({ resetPage: true });
  }
);
watch(
  () =>
    route.name ==="admin" &&
    route.params.tab ==="pipeline" &&
    !route.params.pipelineId,
  (onList) => {
    if (onList) {
      loadPipelines({ resetPage: true });
    }
  }
);

onMounted(() => {
  loadGitSources();
  loadProjectTypes();
  loadPipelines();
});

function handleFilterChange() {
  currentPage.value = 1;
  loadPipelines();
}

function setEnabledFilter(value) {
  enabledFilter.value = value;
  handleFilterChange();
}

function onSearchInput() {
  if (searchDebounceTimer.value) {
    clearTimeout(searchDebounceTimer.value);
  }
  searchDebounceTimer.value = setTimeout(() => {
    handleFilterChange();
  }, 300);
}

function changePage(page) {
  if (page < 1 || page > totalPages.value || page === currentPage.value) return;
  currentPage.value = page;
  loadPipelines();
}

async function loadPipelines(options = {}) {
  const { resetPage = false } = options;
  if (resetPage) {
    currentPage.value = 1;
  }
  loading.value = true;
  try {
    const params = {
      page: currentPage.value,
      page_size: pageSize.value,
    };
    if (searchQuery.value.trim()) {
      params.query = searchQuery.value.trim();
    }
    if (enabledFilter.value ==="enabled") {
      params.enabled = true;
    } else if (enabledFilter.value ==="disabled") {
      params.enabled = false;
    }
    if (projectTypeFilter.value) {
      params.project_type = projectTypeFilter.value;
    }
    if (teamStore.activeTeamId) {
      params.team_id = teamStore.activeTeamId;
    }

    const res = await axios.get("/api/pipelines", { params });
    pipelines.value = res.data.pipelines || [];
    totalPipelines.value = res.data.total ?? 0;
    totalPages.value = res.data.total_pages ?? 0;

    if (
      pipelines.value.length === 0 &&
      currentPage.value > 1 &&
      totalPages.value > 0
    ) {
      currentPage.value = totalPages.value;
      return loadPipelines();
    }

    queuedPipelines.value.clear();
    pipelines.value.forEach((pipeline) => {
      if (
        pipeline.has_queued_tasks ||
        (pipeline.queue_length && pipeline.queue_length > 0)
      ) {
        queuedPipelines.value.add(pipeline.pipeline_id);
      }
    });
  } catch (error) {
    console.error("加载流水线列表失败:", error);
    toastError("加载流水线列表失败");
    pipelines.value = [];
    totalPipelines.value = 0;
    totalPages.value = 0;
  } finally {
    loading.value = false;
  }
}

function openJsonCreateModal() {
  jsonInput.value ="";
  jsonError.value ="";
  jsonFormData.value = {
    name:"",
    git_url:"",
  };
  showJsonCreateModal.value = true;
}

function updateJsonFromForm() {
  try {
    // 如果JSON输入框为空或无效，则从表单生成
    let currentJson = {};
    if (jsonInput.value && jsonInput.value.trim()) {
      try {
        currentJson = JSON.parse(jsonInput.value.trim());
      } catch (e) {
        // JSON无效，使用表单数据
        currentJson = {};
      }
    }

    // 只更新必要字段
    if (jsonFormData.value.name) {
      currentJson.name = jsonFormData.value.name;
    }
    if (jsonFormData.value.git_url) {
      currentJson.git_url = jsonFormData.value.git_url;
    }

    // 设置默认值（如果字段不存在）
    if (!currentJson.enabled) {
      currentJson.enabled = true;
    }
    if (currentJson.push === undefined) {
      currentJson.push = false;
    }
    if (currentJson.use_project_dockerfile === undefined) {
      currentJson.use_project_dockerfile = true;
    }
    if (!currentJson.dockerfile_name) {
      currentJson.dockerfile_name ="Dockerfile";
    }
    if (currentJson.webhook_branch_filter === undefined) {
      currentJson.webhook_branch_filter = false;
    }
    if (currentJson.webhook_use_push_branch === undefined) {
      currentJson.webhook_use_push_branch = true;
    }
    if (!currentJson.push_mode) {
      currentJson.push_mode ="multi";
    }
    if (!currentJson.tag) {
      currentJson.tag ="latest";
    }
    if (!currentJson.project_type) {
      currentJson.project_type ="jar";
    }

    // 更新JSON输入框
    jsonInput.value = JSON.stringify(currentJson, null, 2);
  } catch (e) {
    console.error("更新JSON失败:", e);
  }
}

function closeJsonCreateModal() {
  if (savingJson.value) {
    return;
  }
  showJsonCreateModal.value = false;
  jsonInput.value ="";
  jsonError.value ="";
}

async function createPipelineFromJson() {
  savingJson.value = true;
  jsonError.value ="";

  try {
    let pipelineData;

    // 优先使用JSON输入框的内容
    if (jsonInput.value && jsonInput.value.trim()) {
      try {
        pipelineData = JSON.parse(jsonInput.value.trim());
      } catch (e) {
        jsonError.value = `JSON格式错误: ${e.message}`;
        savingJson.value = false;
        return;
      }
    } else {
      // 如果JSON为空，从表单数据生成
      if (!jsonFormData.value.name) {
        jsonError.value ="流水线名称不能为空";
        savingJson.value = false;
        return;
      }

      if (!jsonFormData.value.git_url) {
        jsonError.value ="Git 仓库地址不能为空";
        savingJson.value = false;
        return;
      }

      // 构建完整的流水线配置
      pipelineData = {
        name: jsonFormData.value.name,
        git_url: jsonFormData.value.git_url,
        branch: jsonFormData.value.branch || null,
        image_name: jsonFormData.value.image_name || null,
        tag: jsonFormData.value.tag ||"latest",
        project_type: jsonFormData.value.project_type ||"jar",
        description: jsonFormData.value.description ||"",
        enabled: true,
        push: false,
        use_project_dockerfile: true,
        dockerfile_name:"Dockerfile",
        webhook_branch_filter: false,
        webhook_use_push_branch: true,
        push_mode:"multi",
      };
    }

    // 验证必填字段
    if (!pipelineData.name) {
      jsonError.value ="流水线名称(name)不能为空";
      savingJson.value = false;
      return;
    }

    if (!pipelineData.git_url && !pipelineData.source_id) {
      jsonError.value ="必须提供 git_url 或 source_id";
      savingJson.value = false;
      return;
    }

    // 调用API创建流水线
    const response = await axios.post("/api/pipelines/json", pipelineData);

    toastSuccess("流水线创建成功！");
    closeJsonCreateModal();
    loadPipelines({ resetPage: true });
  } catch (error) {
    console.error("通过JSON创建流水线失败:", error);
    const errorMsg =
      error.response?.data?.detail || error.message ||"创建流水线失败";
    jsonError.value = errorMsg;
  } finally {
    savingJson.value = false;
  }
}

async function copyPipeline(pipeline) {
  if (copying.value === pipeline.pipeline_id) {
    return;
  }
  if (
    !(await showConfirm({
      message: `确定要复制流水线「${pipeline.name}」吗？将生成新流水线（含 Webhook 新地址），构建后回调需重新配置。`,
    }))
  ) {
    return;
  }

  copying.value = pipeline.pipeline_id;
  try {
    const res = await axios.post(`/api/pipelines/${pipeline.pipeline_id}/copy`);
    const newName = res.data?.name;
    await loadPipelines();
    toastSuccess(
      newName ? `流水线已复制为「${newName}」` :"流水线复制成功"
    );
  } catch (error) {
    console.error("复制流水线失败:", error);
    toastApiError(error,"复制流水线失败");
  } finally {
    copying.value = null;
  }
}

function makeManualRunRefValue(type, name) {
  return name ? `${type}:${name}` :"";
}

function parseManualRunRefValue(value) {
  const raw = value ||"";
  const separatorIndex = raw.indexOf(":");
  if (separatorIndex <= 0) {
    return { type:"branch", name: raw };
  }
  return {
    type: raw.slice(0, separatorIndex),
    name: raw.slice(separatorIndex + 1),
  };
}

async function runPipeline(pipeline) {
  const pipelineId = pipeline.pipeline_id;

  // 清除之前的防抖定时器
  if (debounceTimers.value[pipelineId]) {
    clearTimeout(debounceTimers.value[pipelineId]);
  }

  // 设置防抖定时器（500ms）
  debounceTimers.value[pipelineId] = setTimeout(async () => {
    // 保存要触发的流水线
    manualRunPipeline.value = pipeline;
    manualRunSelectedBranch.value = makeManualRunRefValue("branch", pipeline.branch ||""); // 默认使用配置的分支

    // 调试日志：初始化时的值
    console.log("🔍 runPipeline 初始化:");
    console.log("   - pipeline.branch:", pipeline.branch);
    console.log("   - manualRunSelectedBranch.value:",
      manualRunSelectedBranch.value
    );

    // 加载可用分支列表
    await loadBranchesForManualRun(pipeline);

    // 调试日志：加载分支列表后的值
    console.log("🔍 加载分支列表后:");
    console.log("   - manualRunSelectedBranch.value:",
      manualRunSelectedBranch.value
    );
    console.log("   - manualRunBranches.value:", manualRunBranches.value);

    // 显示分支选择模态框
    showManualRunModal.value = true;

    delete debounceTimers.value[pipelineId];
  }, 500);
}

async function loadBranchesForManualRun(pipeline, forceRefresh = false) {
  loadingManualRunBranches.value = true;
  manualRunTags.value = [];

  try {
    // 如果不是强制刷新，优先从gitSources中获取分支列表
    if (!forceRefresh) {
      if (pipeline.source_id) {
        const source = gitSources.value.find(
          (s) => s.source_id === pipeline.source_id
        );
        if (
          source &&
          ((source.branches && source.branches.length > 0) ||
            (pipeline.tag_build_enabled && source.tags && source.tags.length > 0))
        ) {
          manualRunBranches.value = [...(source.branches || [])];
          manualRunTags.value = pipeline.tag_build_enabled ? [...(source.tags || [])] : [];
          loadingManualRunBranches.value = false;
          return;
        }
      }

      // 如果没有source_id，尝试通过git_url查找
      if (pipeline.git_url) {
        const source = gitSources.value.find(
          (s) => s.git_url === pipeline.git_url
        );
        if (
          source &&
          ((source.branches && source.branches.length > 0) ||
            (pipeline.tag_build_enabled && source.tags && source.tags.length > 0))
        ) {
          manualRunBranches.value = [...(source.branches || [])];
          manualRunTags.value = pipeline.tag_build_enabled ? [...(source.tags || [])] : [];
          loadingManualRunBranches.value = false;
          return;
        }
      }
    }

    // 强制刷新或缓存中没有时，从API获取分支列表
    if (pipeline.source_id) {
      // 强制刷新时，添加refresh参数从Git仓库拉取最新分支
      const params = forceRefresh ? { refresh: true } : {};
      const res = await axios.get(
        `/api/git-sources/${pipeline.source_id}/branches`,
        { params }
      );
      if (res.data && res.data.branches) {
        manualRunBranches.value = res.data.branches;
        manualRunTags.value = pipeline.tag_build_enabled ? res.data.tags || [] : [];
        // 更新gitSources中的分支列表
        const source = gitSources.value.find(
          (s) => s.source_id === pipeline.source_id
        );
        if (source) {
          source.branches = res.data.branches;
          source.tags = res.data.tags || [];
        }
      }
    } else if (pipeline.git_url) {
      // 如果没有source_id但有git_url，尝试通过git_url获取
      try {
        const params = forceRefresh
          ? { git_url: pipeline.git_url, refresh: true }
          : { git_url: pipeline.git_url };
        const res = await axios.get("/api/git-sources", { params });
        if (res.data && res.data.length > 0 && res.data[0].branches) {
          manualRunBranches.value = res.data[0].branches;
          manualRunTags.value = pipeline.tag_build_enabled ? res.data[0].tags || [] : [];
        }
      } catch (error) {
        console.error("通过git_url获取分支列表失败:", error);
      }
    }

    // 如果还是没有分支，至少显示配置的分支
    if (manualRunBranches.value.length === 0 && pipeline.branch) {
      manualRunBranches.value = [pipeline.branch];
    }
    if (!pipeline.tag_build_enabled) {
      manualRunTags.value = [];
    }
  } catch (error) {
    console.error("加载分支列表失败:", error);
    // 如果加载失败，至少显示配置的分支
    if (pipeline.branch) {
      manualRunBranches.value = [pipeline.branch];
    }
    manualRunTags.value = [];
  } finally {
    loadingManualRunBranches.value = false;
  }
}

async function refreshManualRunBranches() {
  if (!manualRunPipeline.value) {
    return;
  }

  loadingManualRunBranches.value = true;

  try {
    const pipeline = manualRunPipeline.value;

    // 使用 verify-git-repo API 获取最新分支列表（强制刷新）
    const gitUrl = pipeline.git_url;
    const sourceId = pipeline.source_id || null;

    // 清除缓存，强制从Git仓库拉取
    if (sourceId) {
      clearGitCache(gitUrl, sourceId);
    } else {
      clearGitCache(gitUrl, null);
    }

    // 调用 verify-git-repo API 获取最新分支列表
    const response = await axios.post("/api/verify-git-repo", {
      git_url: gitUrl,
      source_id: sourceId,
    });

    if (response.data && response.data.branches) {
      manualRunBranches.value = response.data.branches || [];
      manualRunTags.value = pipeline.tag_build_enabled ? response.data.tags || [] : [];

      // 更新gitSources中的分支列表缓存
      if (sourceId) {
        const source = gitSources.value.find((s) => s.source_id === sourceId);
        if (source) {
          source.branches = response.data.branches;
          source.tags = response.data.tags || [];
          source.default_branch = response.data.default_branch || null;
        }
      }

      // 更新本地缓存
      if (response.data.branches || response.data.tags) {
        setGitCache(gitUrl, sourceId, {
          branches: response.data.branches || [],
          tags: response.data.tags || [],
          default_branch: response.data.default_branch || null,
        });
      }
    } else {
      // 如果API返回没有分支，至少显示配置的分支
      if (pipeline.branch) {
        manualRunBranches.value = [pipeline.branch];
      } else {
        manualRunBranches.value = [];
      }
      manualRunTags.value = [];
    }
  } catch (error) {
    console.error("刷新分支列表失败:", error);
    const errorMsg =
      error.response?.data?.detail ||
      error.message ||"刷新分支列表失败，请稍后重试";
    toastInfo(errorMsg);

    // 如果刷新失败，至少显示配置的分支
    if (manualRunPipeline.value && manualRunPipeline.value.branch) {
      manualRunBranches.value = [manualRunPipeline.value.branch];
    } else {
      manualRunBranches.value = [];
    }
    manualRunTags.value = [];
  } finally {
    loadingManualRunBranches.value = false;
  }
}

async function confirmManualRun() {
  // 调试日志：检查选择的分支
  console.log("🔍 confirmManualRun 开始:");
  console.log("   - manualRunSelectedBranch.value:",
    manualRunSelectedBranch.value
  );
  console.log("   - manualRunSelectedBranch.value类型:",
    typeof manualRunSelectedBranch.value
  );
  console.log("   - manualRunSelectedBranch.value长度:",
    manualRunSelectedBranch.value?.length
  );
  console.log("   - manualRunPipeline.value:", manualRunPipeline.value);
  console.log("   - manualRunPipeline.value.branch:",
    manualRunPipeline.value?.branch
  );

  if (!manualRunSelectedBranch.value) {
    toastError("请选择分支或标签");
    return;
  }

  const pipeline = manualRunPipeline.value;
  const pipelineId = pipeline.pipeline_id;

  // 重要：在关闭模态框之前，先保存选择的引用值
  const selectedRef = parseManualRunRefValue(manualRunSelectedBranch.value);
  const selectedBranch = selectedRef.name;
  const selectedRefType = selectedRef.type ==="tag" ?"tag" :"branch";
  const selectedRefLabel = selectedRefType ==="tag" ?"标签" :"分支";

  // 调试日志：确认要发送的分支
  console.log("🔍 准备发送请求:");
  console.log("   - 选择的引用类型:", selectedRefType);
  console.log("   - 选择的引用名称:", selectedBranch);
  console.log("   - 流水线默认分支:", pipeline.branch);
  console.log("   - 是否相同:", selectedBranch === pipeline.branch);

  // 显示确认对话框，提示排队信息
  const queueInfo =
    pipeline.queue_length > 0
      ? `\n当前已有 ${pipeline.queue_length} 个任务在排队`
      :"";
  const runningInfo =
    pipeline.current_task_status ==="running" ||
    pipeline.current_task_status ==="pending"
      ?"\n当前有任务正在运行，新任务将加入队列"
      :"";

  if (!(await showConfirm({ message: `确定要运行流水线"${pipeline.name}" 吗？\n${selectedRefLabel}: ${selectedBranch}${queueInfo}${runningInfo}` }))) {
    return;
  }

  // 关闭模态框（会清空 manualRunSelectedBranch.value，所以要先保存）
  closeManualRunModal();

  running.value = pipelineId;
  try {
    // 调试日志：检查前端发送的分支参数
    console.log("🔍 前端发送请求:");
    console.log("   - 保存的引用值:", selectedBranch);
    console.log("   - manualRunSelectedBranch.value (已清空):",
      manualRunSelectedBranch.value
    );
    console.log("   - pipelineId:", pipelineId);
    const runPayload =
      selectedRefType ==="tag"
        ? { ref_type:"tag", ref_name: selectedBranch }
        : { branch: selectedBranch, ref_type:"branch", ref_name: selectedBranch };
    console.log("   - 请求体:", runPayload);

    // 调用API时传递分支参数（使用保存的值，而不是 manualRunSelectedBranch.value）
    const res = await axios.post(`/api/pipelines/${pipelineId}/run`, runPayload);

    // 调试日志：检查后端返回的分支
    console.log("🔍 后端返回响应:");
    console.log("   - res.data.branch:", res.data.branch);
    console.log("   - res.data:", res.data);

    // 检查任务状态
    if (res.data.status ==="queued") {
      // 任务已加入队列
      const queueInfo = res.data.queue_length
        ? `（队列位置: ${res.data.queue_length}）`
        :"";
      toastSuccess(`流水线已加入队列！${queueInfo}\n${selectedRefLabel}: ${
          res.data.ref_name || res.data.branch || selectedBranch
        }`);
      // 发送事件通知任务管理页面刷新（队列中的任务也会创建pending状态的任务）
      if (res.data.task_id) {
        window.dispatchEvent(
          new CustomEvent("taskCreated", {
            detail: {
              task_id: res.data.task_id,
              task_type:"pipeline",
              pipeline_name: pipeline.name,
            },
          })
        );
      }
    } else if (res.data.task_id) {
      // 任务立即运行
      toastSuccess(`流水线已启动！\n任务 ID: ${res.data.task_id}\n${selectedRefLabel}: ${
          res.data.ref_name || res.data.branch || selectedBranch
        }`);
      // 发送事件通知任务管理页面刷新
      window.dispatchEvent(
        new CustomEvent("taskCreated", {
          detail: {
            task_id: res.data.task_id,
            task_type:"pipeline",
            pipeline_name: pipeline.name,
          },
        })
      );
    }
    // 刷新流水线列表（更新触发次数和时间）
    loadPipelines();
  } catch (error) {
    console.error("运行流水线失败:", error);
    const errorMsg = error.response?.data?.detail ||"运行流水线失败";

    // 如果是409冲突（已有任务运行），说明任务已加入队列
    if (error.response?.status === 409) {
      toastSuccess(`流水线已加入队列！\n${errorMsg}`);
      loadPipelines();
    } else {
      toastInfo(errorMsg);
    }
  } finally {
    running.value = null;
  }
}

function handleBranchChange(e) {
  const newValue = e.target.value;
  console.log("🔍 选择框change事件:");
  console.log("   - 新值:", newValue);
  console.log("   - manualRunSelectedBranch (ref对象):",
    manualRunSelectedBranch
  );
  // v-model 已经自动更新了 manualRunSelectedBranch.value，这里只记录日志
  // 使用 nextTick 确保 v-model 已经更新
  setTimeout(() => {
    console.log("   - manualRunSelectedBranch.value (更新后):",
      manualRunSelectedBranch.value
    );
  }, 0);
}

function closeManualRunModal() {
  showManualRunModal.value = false;
  manualRunPipeline.value = null;
  manualRunSelectedBranch.value ="";
  manualRunBranches.value = [];
  manualRunTags.value = [];
  loadingManualRunBranches.value = false;
}

async function copyTextWithFeedback(text, label, event) {
  if (!text) return;

  const success = await copyToClipboard(text);
  if (success) {
    const actionButton = event?.target?.closest?.("button");
    if (actionButton) {
      const originalHTML = actionButton.innerHTML;
      actionButton.textContent = "已复制";
      setTimeout(() => {
        actionButton.innerHTML = originalHTML;
      }, 1000);
    }
  } else {
    console.error("复制失败");
    toastError(`复制${label}失败`);
  }
}

async function loadGitSources() {
  const team = teamStore.activeTeamId;
  gitSources.value = [];
  try {
    const { data } = await axios.get("/api/git-sources");
    if (team === teamStore.activeTeamId) gitSources.value = data.sources || [];
  } catch (error) {
    toastApiError(error, "加载数据源失败");
  }
}

async function loadProjectTypes() {
  projectTypesList.value = await getProjectTypes();
}

function formatGitUrl(url) {
  if (!url) return"";
  // 简化显示
  return url.replace("https://","").replace("http://","").replace(".git","");
}

function formatDateTime(isoString) {
  if (!isoString) return"";
  const date = new Date(isoString);

  // 格式：YYYY-MM-DD HH:mm:ss
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2,"0");
  const day = String(date.getDate()).padStart(2,"0");
  const hours = String(date.getHours()).padStart(2,"0");
  const minutes = String(date.getMinutes()).padStart(2,"0");
  const seconds = String(date.getSeconds()).padStart(2,"0");

  return `${year}-${month}-${day} ${hours}:${minutes}:${seconds}`;
}

function openPipelinePermission(pipeline) {
  permissionPipeline.value = pipeline;
  permissionDialogOpen.value = true;
}

function showHistory(pipeline) {
  const id = pipeline.pipeline_id || pipeline.id;
  if (!id) {
    toastError("无法获取流水线 ID");
    return;
  }
  router.push({
    name:"pipeline-history",
    params: { pipelineId: id },
  });
}

function isLastBuildRunning(pipeline) {
  return (
    pipeline.last_build &&
    (pipeline.last_build.status ==="running" ||
      pipeline.last_build.status ==="pending")
  );
}
</script>

<style scoped>
.pipeline-panel {
  padding: 1rem;
  max-width: 100%;
  min-width: 0;
  overflow-x: hidden;
  box-sizing: border-box;
}





/* 卡片操作按钮：桌面单行，移动端可换行 */



/* 响应式调整 */
@media (max-width: 767px) {

  .pipeline-panel {
    padding: 0;
  }

  .pipeline-toolbar h5 {
    font-size: 1rem;
  }

  .pipeline-toolbar-actions {
    width: 100%;
  }

  .pipeline-toolbar-actions > * {
    flex: 1 1 100%;
    min-width: 0;
    justify-content: center;
  }

  .pipeline-card-badges {
    flex-direction: column;
    align-items: flex-start;
    gap: 0.375rem;
  }

  .pipeline-build-header {
    flex-direction: column;
    align-items: flex-start;
    gap: 0.375rem;
  }

  .pipeline-build-header > div {
    flex-wrap: wrap;
    gap: 0.25rem;
  }

  .pipeline-build-meta {
    flex-direction: column;
    align-items: flex-start;
    gap: 0.25rem;
    margin-left: 0 !important;
  }



  .pipeline-panel > .fixed.inset-0 {
    padding: 0.5rem;
    align-items: flex-end;
  }

  .pipeline-panel > .fixed.inset-0 > .relative {
    max-width: 100%;
  }

  .pipeline-panel .dialog-title {
    font-size: 0.9375rem;
    line-height: 1.35;
    word-break: break-word;
  }

  .pipeline-panel .pipeline-tabs {
    flex-wrap: nowrap;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: thin;
    margin-left: -0.25rem;
    margin-right: -0.25rem;
    padding-bottom: 0.25rem;
  }

  .pipeline-panel .pipeline-tabs .pipeline-tab {
    white-space: nowrap;
    font-size: 0.75rem;
    padding: 0.375rem 0.5rem;
  }

  .pipeline-dialog-footer {
    flex-direction: column-reverse;
    align-items: stretch;
  }

  .pipeline-dialog-footer > * {
    width: 100%;
    justify-content: center;
  }

  .pipeline-panel .flex.justify-between.items-center {
    flex-direction: column;
    align-items: flex-start;
    gap: 0.5rem;
  }







  .pipeline-json-editor :deep(.cm-editor) {
    height: min(500px, 42vh) !important;
    min-height: 220px;
  }

  .pipeline-json-editor :deep(.cm-scroller) {
    max-height: 42vh;
  }
}
</style>
