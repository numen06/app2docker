<template>
  <FlowImport v-if="pipeline?.config_source === 'flow_import' && pipeline.pipeline_id === pipelineId" :pipeline="pipeline" @back="goBack" />
  <div v-else class="pipeline-config-page">
    <div class="pipeline-config-toolbar">
      <div class="pipeline-config-toolbar__main">
        <Button type="button" variant="outline" size="sm" class="shrink-0" @click="goBack">
          <AppIcon  name="arrow-left" class="mr-1" /> 返回
        </Button>
        <div class="pipeline-config-toolbar__meta min-w-0">
          <p class="pipeline-config-toolbar__name">{{ pageTitle }}</p>
          <p class="pipeline-config-toolbar__hint">{{ activeSection === "flow" ? "流程与运行追踪" : "编辑配置 · 修改后请点击保存" }}</p>
        </div>
        <div v-if="pipeline" class="flex shrink-0 flex-wrap gap-1">
          <span v-if="pipeline.enabled" class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-emerald-50 text-emerald-800">已启用</span>
          <span v-else class="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium bg-muted text-muted-foreground">已禁用</span>
        </div>
      </div>
      <div v-if="pageState === 'ready'" class="pipeline-config-toolbar__actions">
        <Button
          type="button"
          variant="outline"
          size="sm"
          @click="goToHistory"
        >
          <AppIcon  name="history" class="mr-1" /> {{ isFileCI(editor.formData.value) ? "构建与制品" : "历史构建" }}
        </Button>
        <Button type="button" variant="outline" size="sm" :disabled="saving" @click="goBack">
          取消
        </Button>
        <Button v-if="activeSection !== 'flow'" type="button" size="sm" :disabled="saving" @click="onSave">
          <AppIcon v-if="saving"  name="spinner" class="mr-1" spin />
          <AppIcon v-else  name="save" class="mr-1" />
          {{ saving ?"保存中…" :"保存" }}
        </Button>
      </div>
    </div>

    <div
      v-if="showCreatedBanner"
      class="mb-3 flex items-start justify-between gap-3 rounded-md border border-green-200 bg-green-50 px-3 py-2 text-sm text-green-800"
    >
      <span>
        <AppIcon  name="check-circle" class="mr-1" />
        {{ isFileCI(editor.formData.value) ? '流水线已创建。可在构建与制品页预检，业务发布关闭。' : '流水线已创建，可继续配置 Dockerfile、多服务与 Webhook。' }}
      </span>
      <UiButton variant="ghost" size="compact"
        type="button"
        class="shrink-0 rounded p-1 text-green-700 hover:bg-green-100"
        aria-label="关闭提示"
        @click="dismissCreatedBanner"
      >
        <AppIcon  name="times" />
      </UiButton>
    </div>

    <p v-if="pageState === 'error'" class="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
      {{ errorMessage }}
    </p>

    <div
      v-else-if="pageState === 'loading'"
      class="pipeline-config-body pipeline-config-body--loading"
    >
      <p class="text-muted-foreground">
        <AppIcon  name="spinner" class="mr-1" spin /> 加载配置…
      </p>
    </div>

    <div v-else class="pipeline-config-body">
      <Tabs v-model="activeSection" fitted class="config-tabs" :class="{ 'config-tabs--file': isFileCI(editor.formData.value) }"
        :items="visibleTabs.map(t => ({ ...t, value: t.key }))">
        <PipelineFlow v-if="['links','yaml','flow'].includes(activeSection)" ref="flowPanel"
          :form="editor.formData.value" :section="activeSection" :task="activeSection==='flow' ? String(route.query.task_id || '') : ''"/>
        <PipelineFormEditor v-else :section="activeSection" />
      </Tabs>
    </div>
  </div>
</template>

<script setup>
import PipelineFlow from "@/components/pipeline/PipelineFlow.vue";
import FlowImport from "@/components/FlowImport.vue";
import Tabs from "@/components/ui/tabs/Tabs.vue";
import { isFileCI } from "@/utils/fileCI";
import { computed, onMounted, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import Button from "@/components/ui/button/Button.vue";
import PipelineFormEditor from "@/components/pipeline/PipelineFormEditor.vue";
import {
  PIPELINE_CONFIG_TABS,
  normalizePipelineConfigTab,
} from "@/constants/pipelineDetailTabs";
import { usePipelineEditor } from "@/composables/usePipelineEditor";
import { goToPipelineList } from "@/utils/pipelineNavigation.js";

const route = useRoute();
const router = useRouter();

const pipelineId = computed(() => String(route.params.pipelineId ||""));

const flowPanel = ref(null);
const pageState = ref("loading");
const errorMessage = ref("");
const createdBannerDismissed = ref(false);

const showCreatedBanner = computed(
  () => route.query.created ==="1" && !createdBannerDismissed.value
);

const activeSection = computed({
  get() {
    const q = route.query.tab;
    const raw = typeof q ==="string" ? q :"basic";
    const tab = normalizePipelineConfigTab(raw);
    return visibleTabs.value.some(t => t.key === tab) ? tab : "basic";
  },
  set(tab) {
    if (flowPanel.value?.apply() === false) return;
    const query = { tab: normalizePipelineConfigTab(tab) };
    if (route.query.created ==="1") {
      query.created ="1";
    }
    router.replace({
      name:"pipeline-detail",
      params: { pipelineId: pipelineId.value },
      query,
    });
  },
});

function setSection(tab) {
  activeSection.value = tab;
}

const editor = usePipelineEditor({
  onSaved: (id) => {
    if (id) {
      router.replace({
        name:"pipeline-detail",
        params: { pipelineId: id },
        query: { tab: activeSection.value },
      });
    }
  },
});

provide("pipelineEditor", editor);

const { saving, loadPipelineForEdit, editingPipeline } = editor;

const visibleTabs = computed(() => isFileCI(editor.formData.value)
  ? PIPELINE_CONFIG_TABS.filter(t => ["basic", "git", "webhook", "other", "links", "yaml", "flow"].includes(t.key))
  : PIPELINE_CONFIG_TABS);
const pipeline = computed(() => editingPipeline.value);

const pageTitle = computed(() => pipeline.value?.name ||"流水线配置");

function goBack() {
  goToPipelineList(router);
}

function goToHistory() {
  if (!pipelineId.value) return;
  router.push({
    name:"pipeline-history",
    params: { pipelineId: pipelineId.value },
  });
}

function dismissCreatedBanner() {
  createdBannerDismissed.value = true;
  const { created, ...rest } = { ...route.query };
  router.replace({
    name:"pipeline-detail",
    params: { pipelineId: pipelineId.value },
    query: rest,
  });
}

async function onSave() {
  if (flowPanel.value?.apply() === false) return;
  await editor.savePipeline();
}

function syncLegacyTabQuery() {
  const raw = route.query.tab;
  if (typeof raw !=="string" || !raw) return;
  const normalized = normalizePipelineConfigTab(raw);
  if (normalized === raw) return;
  setSection(normalized);
}

async function loadPage() {
  pageState.value ="loading";
  errorMessage.value ="";
  syncLegacyTabQuery();

  if (!pipelineId.value) {
    errorMessage.value ="缺少流水线 ID";
    pageState.value ="error";
    return;
  }

  const ok = await loadPipelineForEdit(pipelineId.value);
  if (!ok) {
    errorMessage.value ="无法加载流水线配置";
    pageState.value ="error";
    return;
  }
  pageState.value ="ready";
}

onMounted(() => {
  loadPage();
});

watch(pipelineId, () => {
  loadPage();
});

watch(
  () => route.query.tab,
  () => {
    syncLegacyTabQuery();
  }
);
</script>
