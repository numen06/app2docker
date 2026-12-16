<template>
  <div class="pipeline-create-step-git min-w-0">
    <div class="pipeline-field-grid pipeline-field-grid--2">
      <PipelineBuildMode :form-data="formData" />
      <div class="pipeline-field min-w-0">
        <UiLabel class="block text-sm font-medium text-foreground">Git 数据源</UiLabel>
        <UiNativeSelect
          v-model="formData.source_id"
          class="flex h-9 w-full min-w-0 rounded-md border border-border px-3 py-1 text-sm"
          @change="onSourceSelected"
        >
          <option value="">-- 选择数据源或手动输入 --</option>
          <option
            v-for="source in gitSources"
            :key="source.source_id"
            :value="source.source_id"
          >
            {{ source.name }} ({{ formatGitUrl(source.git_url) }})
          </option>
        </UiNativeSelect>
        <div class="mt-1 text-xs text-muted-foreground">
          <AppIcon name="info-circle" />
          可从已保存的数据源选择，或手动输入仓库地址
        </div>
      </div>
      <div class="pipeline-field min-w-0">
        <UiLabel class="block text-sm font-medium text-foreground">
          Git 仓库地址 <span class="text-red-500">*</span>
        </UiLabel>
        <UiInput
          v-model="formData.git_url"
          type="text"
          class="flex h-9 w-full min-w-0 rounded-md border border-border px-3 py-1 text-sm"
          placeholder="https://github.com/user/repo.git"
        />
      </div>
      <UiLabel v-if="isFileCI(formData)" class="pipeline-field pipeline-field--full">
        构建分支
        <UiInput v-if="formData.project_type === 'github_actions'" v-model.trim="formData.branch" required placeholder="例如 main" />
        <UiInput v-else value="dev" readonly />
      </UiLabel>
      <div v-else class="pipeline-field pipeline-field--full min-w-0">
        <UiLabel class="block text-sm font-medium text-foreground">分支名称</UiLabel>
        <div class="flex w-full min-w-0 gap-2">
          <UiNativeSelect
            v-if="repoVerified || formData.source_id || formData.git_url"
            v-model="formData.branch"
            class="min-w-0 flex-1 flex h-9 rounded-md border border-border px-3 py-1 text-sm"
            :disabled="
              refreshingBranches ||
              (!repoVerified && !formData.source_id && !formData.git_url)
            "
            @change="onBranchChanged"
          >
            <option value="">
              使用默认分支 ({{ branchesAndTags.default_branch || "main" }})
            </option>
            <optgroup v-if="branchesAndTags.branches.length > 0" label="分支">
              <option
                v-for="branch in branchesAndTags.branches"
                :key="branch"
                :value="branch"
              >
                {{ branch }}
              </option>
            </optgroup>
            <optgroup v-if="branchesAndTags.tags.length > 0" label="标签">
              <option v-for="tag in branchesAndTags.tags" :key="tag" :value="tag">
                {{ tag }}
              </option>
            </optgroup>
          </UiNativeSelect>
          <UiInput
            v-else
            type="text"
            class="min-w-0 flex-1 flex h-9 rounded-md border border-border px-3 py-1 text-sm"
            placeholder="请先选择数据源或填写仓库地址"
            disabled
          />
          <Button
            v-if="formData.source_id || formData.git_url"
            variant="outline"
            size="sm"
            type="button"
            class="shrink-0 min-h-9"
            @click="refreshBranches(true)"
            :disabled="refreshingBranches"
            title="刷新分支列表"
          >
            <AppIcon v-if="refreshingBranches" name="spinner" spin />
            <AppIcon v-else name="sync-alt" />
          </Button>
        </div>
        <small class="text-muted-foreground">
          <span v-if="refreshingBranches">正在刷新分支列表…</span>
          <span v-else-if="repoVerified && branchesAndTags.branches.length > 0">
            已加载 {{ branchesAndTags.branches.length }} 个分支
          </span>
          <span v-else-if="formData.source_id || formData.git_url">
            点击刷新加载分支，或留空使用默认分支
          </span>
          <span v-else>请先填写 Git 信息</span>
        </small>
      </div>
      <div v-if="!isFileCI(formData) || formData.project_type === 'github_actions'" class="pipeline-field pipeline-field--full min-w-0">
        <div
          class="flex items-start gap-2 rounded-md border border-border bg-muted/50 px-3 py-2"
        >
          <UiCheckbox
            v-model="formData.tag_build_enabled"
            class="mt-1 h-4 w-4 rounded border-input text-primary focus:ring-ring"
            type="checkbox"
            id="createGitTagBuildEnabled"
          />
          <div>
            <UiLabel class="text-sm font-medium text-foreground" for="createGitTagBuildEnabled">
              启用 Tag 构建
            </UiLabel>
            <p class="mb-0 text-xs leading-5 text-muted-foreground">
              开启后可由标签推送触发构建。
            </p>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import PipelineBuildMode from "./PipelineBuildMode.vue";
import { isFileCI } from "@/utils/fileCI";
import { inject } from "vue";
import Button from "@/components/ui/button/Button.vue";

const editor = inject("pipelineEditor");

const {
  formData,
  gitSources,
  branchesAndTags,
  refreshingBranches,
  repoVerified,
  onSourceSelected,
  refreshBranches,
  onBranchChanged,
  formatGitUrl,
} = editor;
</script>
