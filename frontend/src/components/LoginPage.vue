<template>
  <AuthLayout>
    <form class="space-y-5" @submit.prevent="handleLogin">
      <AuthField id="login-user" v-model="username" label="用户名" autocomplete="username" placeholder="请输入用户名" required/>
      <AuthField id="login-pass" v-model="password" type="password" label="密码" autocomplete="current-password"
        placeholder="请输入密码" :loading="loading" required/>
      <div class="flex items-center justify-between text-sm">
        <UiLabel class="flex cursor-pointer items-center gap-2">
          <UiCheckbox v-model="rememberMe" type="checkbox" class="size-4 rounded border-input"/>记住我
        </UiLabel>
        <RouterLink to="/support" class="font-medium text-primary">技术支持</RouterLink>
      </div>
      <p v-if="error" role="alert" class="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{{ error }}</p>
      <Button type="submit" class="h-12 w-full rounded-lg text-base shadow-md shadow-blue-500/15" :loading="loading">
        {{ loading ? '登录中…' : '登录' }}<ArrowRight v-if="!loading"/>
      </Button>
    </form>
  </AuthLayout>
  <UserCenterModal
    v-if="showChangePassword"
    v-model:show="showChangePassword"
    :username="loginUsername || ''"
    :require-password-change="true"
    @password-changed="handlePasswordChangeSuccess"
  />
</template>

<script setup>
import axios from "axios";
import { ArrowRight } from "lucide-vue-next";
import { ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import AuthLayout from "./AuthLayout.vue";
import AuthField from "./AuthField.vue";
import { parseLoginRedirect } from "@/utils/auth";
import { useAuthStore } from "@/stores/auth";
import { useTeamStore } from "@/stores/team";
import Button from "@/components/ui/button/Button.vue";
import UserCenterModal from "@/components/UserCenterModal.vue";

const router = useRouter();
const route = useRoute();
const authStore = useAuthStore();
const teamStore = useTeamStore();

const username = ref("");
const password = ref("");
const rememberMe = ref(true);
const loading = ref(false);
const error = ref("");
const showChangePassword = ref(false);
const loginToken = ref(null);
const loginUsername = ref(null);

async function finishLogin(token, name) {
  authStore.setSession({
    token,
    username: name,
    remember: rememberMe.value,
  });
  const redirect = parseLoginRedirect(route.query.redirect);
  if (redirect) {
    await router.replace(redirect);
    return;
  }
  try {
    await authStore.fetchMe();
  } catch {
    /* ignore */
  }
  await teamStore.fetchTeams();
  const id = teamStore.currentTeamId;
  if (id) {
    await teamStore.setCurrentTeam(id);
    await router.replace("/app/dashboard");
  } else if (authStore.isGlobalAdmin) {
    await router.replace("/app/dashboard");
  } else {
    await router.replace("/onboarding");
  }
}

async function handleLogin() {
  if (loading.value) return;
  error.value = "";
  loading.value = true;
  try {
    const res = await axios.post("/api/login", {
      username: username.value.trim(),
      password: password.value,
    });
    if (res.data.success) {
      if (res.data.require_password_change) {
        loginToken.value = res.data.token;
        loginUsername.value = res.data.username;
        axios.defaults.headers.common.Authorization = `Bearer ${res.data.token}`;
        showChangePassword.value = true;
        loading.value = false;
        return;
      }
      await finishLogin(res.data.token, res.data.username);
      loading.value = false;
    } else {
      error.value = res.data.error || "登录失败";
      loading.value = false;
    }
  } catch (err) {
    if (err.response) {
      const status = err.response.status;
      if (status === 401) {
        error.value = "用户名或密码错误";
      } else {
        error.value =
          err.response.data?.error ||
          err.response.data?.detail || "登录失败，请检查用户名和密码";
      }
    } else if (err.request) {
      error.value = "网络连接失败，请检查网络设置";
    } else {
      error.value = "登录失败，请稍后重试";
    }
    loading.value = false;
  }
}

async function handlePasswordChangeSuccess() {
  await finishLogin(loginToken.value, loginUsername.value);
  showChangePassword.value = false;
}
</script>
