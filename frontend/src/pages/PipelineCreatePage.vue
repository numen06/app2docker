<template>
  <div class="pipeline-create-page min-w-0">
    <div class="pipeline-create-toolbar">
      <div class="pipeline-create-toolbar__main">
        <Button type="button" variant="outline" size="sm" class="shrink-0" @click="goBack">
          <AppIcon name="arrow-left" class="mr-1" /> 返回
        </Button>
        <div class="pipeline-create-toolbar__meta min-w-0">
          <p class="pipeline-create-toolbar__name">新建流水线</p>
          <p class="pipeline-create-toolbar__hint">
            选择构建方式和 Git 仓库，创建后可配置自动触发
          </p>
        </div>
      </div>
    </div>

    <Stepper
      :steps="wizardSteps"
      :current-step="currentStep"
      @step-click="goToStep"
    />

    <div class="step-content">
      <div v-if="currentStep === 1" class="step-panel">
        <h5 class="step-panel__title">
          <AppIcon name="code-branch" class="text-primary" /> 步骤 1：Git 仓库
        </h5>
        <PipelineCreateStepGit />
      </div>

      <div v-else-if="currentStep === 2" class="step-panel">
        <h5 class="step-panel__title">
          <AppIcon name="info-circle" class="text-primary" /> 步骤 2：基本信息
        </h5>

        <div class="build-summary-card mb-4">
          <div class="build-summary-card__header">
            <h6 class="mb-0">
              <AppIcon name="code-branch" class="text-primary" /> 已选 Git 仓库
            </h6>
          </div>
          <div class="build-summary-card__body">
            <dl class="build-summary-grid">
              <div class="build-summary-grid__item build-summary-grid__item--full">
                <dt class="text-xs font-medium text-muted-foreground">Git 仓库</dt>
                <dd class="break-all text-sm text-foreground">{{ summaryGitLabel }}</dd>
              </div>
              <div class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">分支</dt>
                <dd class="text-sm text-foreground">
                  {{ summaryBranchLabel }}
                </dd>
              </div>
              <div class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">Tag 构建</dt>
                <dd class="text-sm text-foreground">
                  {{ formData.tag_build_enabled ? "已启用" : "未启用" }}
                </dd>
              </div>
            </dl>
          </div>
        </div>

        <PipelineFormEditor section="basic" creating />
      </div>

      <div v-else-if="currentStep === 3 && !isFileCI(formData)" class="step-panel">
        <h5 class="step-panel__title">
          <AppIcon name="layer-group" class="text-primary" /> 步骤 3：服务模式
        </h5>
        <p class="mb-3 text-sm text-muted-foreground">
          系统将根据仓库中的 Dockerfile 自动判断单应用或多阶段（多服务）构建。
        </p>
        <PipelineCreateStepPushMode />
      </div>

      <div v-else-if="currentStep === wizardSteps.length" class="step-panel">
        <h5 class="step-panel__title">
          <AppIcon name="check-circle" class="text-green-600" /> 步骤 {{ currentStep }} · 确认创建
        </h5>

        <div class="build-summary-card">
          <div class="build-summary-card__header">
            <h6 class="mb-0">创建摘要</h6>
          </div>
          <div class="build-summary-card__body">
            <dl class="build-summary-grid">
              <div class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">流水线名称</dt>
                <dd class="text-sm text-foreground">{{ formData.name || "—" }}</dd>
              </div>
              <div class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">描述</dt>
                <dd class="text-sm text-foreground">{{ formData.description || "（无）" }}</dd>
              </div>
              <div class="build-summary-grid__item build-summary-grid__item--full">
                <dt class="text-xs font-medium text-muted-foreground">Git 仓库</dt>
                <dd class="break-all text-sm text-foreground">{{ summaryGitLabel }}</dd>
              </div>
              <div class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">分支</dt>
                <dd class="text-sm text-foreground">{{ summaryBranchLabel }}</dd>
              </div>
              <div class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">Tag 构建</dt>
                <dd class="text-sm text-foreground">
                  {{ formData.tag_build_enabled ? "已启用" : "未启用" }}
                </dd>
              </div>
              <div v-if="!isFileCI(formData)" class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">Dockerfile</dt>
                <dd class="text-sm text-foreground">
                  {{ formData.dockerfile_name || "Dockerfile" }}
                </dd>
              </div>
              <div class="build-summary-grid__item">
                <dt class="text-xs font-medium text-muted-foreground">构建方式</dt>
                <dd class="text-sm text-foreground">{{ pushModeSummary }}</dd>
              </div>
              <div
                v-if="formData.push_mode === 'multi' && services.length"
                class="build-summary-grid__item build-summary-grid__item--full"
              >
                <dt class="text-xs font-medium text-muted-foreground">识别到的服务</dt>
                <dd class="text-sm text-foreground">
                  {{ services.map((s) => s.name).join("、") }}
                </dd>
              </div>
            </dl>
          </div>
        </div>

        <p v-if="isFileCI(formData)" class="mt-4 text-sm text-muted-foreground">
          {{ formData.workflow_path || "dev" }} · 由 NUC 构建并归档，业务发布关闭。
        </p>
        <p v-else class="mt-4 text-sm text-muted-foreground">
          创建后将使用项目 Dockerfile 与默认标签 latest，可在配置页继续调整镜像、Webhook 等。
        </p>
      </div>
    </div>

    <div class="step-nav">
      <Button
        v-if="currentStep > 1"
        type="button"
        variant="outline"
        size="sm"
        class="w-full sm:w-auto"
        :disabled="saving"
        @click="prevStep"
      >
        <AppIcon name="arrow-left" class="mr-1" /> 上一步
      </Button>
      <span v-else></span>

      <Button
        v-if="currentStep < wizardSteps.length"
        type="button"
        size="sm"
        class="w-full sm:w-auto"
        :disabled="!canProceed"
        @click="nextStep"
      >
        下一步 <AppIcon name="arrow-right" class="ml-1" />
      </Button>
      <Button
        v-else
        type="button"
        size="sm"
        class="w-full sm:w-auto"
        :disabled="saving"
        @click="onCreate"
      >
        <AppIcon v-if="saving" name="spinner" class="mr-1" spin />
        <AppIcon v-else name="plus" class="mr-1" />
        {{ saving ? "创建中…" : "创建流水线" }}
      </Button>
    </div>
  </div>
</template>

<script setup>
import { isFileCI, fileModes } from "@/utils/fileCI";
import { computed, onMounted, provide, ref } from "vue";
import { useRouter } from "vue-router";
import Button from "@/components/ui/button/Button.vue";
import Stepper from "@/components/ui/Stepper.vue";
import PipelineFormEditor from "@/components/pipeline/PipelineFormEditor.vue";
import PipelineCreateStepGit from "@/components/pipeline/PipelineCreateStepGit.vue";
import PipelineCreateStepPushMode from "@/components/pipeline/PipelineCreateStepPushMode.vue";
import { usePipelineEditor } from "@/composables/usePipelineEditor";

const router = useRouter();
const currentStep = ref(1);

const wizardSteps = computed(() => [
  { num: 1, label: "Git 仓库" },
  { num: 2, label: "基本信息" },
  ...(isFileCI(formData.value) ? [] : [{ num: 3, label: "服务模式" }]),
  { num: isFileCI(formData.value) ? 3 : 4, label: "确认创建" },
]);

const editor = usePipelineEditor({
  onSaved: (pipelineId) => {
    if (!pipelineId) return;
    router.push({
      name: "pipeline-detail",
      params: { pipelineId },
      query: { created: "1", tab: "basic" },
    });
  },
});

provide("pipelineEditor", editor);

const {
  formData,
  gitSources,
  branchesAndTags,
  services,
  saving,
  wizardServiceAnalysisDone,
  wizardForceSingleMode,
  initCreateForm,
  createPipelineMinimal,
  analyzeDockerfileForWizard,
} = editor;

const summaryGitLabel = computed(() => {
  if (formData.value.source_id) {
    const src = gitSources.value.find(
      (s) => s.source_id === formData.value.source_id
    );
    if (src) return `${src.name} (${src.git_url})`;
  }
  return formData.value.git_url?.trim() || "—";
});

const summaryBranchLabel = computed(
  () =>
    (isFileCI(formData.value) && formData.value.project_type !== "github_actions" ? "dev" : formData.value.branch) ||
    branchesAndTags.value.default_branch ||
    "默认分支"
);

const pushModeSummary = computed(() => {
  if (isFileCI(formData.value)) return fileModes[formData.value.project_type];
  if (formData.value.push_mode === "single") {
    return services.value.length > 0 && wizardForceSingleMode.value
      ? "单服务（已忽略 Dockerfile 多阶段解析）"
      : "单服务 / 单应用";
  }
  return `多服务（${services.value.length} 个阶段）`;
});

const canProceedStep1 = computed(
  () =>
    (Boolean(formData.value.source_id) || Boolean(formData.value.git_url?.trim())) &&
    (formData.value.project_type !== "github_actions" ||
      Boolean(formData.value.branch?.trim() && formData.value.workflow_path?.trim()))
);

const canProceedStep2 = computed(() => Boolean(formData.value.name?.trim()));

const canProceedStep3 = computed(
  () =>
    isFileCI(formData.value) || wizardServiceAnalysisDone.value &&
    (formData.value.push_mode === "single" ||
      formData.value.push_mode === "multi")
);

const canProceed = computed(() => {
  if (currentStep.value === 1) return canProceedStep1.value;
  if (currentStep.value === 2) return canProceedStep2.value;
  if (currentStep.value === 3) return canProceedStep3.value;
  return true;
});

function goBack() {
  router.push("/app/pipeline");
}

function goToStep(num) {
  if (num > currentStep.value) return;
  currentStep.value = num;
}

function nextStep() {
  if (!canProceed.value || currentStep.value >= wizardSteps.value.length) {
    return;
  }

  if (currentStep.value === 2 && !isFileCI(formData.value)) {
    analyzeDockerfileForWizard();
  }

  currentStep.value += 1;
}

function prevStep() {
  if (currentStep.value === 3) {
    wizardServiceAnalysisDone.value = false;
  }
  if (currentStep.value > 1) currentStep.value -= 1;
}

async function onCreate() {
  await createPipelineMinimal();
}

onMounted(() => {
  initCreateForm();
});
</script>
