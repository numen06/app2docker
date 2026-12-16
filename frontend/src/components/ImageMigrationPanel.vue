<template>
  <div class="image-migration-panel min-w-0">
    <PageToolbar title="镜像迁移" icon="right-left">
      <template #actions>
        <Button
          variant="outline"
          size="sm"
          class="w-full min-h-11 sm:w-auto"
          :disabled="loading"
          @click="loadTasks"
        >
          <AppIcon name="sync-alt" />
          刷新
        </Button>
        <Button size="sm" class="w-full min-h-11 sm:w-auto" @click="openCreateDialog">
          <AppIcon  name="plus" />
          新建迁移
        </Button>
        <Button
          variant="outline"
          size="sm"
          class="w-full min-h-11 sm:w-auto"
          @click="openTagRequestDialog"
        >
          <AppIcon name="tag" />
          申请打标
        </Button>
      </template>
    </PageToolbar>

    <p class="mb-4 text-sm text-muted-foreground">
      选择源/目标仓库；镜像前缀默认取自仓库配置，可在任务中修改。填写路径与标签，支持常用定时或自定义 Cron。
    </p>

    <div v-if="loading && !tasks.length" class="flex justify-center py-12 text-muted-foreground">
      <AppIcon  name="spinner" class="mr-2" spin /> 加载中…
    </div>

    <EmptyState
      v-else-if="!tasks.length"
      message='暂无迁移任务，点击「新建迁移」创建'
      icon="right-left"
    />

    <template v-else>
      <div class="space-y-3 md:hidden">
        <div
          v-for="task in tasks"
          :key="`mobile-${task.task_id}`"
          class="rounded-lg border border-border bg-slate-50/50 p-3"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0 flex-1 font-medium text-foreground">
              {{ task.task_name ||"未命名任务" }}
            </div>
            <Badge v-if="task.status === 'idle'" variant="default" class="shrink-0">空闲</Badge>
            <Badge v-else-if="task.status === 'pending'" class="shrink-0">
              <AppIcon  name="clock" class="mr-1" />排队
            </Badge>
            <Badge v-else-if="task.status === 'running'" variant="info" class="shrink-0">
              <AppIcon  name="spinner" class="mr-1" spin />迁移中
            </Badge>
            <Badge v-else-if="task.status === 'completed'" variant="success" class="shrink-0">成功</Badge>
            <Badge v-else-if="task.status === 'failed'" variant="danger" class="shrink-0">失败</Badge>
            <Badge v-else-if="task.status === 'stopped'" variant="warning" class="shrink-0">已停止</Badge>
            <Badge v-else class="shrink-0">{{ task.status }}</Badge>
          </div>
          <dl class="mt-2 grid grid-cols-[4.5rem_1fr] gap-x-2 gap-y-1.5 text-xs text-muted-foreground">
            <dt class="text-muted-foreground">源镜像</dt>
            <dd><code class="break-all text-foreground">{{ task.source_image }}</code></dd>
            <dt class="text-muted-foreground">目标</dt>
            <dd><code class="break-all text-foreground">{{ task.target_image }}</code></dd>
            <template v-if="task.approval_request_id">
              <dt class="text-muted-foreground">审核</dt>
              <dd>
                <Badge :variant="approvalStatusVariant(task.approval_status)">
                  {{ approvalStatusLabel(task.approval_status) }}
                </Badge>
                <span v-if="task.approval_review_note" class="ml-1 text-muted-foreground">
                  {{ task.approval_review_note }}
                </span>
              </dd>
            </template>
            <dt class="text-muted-foreground">创建人</dt>
            <dd>{{ taskCreatorLabel(task) }}</dd>
            <dt class="text-muted-foreground">定时</dt>
            <dd>
              <span v-if="task.schedule_enabled && task.schedule_cron">
                {{ cronPresetLabel(task.schedule_cron) }}
                <code class="mt-0.5 block break-all text-muted-foreground">{{ task.schedule_cron }}</code>
              </span>
              <span v-else>仅手动</span>
            </dd>
            <dt class="text-muted-foreground">执行</dt>
            <dd>{{ task.run_count || 0 }} 次 · {{ formatTime(task.last_run_at) }}</dd>
          </dl>
          <p
            v-if="task.error && task.status === 'failed'"
            class="mt-2 break-words text-xs text-red-600"
          >
            {{ task.error }}
          </p>
          <div class="mt-3 flex flex-wrap gap-2 border-t border-border pt-3">
            <Button
              size="sm"
              variant="outline"
              class="min-h-11 flex-1 sm:flex-none"
              :disabled="task.status === 'running' || task.status === 'pending' || executingId === task.task_id"
              @click="executeTask(task)"
            >
              <AppIcon  name="play" class="mr-1" />执行
            </Button>
            <Button
              v-if="canSetMigrationSchedule && task.schedule_cron"
              size="sm"
              variant="outline"
              class="min-h-11"
              @click="toggleSchedule(task)"
            >
              <AppIcon :name="task.schedule_enabled ? 'pause' : 'clock'" />
            </Button>
            <Button
              v-if="task.status === 'running' || task.status === 'pending'"
              size="sm"
              variant="outline"
              class="min-h-11"
              @click="stopTask(task)"
            >
              <AppIcon  name="stop" />
            </Button>
            <Button
              v-if="!task.approval_request_id"
              size="sm"
              variant="outline"
              class="min-h-11"
              :disabled="task.status === 'running'"
              title="复制任务"
              @click="openCopyDialog(task)"
            >
              <AppIcon  name="copy" />
            </Button>
            <Button
              v-if="!task.approval_request_id"
              size="sm"
              variant="outline"
              class="min-h-11"
              :disabled="task.status === 'running'"
              @click="openEditDialog(task)"
            >
              <AppIcon  name="edit" />
            </Button>
            <Button
              size="sm"
              variant="destructive"
              class="min-h-11"
              :disabled="task.status === 'running'"
              @click="deleteTask(task)"
            >
              <AppIcon  name="trash" />
            </Button>
          </div>
        </div>
      </div>

      <div class="hidden overflow-x-auto rounded-lg border border-border md:block">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>任务名称</TableHead>
            <TableHead>源镜像</TableHead>
            <TableHead>目标镜像</TableHead>
            <TableHead>创建人</TableHead>
            <TableHead>状态</TableHead>
            <TableHead>定时</TableHead>
            <TableHead>执行次数</TableHead>
            <TableHead>上次执行</TableHead>
            <TableHead class="text-end">操作</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow v-for="task in tasks" :key="task.task_id">
            <TableCell class="font-medium">{{ task.task_name ||"-" }}</TableCell>
            <TableCell>
              <code class="text-xs">{{ task.source_image }}</code>
            </TableCell>
            <TableCell>
              <code class="text-xs">{{ task.target_image }}</code>
              <div v-if="task.approval_request_id" class="mt-1 flex flex-wrap items-center gap-1 text-xs">
                <Badge :variant="approvalStatusVariant(task.approval_status)">
                  {{ approvalTypeLabel(task.approval_request_type) }} · {{ approvalStatusLabel(task.approval_status) }}
                </Badge>
                <span
                  v-if="task.approval_review_note"
                  class="max-w-[12rem] truncate text-muted-foreground"
                  :title="task.approval_review_note"
                >
                  {{ task.approval_review_note }}
                </span>
              </div>
            </TableCell>
            <TableCell class="text-sm text-muted-foreground">
              <span
                class="inline-flex max-w-[6.5rem] items-center gap-1 truncate"
                :title="taskCreatorLabel(task)"
              >
                <AppIcon
                  :name="task.created_by ? 'user' : 'users'"
                  class="shrink-0 text-muted-foreground"
                />
                <span class="truncate">{{ taskCreatorLabel(task) }}</span>
              </span>
            </TableCell>
            <TableCell>
              <Badge v-if="task.status === 'idle'" variant="default">空闲</Badge>
              <Badge v-else-if="task.status === 'pending'">
                <AppIcon  name="clock" class="mr-1" />排队中
              </Badge>
              <Badge v-else-if="task.status === 'running'" variant="info">
                <AppIcon  name="spinner" class="mr-1" spin />迁移中
              </Badge>
              <Badge v-else-if="task.status === 'completed'" variant="success">成功</Badge>
              <Badge v-else-if="task.status === 'failed'" variant="danger">失败</Badge>
              <Badge v-else-if="task.status === 'stopped'" variant="warning">已停止</Badge>
              <span v-else>{{ task.status }}</span>
            </TableCell>
            <TableCell class="text-sm">
              <span v-if="task.schedule_enabled && task.schedule_cron">
                <AppIcon  name="clock" class="text-blue-500 mr-1" />
                <span>{{ cronPresetLabel(task.schedule_cron) }}</span>
                <code class="ml-1 text-xs text-muted-foreground">{{ task.schedule_cron }}</code>
              </span>
              <span v-else class="text-muted-foreground">仅手动</span>
            </TableCell>
            <TableCell>{{ task.run_count || 0 }}</TableCell>
            <TableCell class="text-sm text-muted-foreground">
              <div v-if="task.last_run_at">{{ formatTime(task.last_run_at) }}</div>
              <div v-if="task.last_run_status" class="text-xs">
                {{ task.last_run_status ==="completed" ?"成功" : task.last_run_status ==="failed" ?"失败" :"" }}
              </div>
              <span v-if="!task.last_run_at">-</span>
            </TableCell>
            <TableCell class="text-end">
              <div class="flex flex-wrap justify-end gap-1">
                <Button
                  v-if="!task.approval_request_id"
                  size="sm"
                  variant="outline"
                  :disabled="task.status === 'running' || task.status === 'pending' || executingId === task.task_id"
                  title="立即执行"
                  @click="executeTask(task)"
                >
                  <AppIcon  name="play" />
                </Button>
                <Button
                  v-if="canSetMigrationSchedule && task.schedule_cron"
                  size="sm"
                  variant="outline"
                  :title="task.schedule_enabled ? '禁用定时' : '启用定时'"
                  @click="toggleSchedule(task)"
                >
                  <AppIcon :name="task.schedule_enabled ? 'pause' : 'clock'" />
                </Button>
                <Button
                  v-if="task.status === 'running' || task.status === 'pending'"
                  size="sm"
                  variant="outline"
                  @click="stopTask(task)"
                >
                  <AppIcon  name="stop" />
                </Button>
                <Button
                  v-if="!task.approval_request_id"
                  size="sm"
                  variant="outline"
                  :disabled="task.status === 'running'"
                  title="复制任务"
                  @click="openCopyDialog(task)"
                >
                  <AppIcon  name="copy" />
                </Button>
                <Button
                  v-if="!task.approval_request_id"
                  size="sm"
                  variant="outline"
                  :disabled="task.status === 'running'"
                  @click="openEditDialog(task)"
                >
                  <AppIcon  name="edit" />
                </Button>
                <Button
                  size="sm"
                  variant="destructive"
                  :disabled="task.status === 'running'"
                  @click="deleteTask(task)"
                >
                  <AppIcon  name="trash" />
                </Button>
              </div>
              <div
                v-if="task.error && task.status === 'failed'"
                class="mt-1 max-w-xs truncate text-left text-xs text-red-600"
                :title="task.error"
              >
                {{ task.error }}
              </div>
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
      </div>
    </template>

    <FormDialog
      v-model="showDialog"
      :title="dialogTitle"
      icon="right-left"
      size="lg"
    >
      <form class="space-y-4" @submit.prevent="saveTask">
        <div
          v-if="!registries.length"
          class="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
        >
          请先在「资源与模板 → 镜像仓库」中配置源/目标仓库及认证信息。
        </div>
        <div class="space-y-2">
          <Label>任务名称</Label>
          <Input v-model="form.task_name" type="text" placeholder="例如：nginx 同步到内网" />
        </div>

        <!-- 源仓库 -->
        <div class="rounded-lg border border-border bg-muted/50 p-3 space-y-3">
          <h4 class="text-sm font-semibold text-foreground">
            <AppIcon  name="download" class="mr-1 text-primary" /> 源仓库
          </h4>
          <div class="space-y-2">
            <Label>镜像仓库 <span class="text-red-600">*</span></Label>
            <NativeSelect v-model="form.source_registry_name" required @change="onSourceRegistryChange">
              <option value="" disabled>请选择源仓库</option>
              <option v-for="reg in registries" :key="reg.registry_id || reg.name" :value="reg.name">
                {{ reg.name }}{{ reg.active ?" (激活)" :"" }}
              </option>
            </NativeSelect>
          </div>
          <div v-if="sourceReg" class="rounded-md border border-border bg-background px-3 py-2 text-sm">
            <span class="text-xs text-muted-foreground">仓库地址</span>
            <div class="font-mono text-foreground">{{ sourceReg.registry ||"docker.io" }}</div>
          </div>
          <div class="space-y-2">
            <Label>镜像前缀</Label>
            <Input
              v-model="form.source_image_prefix"
              class="font-mono text-sm"
              :placeholder="sourcePrefixPlaceholder"
            />
            <p class="text-xs text-muted-foreground">
              默认取自仓库配置，可按本任务修改；留空则使用仓库默认前缀或地址拼接
            </p>
          </div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-12">
            <div class="space-y-2 sm:col-span-8">
              <Label>镜像路径 <span class="text-red-600">*</span></Label>
              <Input
                v-model="form.source_image_path"
                required
                :placeholder="sourcePathPlaceholder"
                @input="onSourceImagePathInput"
                @paste="onSourceImagePaste"
              />
              <p class="text-xs text-muted-foreground">仅填路径部分，不含前缀；粘贴完整镜像名会自动拆分</p>
            </div>
            <div class="space-y-2 sm:col-span-4">
              <Label>标签</Label>
              <Input v-model="form.source_tag" type="text" @input="syncTargetFromSource" />
            </div>
          </div>
          <div class="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
            <p v-if="sourcePreview" class="min-w-0 text-xs text-muted-foreground sm:flex-1">
              完整源镜像：<code class="mt-0.5 block break-all rounded bg-muted px-1 py-0.5">{{ sourcePreview }}</code>
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              class="min-h-11 w-full shrink-0 sm:w-auto"
              :disabled="!canTestSourceImage || testingSource"
              @click="testSourceImage"
            >
              <AppIcon name="vial" />
              {{ testingSource ?"检测中…" :"测试源镜像" }}
            </Button>
          </div>
          <AlertBanner
            v-if="sourceTestResult"
            class="mt-0!"
            :message="sourceTestResult.message"
            :variant="sourceTestResult.success ? 'success' : 'danger'"
          />
          <ul
            v-if="sourceTestResult?.suggestions?.length"
            class="list-inside list-disc text-xs text-muted-foreground"
          >
            <li v-for="(s, idx) in sourceTestResult.suggestions" :key="idx">{{ s }}</li>
          </ul>
        </div>

        <!-- 目标仓库 -->
        <div class="rounded-lg border border-border bg-muted/50 p-3 space-y-3">
          <h4 class="text-sm font-semibold text-foreground">
            <AppIcon  name="upload" class="mr-1 text-green-600" /> 目标仓库
          </h4>
          <div class="space-y-2">
            <Label>镜像仓库 <span class="text-red-600">*</span></Label>
            <NativeSelect v-model="form.target_registry_name" required @change="onTargetRegistryChange">
              <option value="" disabled>请选择目标仓库</option>
              <option v-for="reg in registries" :key="'t-' + (reg.registry_id || reg.name)" :value="reg.name">
                {{ reg.name }}{{ reg.active ?" (激活)" :"" }}
              </option>
            </NativeSelect>
          </div>
          <div v-if="targetReg" class="rounded-md border border-border bg-background px-3 py-2 text-sm">
            <span class="text-xs text-muted-foreground">仓库地址</span>
            <div class="font-mono text-foreground">{{ targetReg.registry ||"docker.io" }}</div>
          </div>
          <div class="space-y-2">
            <Label>镜像前缀</Label>
            <Input
              v-model="form.target_image_prefix"
              class="font-mono text-sm"
              :placeholder="targetPrefixPlaceholder"
            />
            <p class="text-xs text-muted-foreground">
              默认取自仓库配置，可按本任务修改；留空则使用仓库默认前缀或地址拼接
            </p>
          </div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-12">
            <div class="space-y-2 sm:col-span-8">
              <Label>镜像路径 <span class="text-red-600">*</span></Label>
              <Input
                v-model="form.target_image_path"
                required
                :placeholder="targetPathPlaceholder"
              />
            </div>
            <div class="space-y-2 sm:col-span-4">
              <Label>标签</Label>
              <Input v-model="form.target_tag" type="text" />
            </div>
          </div>
          <p v-if="targetPreview" class="text-xs text-muted-foreground">
            完整目标镜像：<code class="mt-0.5 block break-all rounded bg-muted px-1 py-0.5">{{ targetPreview }}</code>
          </p>
        </div>

        <!-- 定时 -->
        <div
          v-if="canSetMigrationSchedule"
          class="rounded-lg border border-border p-3 space-y-3"
        >
          <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <Label class="mb-0!">定时执行</Label>
            <UiLabel class="flex min-h-11 items-center gap-2 text-sm">
              <UiCheckbox v-model="form.schedule_enabled" type="checkbox" class="h-5 w-5 rounded" />
              启用定时
            </UiLabel>
          </div>
          <template v-if="form.schedule_enabled">
            <div class="space-y-2">
              <Label>常用周期</Label>
              <NativeSelect v-model="cronPresetKey" @change="applyCronPreset">
                <option v-for="p in CRON_PRESETS" :key="p.key" :value="p.key">
                  {{ p.label }}
                </option>
              </NativeSelect>
            </div>
            <div class="space-y-2">
              <Label>Cron 表达式</Label>
              <Input
                v-model="form.schedule_cron"
                class="font-mono text-sm"
                placeholder="0 2 * * *"
                @input="onCronManualInput"
              />
              <p class="text-xs text-muted-foreground">
                分 时 日 月 周；也可从上方选择常用周期后微调。示例：
                <code>*/30 * * * *</code> 每30分钟，
                <code>0 2 * * *</code> 每天2点
              </p>
            </div>
          </template>
          <p v-else class="text-xs text-muted-foreground">未启用时仅支持手动「立即执行」。</p>
        </div>

        <UiLabel v-if="!editingTaskId" class="flex min-h-11 items-center gap-2 text-sm text-foreground">
          <UiCheckbox v-model="form.execute_now" type="checkbox" class="h-5 w-5 rounded" />
          保存后立即执行一次
        </UiLabel>
      </form>
      <template #footer>
        <Button variant="outline" type="button" class="w-full sm:w-auto" @click="showDialog = false">
          取消
        </Button>
        <Button
          type="button"
          class="w-full sm:w-auto"
          :disabled="saving || !registries.length"
          @click="saveTask"
        >
          <AppIcon  name="save" />
          {{ saving ?"保存中…" :"保存" }}
        </Button>
      </template>
    </FormDialog>

    <FormDialog
      v-model="showTagRequestDialog"
      title="申请镜像打标"
      icon="tag"
      size="md"
    >
      <form class="space-y-4" @submit.prevent="submitTagRequest">
        <AlertBanner
          message="提交后将进入团队申请中心，团队管理员同意后会立即执行打标。"
        />
        <div class="space-y-2">
          <Label>镜像仓库 <span class="text-red-600">*</span></Label>
          <NativeSelect v-model="tagRequestForm.registry_name" required>
            <option value="" disabled>请选择镜像仓库</option>
            <option v-for="reg in registries" :key="'tag-' + (reg.registry_id || reg.name)" :value="reg.name">
              {{ reg.name }}{{ reg.active ? " (激活)" : "" }}
            </option>
          </NativeSelect>
        </div>
        <div class="space-y-2">
          <Label>镜像名 <span class="text-red-600">*</span></Label>
          <Input
            v-model="tagRequestForm.image_name"
            class="font-mono text-sm"
            placeholder="namespace/app"
            required
          />
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div class="space-y-2">
            <Label>源标签 <span class="text-red-600">*</span></Label>
            <Input v-model="tagRequestForm.source_tag" class="font-mono text-sm" required />
          </div>
          <div class="space-y-2">
            <Label>目标标签 <span class="text-red-600">*</span></Label>
            <Input v-model="tagRequestForm.target_tag" class="font-mono text-sm" required />
          </div>
        </div>
        <div
          v-if="tagSourcePreview || tagTargetPreview"
          class="rounded-md border border-border bg-muted/50 px-3 py-2 text-xs text-muted-foreground"
        >
          <div v-if="tagSourcePreview">
            源镜像地址：<code class="break-all text-foreground">{{ tagSourcePreview }}</code>
          </div>
          <div v-if="tagTargetPreview" class="mt-1">
            目标镜像地址：<code class="break-all text-foreground">{{ tagTargetPreview }}</code>
          </div>
        </div>
        <UiLabel class="flex min-h-11 items-center gap-2 text-sm text-foreground">
          <UiCheckbox v-model="tagRequestForm.allow_overwrite" type="checkbox" class="h-5 w-5 rounded" />
          允许覆盖已存在的目标标签
        </UiLabel>
        <AlertBanner
          v-if="tagRequestForm.allow_overwrite"
          message="覆盖标签会影响使用该标签拉取镜像的环境，请确认目标标签可以被替换。"
          variant="warning"
        />
      </form>
      <template #footer>
        <Button variant="outline" type="button" class="w-full sm:w-auto" @click="showTagRequestDialog = false">
          取消
        </Button>
        <Button
          type="button"
          class="w-full sm:w-auto"
          :disabled="tagRequestSaving || !registries.length"
          @click="submitTagRequest"
        >
          <AppIcon v-if="tagRequestSaving" name="spinner" spin />
          提交申请
        </Button>
      </template>
    </FormDialog>
  </div>
</template>

<script setup>
import { toastSuccess, toastError, toastApiError } from "@/utils/notify";
import { showConfirm } from "@/composables/useConfirm";
import axios from "axios";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useTeamStore } from "@/stores/team";
import PageToolbar from "@/components/ui/PageToolbar.vue";
import EmptyState from "@/components/ui/EmptyState.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import Button from "@/components/ui/button/Button.vue";
import Badge from "@/components/ui/badge/Badge.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";
import NativeSelect from "@/components/ui/select/NativeSelect.vue";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import Table from "@/components/ui/table/Table.vue";
import TableHeader from "@/components/ui/table/TableHeader.vue";
import TableBody from "@/components/ui/table/TableBody.vue";
import TableRow from "@/components/ui/table/TableRow.vue";
import TableHead from "@/components/ui/table/TableHead.vue";
import TableCell from "@/components/ui/table/TableCell.vue";

const CRON_PRESETS = [
  { key:"custom", label:"自定义（手动输入）", cron:"" },
  { key:"30m", label:"每 30 分钟", cron:"*/30 * * * *" },
  { key:"1h", label:"每小时", cron:"0 * * * *" },
  { key:"2h", label:"每 2 小时", cron:"0 */2 * * *" },
  { key:"6h", label:"每 6 小时", cron:"0 */6 * * *" },
  { key:"daily0", label:"每天 0:00", cron:"0 0 * * *" },
  { key:"daily2", label:"每天 2:00", cron:"0 2 * * *" },
  { key:"daily6", label:"每天 6:00", cron:"0 6 * * *" },
  { key:"weekly", label:"每周一 0:00", cron:"0 0 * * 1" },
  { key:"monthly", label:"每月 1 日 0:00", cron:"0 0 1 * *" },
];

const teamStore = useTeamStore();
const tasks = ref([]);
const registries = ref([]);
const loading = ref(false);
const saving = ref(false);
const showDialog = ref(false);
const editingTaskId = ref(null);
const isCopyDialog = ref(false);
const executingId = ref(null);
const testingSource = ref(false);
const sourceTestResult = ref(null);
const cronPresetKey = ref("custom");
const showTagRequestDialog = ref(false);
const tagRequestSaving = ref(false);
let refreshInterval = null;

const emptyTagRequestForm = () => ({
  registry_name:"",
  image_name:"",
  source_tag:"latest",
  target_tag:"",
  allow_overwrite: false,
});

const tagRequestForm = ref(emptyTagRequestForm());

const emptyForm = () => ({
  task_name:"",
  source_registry_name:"",
  source_image_prefix:"",
  source_image_path:"",
  source_tag:"latest",
  target_registry_name:"",
  target_image_prefix:"",
  target_image_path:"",
  target_tag:"latest",
  schedule_cron:"",
  schedule_enabled: false,
  execute_now: true,
});

const form = ref(emptyForm());

function findRegistry(name) {
  return registries.value.find((r) => r.name === name);
}

const sourceReg = computed(() => findRegistry(form.value.source_registry_name));
const targetReg = computed(() => findRegistry(form.value.target_registry_name));

const dialogTitle = computed(() => {
  if (editingTaskId.value) return"编辑迁移任务";
  if (isCopyDialog.value) return"复制迁移任务";
  return"新建镜像迁移";
});

const sourcePathPlaceholder = computed(() =>"myapp/demo");
const targetPathPlaceholder = computed(() =>"myapp/demo");

const sourcePrefixPlaceholder = computed(() => {
  const d = defaultPrefixForRegistry(sourceReg.value);
  return d ||"如：your-namespace 或 registry.example.com/ns";
});

const targetPrefixPlaceholder = computed(() => {
  const d = defaultPrefixForRegistry(targetReg.value);
  return d ||"如：your-namespace 或 registry.example.com/ns";
});

/** 仓库配置中的默认镜像前缀 */
function defaultPrefixForRegistry(reg) {
  if (!reg) return"";
  const p = (reg.registry_prefix ||"").trim();
  if (p) return p;
  const host = (reg.registry ||"").trim();
  if (host && host !=="docker.io") return host;
  return"";
}

function stripPrefixFromPath(path, prefix) {
  let p = (path ||"").trim();
  const pre = (prefix ||"").trim();
  if (!pre) return p;
  if (p === pre) return"";
  if (p.startsWith(`${pre}/`)) return p.slice(pre.length + 1);
  if (p.startsWith(pre)) return p.slice(pre.length).replace(/^\//,"");
  return p;
}

/** 去掉各仓库及当前任务前缀，得到用户应填写的路径 */
function stripAllRegistryPrefixes(path, taskPrefix ="") {
  let p = (path ||"").trim();
  if (!p) return"";
  p = stripPrefixFromPath(p, taskPrefix);
  for (const reg of registries.value) {
    p = stripRegistryPrefix(p, reg);
  }
  return p;
}

function stripRegistryPrefix(path, reg) {
  if (!path || !reg) return path ||"";
  return stripPrefixFromPath(
    path,
    (reg.registry_prefix ||"").trim() || defaultPrefixForRegistry(reg),
  );
}

/** 从完整 repository 路径拆出前缀与镜像路径（编辑任务时用） */
function splitRepoPathAndPrefix(repoPath, reg) {
  const path = (repoPath ||"").trim();
  if (!path) {
    return { prefix: defaultPrefixForRegistry(reg), imagePath:"" };
  }
  const candidates = new Set();
  const def = defaultPrefixForRegistry(reg);
  if (def) candidates.add(def);
  const configured = (reg?.registry_prefix ||"").trim();
  if (configured) candidates.add(configured);
  const host = (reg?.registry ||"").trim();
  if (host && host !=="docker.io") candidates.add(host);

  for (const prefix of [...candidates].sort((a, b) => b.length - a.length)) {
    if (path === prefix) return { prefix, imagePath:"" };
    if (path.startsWith(`${prefix}/`)) {
      return { prefix, imagePath: path.slice(prefix.length + 1) };
    }
  }

  const parts = path.split("/");
  if (
    parts.length >= 2 &&
    (parts[0].includes(".") || parts[0].includes(":") || parts[0] ==="localhost")
  ) {
    const prefix = parts.slice(0, -1).join("/");
    return { prefix, imagePath: parts[parts.length - 1] };
  }
  return { prefix: def, imagePath: path };
}

function resolveImagePrefix(registryName, prefixOverride) {
  const reg = findRegistry(registryName);
  const custom = (prefixOverride ??"").trim();
  if (custom) return custom;
  return defaultPrefixForRegistry(reg);
}

/** 拼接完整镜像引用：前缀可覆盖仓库默认值 */
function buildFullImageRef(registryName, imagePath, tag, prefixOverride) {
  const reg = findRegistry(registryName);
  const prefix = resolveImagePrefix(registryName, prefixOverride);
  const rawPath = stripAllRegistryPrefixes(imagePath, prefix);
  const t = (tag ||"latest").trim() ||"latest";
  if (!rawPath && !prefix && !reg) return"";

  const host = (reg?.registry ||"").trim();
  let repo = rawPath;
  if (prefix) {
    repo = rawPath ? `${prefix}/${rawPath}`.replace(/\/+/g,"/") : prefix;
  } else if (host && host !=="docker.io") {
    repo = rawPath ? `${host}/${rawPath}`.replace(/\/+/g,"/") : host;
  } else {
    repo = rawPath;
  }

  if (!repo) return"";
  const lastColon = repo.lastIndexOf(":");
  if (lastColon > 0 && lastColon < repo.length - 1) {
    const after = repo.substring(lastColon + 1);
    if (!after.includes("/")) return repo;
  }
  return `${repo}:${t}`;
}

const sourcePreview = computed(() =>
  buildFullImageRef(
    form.value.source_registry_name,
    form.value.source_image_path,
    form.value.source_tag,
    form.value.source_image_prefix,
  ),
);

const targetPreview = computed(() =>
  buildFullImageRef(
    form.value.target_registry_name,
    form.value.target_image_path,
    form.value.target_tag,
    form.value.target_image_prefix,
  ),
);

const tagSourcePreview = computed(() =>
  buildFullImageRef(
    tagRequestForm.value.registry_name,
    tagRequestForm.value.image_name,
    tagRequestForm.value.source_tag,
  ),
);

const tagTargetPreview = computed(() =>
  buildFullImageRef(
    tagRequestForm.value.registry_name,
    tagRequestForm.value.image_name,
    tagRequestForm.value.target_tag,
  ),
);

const canTestSourceImage = computed(
  () =>
    !!form.value.source_registry_name &&
    !!form.value.source_image_path?.trim() &&
    !!sourcePreview.value,
);
const canSetMigrationSchedule = computed(() => teamStore.canManageTeam);

function cronPresetLabel(cron) {
  const p = CRON_PRESETS.find((x) => x.cron === cron);
  return p && p.key !=="custom" ? p.label : cron ||"-";
}

function matchCronPresetKey(cron) {
  const c = (cron ||"").trim();
  const found = CRON_PRESETS.find((p) => p.cron === c);
  return found ? found.key :"custom";
}

function applyCronPreset() {
  const preset = CRON_PRESETS.find((p) => p.key === cronPresetKey.value);
  if (preset && preset.key !=="custom") {
    form.value.schedule_cron = preset.cron;
  }
}

function onCronManualInput() {
  cronPresetKey.value = matchCronPresetKey(form.value.schedule_cron);
}

watch(
  () => form.value.schedule_enabled,
  (enabled) => {
    if (enabled && !form.value.schedule_cron) {
      cronPresetKey.value ="daily2";
      applyCronPreset();
    }
  },
);

function formatTime(iso) {
  if (!iso) return"-";
  return new Date(iso).toLocaleString("zh-CN", { hour12: false });
}

function approvalStatusLabel(status) {
  return {
    pending: "待审核",
    approved: "已同意",
    running: "执行中",
    completed: "已完成",
    failed: "失败",
    rejected: "已驳回",
    canceled: "已取消",
  }[status] || status || "-";
}

function approvalStatusVariant(status) {
  if (status === "completed") return "success";
  if (status === "failed" || status === "rejected") return "danger";
  if (status === "running" || status === "approved") return "info";
  if (status === "pending") return "warning";
  return "default";
}

function approvalTypeLabel(type) {
  if (type === "image_tag") return "打标";
  if (type === "image_migration") return "迁移";
  return "审核";
}

function taskCreatorLabel(task) {
  if (task?.created_by_username) return task.created_by_username;
  if (task?.created_by) return task.created_by;
  return"团队";
}

function splitImageRef(fullRef) {
  const v = (fullRef ||"").trim();
  if (!v) return { path:"", tag:"latest" };
  const lastColon = v.lastIndexOf(":");
  let path = v;
  let tag ="latest";
  if (lastColon > 0 && lastColon < v.length - 1) {
    const after = v.substring(lastColon + 1);
    if (!after.includes("/")) {
      path = v.substring(0, lastColon);
      tag = after.trim() ||"latest";
    }
  }
  return { path, tag };
}

function applyParsedImageSide(side, inputValue) {
  if (!inputValue || typeof inputValue !=="string") return;
  const { path, tag } = splitImageRef(inputValue);
  const regName = form.value[`${side}_registry_name`];
  const reg = findRegistry(regName);
  const { prefix, imagePath } = splitRepoPathAndPrefix(path, reg);
  form.value[`${side}_image_prefix`] = prefix;
  form.value[`${side}_image_path`] = imagePath;
  if (tag) form.value[`${side}_tag`] = tag;
}

function parseSourceImagePathAndTag(inputValue) {
  applyParsedImageSide("source", inputValue);
}

function onSourceRegistryChange() {
  sourceTestResult.value = null;
  const reg = findRegistry(form.value.source_registry_name);
  if (!reg) return;
  form.value.source_image_prefix = defaultPrefixForRegistry(reg);
  if (!form.value.source_image_path) {
    form.value.source_image_path ="myapp/demo";
  } else {
    form.value.source_image_path = stripPrefixFromPath(
      stripRegistryPrefix(form.value.source_image_path, reg),
      form.value.source_image_prefix,
    );
  }
  syncTargetFromSource();
}

function onTargetRegistryChange() {
  const reg = findRegistry(form.value.target_registry_name);
  if (!reg) return;
  form.value.target_image_prefix = defaultPrefixForRegistry(reg);
  if (form.value.target_image_path) {
    form.value.target_image_path = stripPrefixFromPath(
      stripRegistryPrefix(form.value.target_image_path, reg),
      form.value.target_image_prefix,
    );
    return;
  }
  if (form.value.source_image_path) {
    form.value.target_image_path = form.value.source_image_path;
    if (form.value.source_tag && !form.value.target_tag) {
      form.value.target_tag = form.value.source_tag;
    }
  } else {
    form.value.target_image_path ="myapp/demo";
  }
}

function onSourceImagePathInput(event) {
  parseSourceImagePathAndTag(event.target.value);
  syncTargetFromSource();
}

function onSourceImagePaste() {
  setTimeout(() => {
    parseSourceImagePathAndTag(form.value.source_image_path);
    syncTargetFromSource();
  }, 0);
}

function syncTargetFromSource() {
  if (!form.value.target_registry_name) return;
  if (!form.value.target_image_path) {
    form.value.target_image_path = form.value.source_image_path ||"myapp/demo";
  }
  if (!form.value.target_image_prefix && form.value.source_image_prefix) {
    form.value.target_image_prefix = form.value.source_image_prefix;
  }
  if (!form.value.target_tag && form.value.source_tag) {
    form.value.target_tag = form.value.source_tag;
  }
}

function teamIdForApi() {
  return teamStore.activeTeamIdForApi || teamStore.ensureActiveTeam();
}

async function testSourceImage() {
  if (!form.value.source_registry_name) {
    toastError("请先选择源仓库");
    return;
  }
  const source_image = sourcePreview.value;
  if (!source_image) {
    toastError("请先填写源镜像路径与标签");
    return;
  }
  const teamId = teamIdForApi();
  if (!teamId) {
    toastError("请先在顶部选择当前团队");
    return;
  }

  testingSource.value = true;
  sourceTestResult.value = null;
  try {
    const res = await axios.post("/api/migration-tasks/test-source-image",
      {
        source_registry_name: form.value.source_registry_name,
        source_image,
      },
      { params: { team_id: teamId } },
    );
    const data = res.data || {};
    sourceTestResult.value = {
      success: !!data.success,
      message: data.message || (data.success ?"源镜像可用" :"检测失败"),
      suggestions: data.suggestions,
    };
  } catch (error) {
    const errorData = error.response?.data || {};
    sourceTestResult.value = {
      success: false,
      message: errorData.message || errorData.detail ||"检测失败",
      suggestions: errorData.suggestions,
    };
  } finally {
    testingSource.value = false;
  }
}

async function loadRegistries() {
  try {
    const res = await axios.get("/api/registries");
    registries.value = res.data.registries || [];
    if (!registries.value.length) return;
    if (!showDialog.value && !form.value.source_registry_name) {
      pickDefaultRegistries();
    }
  } catch (e) {
    console.error(e);
  }
}

async function loadTasks() {
  loading.value = true;
  try {
    const res = await axios.get("/api/migration-tasks");
    tasks.value = res.data.tasks || [];
  } catch (e) {
    toastApiError(e,"加载迁移任务失败");
  } finally {
    loading.value = false;
  }
}

function pickDefaultRegistries() {
  const active = registries.value.find((r) => r.active);
  const pick = active || registries.value[0];
  if (!pick) return;
  form.value.source_registry_name = pick.name;
  onSourceRegistryChange();
}

function copyTaskName(name) {
  const base = (name ||"迁移任务").trim() ||"迁移任务";
  if (/\(副本\)\s*$/.test(base)) return base;
  return `${base} (副本)`;
}

function buildFormFromTask(task, { forCopy = false } = {}) {
  const srcRegObj = findRegistry(task.source_registry_name);
  const tgtRegObj = findRegistry(task.target_registry_name);
  const src = splitImageRef(task.source_image);
  const tgt = splitImageRef(task.target_image);
  const srcSplit = splitRepoPathAndPrefix(src.path, srcRegObj);
  const tgtSplit = splitRepoPathAndPrefix(tgt.path, tgtRegObj);
  const rawName = task.task_name ||"";
  return {
    task_name: forCopy ? copyTaskName(rawName) : rawName,
    source_registry_name: task.source_registry_name ||"",
    source_image_prefix: srcSplit.prefix,
    source_image_path: srcSplit.imagePath,
    source_tag: src.tag,
    target_registry_name: task.target_registry_name ||"",
    target_image_prefix: tgtSplit.prefix,
    target_image_path: tgtSplit.imagePath,
    target_tag: tgt.tag,
    schedule_cron: task.schedule_cron ||"",
    schedule_enabled: !!task.schedule_enabled,
    execute_now: false,
  };
}

function openCreateDialog() {
  if (!registries.value.length) {
    toastError("请先在「镜像仓库」中配置至少一个仓库");
    return;
  }
  editingTaskId.value = null;
  isCopyDialog.value = false;
  form.value = emptyForm();
  cronPresetKey.value ="custom";
  sourceTestResult.value = null;
  pickDefaultRegistries();
  showDialog.value = true;
}

function openTagRequestDialog() {
  if (!registries.value.length) {
    toastError("请先在「镜像仓库」中配置至少一个仓库");
    return;
  }
  const active = registries.value.find((r) => r.active) || registries.value[0];
  tagRequestForm.value = {
    ...emptyTagRequestForm(),
    registry_name: active?.name || "",
  };
  showTagRequestDialog.value = true;
}

async function submitTagRequest() {
  const payload = {
    registry_name: tagRequestForm.value.registry_name,
    image_name: (tagRequestForm.value.image_name || "").trim().replace(/^\/+|\/+$/g, ""),
    source_tag: (tagRequestForm.value.source_tag || "").trim() || "latest",
    target_tag: (tagRequestForm.value.target_tag || "").trim(),
    allow_overwrite: !!tagRequestForm.value.allow_overwrite,
  };
  if (!payload.registry_name) {
    toastError("请选择镜像仓库");
    return;
  }
  if (!payload.image_name) {
    toastError("请填写镜像名");
    return;
  }
  if (payload.image_name.split("/").pop().includes(":")) {
    toastError("镜像名不能包含标签，请分别填写源标签和目标标签");
    return;
  }
  if (!payload.target_tag) {
    toastError("请填写目标标签");
    return;
  }
  if (payload.source_tag === payload.target_tag) {
    toastError("源标签和目标标签不能相同");
    return;
  }

  tagRequestSaving.value = true;
  try {
    await axios.post("/api/team-approval-requests", {
      request_type: "image_tag",
      payload,
    });
    toastSuccess("打标申请已提交");
    showTagRequestDialog.value = false;
    await loadTasks();
  } catch (e) {
    toastApiError(e, "提交打标申请失败");
  } finally {
    tagRequestSaving.value = false;
  }
}

function openEditDialog(task) {
  editingTaskId.value = task.task_id;
  isCopyDialog.value = false;
  form.value = buildFormFromTask(task);
  cronPresetKey.value = matchCronPresetKey(form.value.schedule_cron);
  sourceTestResult.value = null;
  showDialog.value = true;
}

function openCopyDialog(task) {
  if (!registries.value.length) {
    toastError("请先在「镜像仓库」中配置至少一个仓库");
    return;
  }
  editingTaskId.value = null;
  isCopyDialog.value = true;
  form.value = buildFormFromTask(task, { forCopy: true });
  if (!canSetMigrationSchedule.value) {
    form.value.schedule_cron ="";
    form.value.schedule_enabled = false;
  }
  cronPresetKey.value = matchCronPresetKey(form.value.schedule_cron);
  sourceTestResult.value = null;
  showDialog.value = true;
}

async function saveTask() {
  if (!form.value.source_registry_name) {
    toastError("请选择源镜像仓库");
    return;
  }
  if (!form.value.target_registry_name) {
    toastError("请选择目标镜像仓库");
    return;
  }
  const source_image = sourcePreview.value;
  const target_image = targetPreview.value;
  if (!source_image || !target_image) {
    toastError("请填写镜像路径");
    return;
  }
  if (
    canSetMigrationSchedule.value &&
    form.value.schedule_enabled &&
    !form.value.schedule_cron?.trim()
  ) {
    toastError("启用定时时请填写或选择 Cron 表达式");
    return;
  }

  saving.value = true;
  try {
    const payload = {
      task_name: form.value.task_name,
      source_registry_name: form.value.source_registry_name,
      source_image,
      target_registry_name: form.value.target_registry_name,
      target_image,
    };
    if (canSetMigrationSchedule.value) {
      payload.schedule_cron = form.value.schedule_enabled
        ? form.value.schedule_cron.trim()
        :"";
      payload.schedule_enabled = form.value.schedule_enabled;
    }

    if (editingTaskId.value) {
      const res = await axios.put(`/api/migration-tasks/${editingTaskId.value}`, payload);
      if (res.data?.approval_required) {
        toastSuccess("镜像迁移申请已提交，待团队管理员审核");
        showDialog.value = false;
        isCopyDialog.value = false;
        await loadTasks();
        return;
      }
      toastSuccess("迁移任务已更新");
    } else {
      payload.execute_now = form.value.execute_now;
      const res = await axios.post("/api/migration-tasks", payload);
      if (res.data?.approval_required) {
        toastSuccess("镜像迁移申请已提交，待团队管理员审核");
        showDialog.value = false;
        isCopyDialog.value = false;
        await loadTasks();
        return;
      }
      if (isCopyDialog.value) {
        toastSuccess(
          form.value.execute_now ?"已复制并开始执行" :"已复制迁移任务",
        );
      } else {
        toastSuccess(
          form.value.execute_now ?"迁移任务已创建并开始执行" :"迁移任务已创建",
        );
      }
    }
    showDialog.value = false;
    isCopyDialog.value = false;
    await loadTasks();
  } catch (e) {
    toastApiError(e,"保存失败");
  } finally {
    saving.value = false;
  }
}

async function executeTask(task) {
  executingId.value = task.task_id;
  try {
    const res = await axios.post(`/api/migration-tasks/${task.task_id}/execute`);
    if (res.data?.approval_required) {
      toastSuccess("镜像迁移申请已提交，待团队管理员审核");
      await loadTasks();
      return;
    }
    toastSuccess("迁移任务已启动");
    await loadTasks();
    startPolling();
  } catch (e) {
    toastApiError(e,"启动失败");
  } finally {
    executingId.value = null;
  }
}

async function stopTask(task) {
  try {
    await axios.post(`/api/migration-tasks/${task.task_id}/stop`);
    toastSuccess("任务已停止");
    await loadTasks();
  } catch (e) {
    toastApiError(e,"停止失败");
  }
}

async function toggleSchedule(task) {
  try {
    await axios.post(`/api/migration-tasks/${task.task_id}/toggle-schedule`, {
      enabled: !task.schedule_enabled,
    });
    toastSuccess(task.schedule_enabled ?"定时已禁用" :"定时已启用");
    await loadTasks();
  } catch (e) {
    toastApiError(e,"操作失败");
  }
}

async function deleteTask(task) {
  const ok = await showConfirm({
    title:"删除迁移任务",
    message: `确定删除「${task.task_name || task.source_image}」？`,
    confirmText:"删除",
    variant:"danger",
  });
  if (!ok) return;
  try {
    await axios.delete(`/api/migration-tasks/${task.task_id}`);
    toastSuccess("已删除");
    await loadTasks();
  } catch (e) {
    toastApiError(e,"删除失败");
  }
}

function startPolling() {
  if (refreshInterval) return;
  refreshInterval = setInterval(async () => {
    const hasActive = tasks.value.some((t) =>
      ["running","pending"].includes(t.status),
    );
    if (!hasActive) {
      clearInterval(refreshInterval);
      refreshInterval = null;
      return;
    }
    await loadTasks();
  }, 3000);
}

function onTeamChanged() {
  loadRegistries();
  loadTasks();
}

onMounted(() => {
  loadRegistries();
  loadTasks();
  window.addEventListener("team-context-changed", onTeamChanged);
});

onUnmounted(() => {
  if (refreshInterval) clearInterval(refreshInterval);
  window.removeEventListener("team-context-changed", onTeamChanged);
});
</script>

<style scoped>
.image-migration-panel {
  animation: fadeIn 0.3s;
}
@keyframes fadeIn {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>
