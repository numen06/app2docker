<template>
  <form @submit.prevent="changePassword" @input="error = success = ''">
    <PageToolbar v-if="workspace" title="登录密码" icon="lock">
      <template #actions>
        <Button size="sm" type="submit" :disabled="!canSubmit" :loading="loading">
          {{ loading ? '保存中…' : '保存修改' }}
        </Button>
      </template>
    </PageToolbar>
    <p v-if="workspace" class="mb-3 text-xs text-muted-foreground">请输入当前密码，再设置并确认新密码。新密码至少 6 位。</p>
    <div :class="workspace ? 'grid gap-4 @min-[49rem]/workspace:grid-cols-3' : 'space-y-4'">
      <AuthField id="password-current" v-model="current" type="password" label="当前密码"
        autocomplete="current-password" :loading="loading" required />
      <AuthField id="password-new" v-model="next" type="password" label="新密码"
        autocomplete="new-password" placeholder="至少 6 位" minlength="6" :loading="loading" required />
      <AuthField id="password-confirm" v-model="confirm" type="password" label="确认新密码"
        autocomplete="new-password" minlength="6" :loading="loading" required />
    </div>
    <p v-if="confirm && next !== confirm" role="alert" class="mt-3 text-sm text-destructive">两次输入的密码不一致</p>
    <AlertBanner :message="error" />
    <AlertBanner :message="success" variant="success" />
    <Button v-if="!workspace" class="mt-4" type="submit" :disabled="!canSubmit" :loading="loading">
      {{ loading ? '修改中…' : '修改密码' }}
    </Button>
  </form>
</template>

<script setup>
import { computed, ref } from "vue";
import axios from "axios";
import PageToolbar from "@/components/ui/PageToolbar.vue";
import AuthField from "./AuthField.vue";
import Button from "@/components/ui/button/Button.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";

const props = defineProps({ loginToken: String, workspace: Boolean });
const emit = defineEmits(["password-changed"]);
const current = ref("");
const next = ref("");
const confirm = ref("");
const error = ref("");
const success = ref("");
const loading = ref(false);
const canSubmit = computed(() => current.value && next.value.length >= 6 && next.value === confirm.value);

async function changePassword() {
  if (!canSubmit.value || loading.value) return;
  loading.value = true;
  error.value = success.value = "";
  try {
    const { data } = await axios.post("/api/change-password", {
      old_password: current.value,
      new_password: next.value,
    }, props.loginToken ? { headers: { Authorization: "Bearer " + props.loginToken } } : {});
    if (!data.success) {
      error.value = data.error || "修改密码失败";
      return;
    }
    current.value = next.value = confirm.value = "";
    success.value = "密码修改成功";
    emit("password-changed");
  } catch (err) {
    error.value = err.response?.data?.error || err.response?.data?.detail || "修改密码失败";
  } finally {
    loading.value = false;
  }
}
</script>
