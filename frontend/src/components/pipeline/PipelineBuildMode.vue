<script setup>
import MatrixFields from "./MatrixFields.vue";
import { isFileCI, fileModes, filePayload } from "@/utils/fileCI";
const props = defineProps({ formData: { type: Object, required: true } });

function selectMode(mode) {
  const form = props.formData;
  form.project_type = mode === "docker" ? "jar" : mode;
  form.config_source = mode === "github_actions" ? mode : "native";
  form.workflow_path = mode === "github_actions" ? ".github/workflows/build.yml" : null;
  Object.assign(form, filePayload(form));
}
</script>
<template>
    <UiLabel class="pipeline-field">
      构建方式
      <UiNativeSelect class="h-9 rounded-md border bg-background px-3 text-sm"
        :value="isFileCI(formData) ? formData.project_type : 'docker'"
        @change="selectMode($event.target.value)">
        <option value="docker">Docker 镜像</option>
        <option v-for="(name, value) in fileModes" :key="value" :value="value">{{ name }}</option>
      </UiNativeSelect>
    </UiLabel>
    <UiLabel v-if="formData.project_type === 'github_actions'" class="pipeline-field">
      工作流路径
      <UiInput v-model.trim="formData.workflow_path" class="h-9 rounded-md border px-3 text-sm"
        placeholder=".github/workflows/build.yml" />
    </UiLabel>
    <p v-if="formData.project_type === 'feige-android' && formData.branch === 'master' && formData.pipeline_id" class="pipeline-field--full text-sm text-muted-foreground">
      正式版固定从 master 手动构建。构建制品使用临时签名，正式包请从更新中心下载。
    </p>
    <p v-else-if="formData.project_type === 'matrix' || formData.flow?.build" class="pipeline-field--full text-sm text-muted-foreground">
      {{ formData.flow?.build ? '按流水线 YAML 构建，产物校验通过后统一归档。' : '保存流水线后，配置构建命令和产物清单。' }}
    </p>
    <p v-else-if="isFileCI(formData)" class="pipeline-field--full text-sm text-muted-foreground">
      仅限 NUC 授权仓库，构建后归档文件，不推送或部署。{{ formData.project_type === 'github_actions'
        ? '工作流在断网容器中执行。' : '固定使用 dev 分支。' }}
    </p>
    <MatrixFields v-if="formData.pipeline_id && formData.flow && (formData.project_type === 'matrix' || formData.flow.build)"
      :flow="formData.flow"/>
</template>
