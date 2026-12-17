<template>
  <div class="login-shell flex min-h-dvh flex-col text-slate-950">
    <PublicHeader :register-link="registerLink"/>
    <main class="mx-auto grid w-full max-w-[1152px] flex-1 content-center items-center gap-12 px-5 py-10 sm:px-10 lg:grid-cols-[1fr_420px] lg:gap-20">
      <section class="hidden min-w-0 lg:block" aria-label="平台介绍">
        <div class="mb-3 flex items-center gap-2 text-sm font-semibold text-blue-700">
          <span class="h-0.5 w-7 bg-blue-600"></span>团队 CI/CD 平台
        </div>
        <h2 class="text-3xl font-bold leading-tight tracking-tight xl:text-4xl">从代码到部署，<span class="text-blue-600">每一步都可追踪</span></h2>
        <DeliveryGraphic class="mx-auto mt-6 max-h-[min(44vh,360px)]"/>
      </section>
      <Card class="mx-auto w-full max-w-[420px] overflow-hidden rounded-2xl border-slate-200/90 bg-white shadow-[0_16px_56px_-20px_#1e42943d]">
        <CardHeader class="gap-2 px-6 pb-6 pt-8 sm:px-9 sm:pt-9">
          <h1 class="text-[26px] font-bold tracking-tight">登录工作台</h1>
          <p class="text-sm text-slate-500">使用团队账号管理构建、制品和部署。</p>
        </CardHeader>
        <CardContent class="px-6 pb-6 sm:px-9">
          <form class="space-y-5" @submit.prevent="handleLogin">
            <div class="space-y-2">
              <Label for="login-user">用户名</Label>
              <div class="relative">
                <UserRound aria-hidden="true" class="pointer-events-none absolute left-3.5 top-1/2 size-[18px] -translate-y-1/2 text-slate-400"/>
                <Input id="login-user" v-model="username" type="text" autocomplete="username"
                  class="!h-12 rounded-lg pl-11 text-base" placeholder="请输入用户名" required/>
              </div>
            </div>
            <div class="space-y-2">
              <Label for="login-pass">密码</Label>
              <div class="relative">
                <LockKeyhole aria-hidden="true" class="pointer-events-none absolute left-3.5 top-1/2 size-[18px] -translate-y-1/2 text-slate-400"/>
                <Input id="login-pass" v-model="password" :type="visible ? 'text' : 'password'" autocomplete="current-password"
                  class="!h-12 rounded-lg px-11 text-base" placeholder="请输入密码" required/>
                <Button variant="ghost" size="icon" class="absolute right-1.5 top-1/2 -translate-y-1/2 text-slate-500"
                  :aria-label="visible ? '隐藏密码' : '显示密码'" :aria-pressed="visible" @click="visible = !visible">
                  <EyeOff v-if="visible"/><Eye v-else/>
                </Button>
              </div>
            </div>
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
        </CardContent>
        <CardFooter class="flex-row items-center justify-center gap-1 px-6 py-5 text-sm text-slate-500">
          还没有账号？<RouterLink :to="registerLink" class="font-medium text-primary">立即注册</RouterLink>
        </CardFooter>
      </Card>
    </main>
    <footer class="flex items-center justify-center gap-4 px-4 pb-6 text-xs text-slate-500">
      <RouterLink to="/" class="text-inherit">返回首页</RouterLink>
      <span v-if="appVersion">App2Docker v{{ appVersion }}</span>
      <a :href="GITEE_REPO_URL" target="_blank" rel="noopener noreferrer" class="text-inherit">Gitee</a>
    </footer>

    <UserCenterModal
      v-if="showChangePassword"
      v-model:show="showChangePassword"
      :username="loginUsername || ''"
      :require-password-change="true"
      @password-changed="handlePasswordChangeSuccess"
    />
  </div>
</template>

<script setup>
import axios from "axios";
import { ArrowRight, Eye, EyeOff, LockKeyhole, UserRound } from "lucide-vue-next";
import PublicHeader from "./landing/PublicHeader.vue";
import DeliveryGraphic from "./landing/DeliveryGraphic.vue";
import { computed, onMounted, ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { parseLoginRedirect } from "@/utils/auth";
import { useAuthStore } from "@/stores/auth";
import { useTeamStore } from "@/stores/team";
import Button from "@/components/ui/button/Button.vue";
import Card from "@/components/ui/card/Card.vue";
import CardHeader from "@/components/ui/card/CardHeader.vue";
import CardContent from "@/components/ui/card/CardContent.vue";
import CardFooter from "@/components/ui/card/CardFooter.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";
import UserCenterModal from "@/components/UserCenterModal.vue";

const GITEE_REPO_URL ="https://gitee.com/numen06/app2docker";

const router = useRouter();
const route = useRoute();
const authStore = useAuthStore();
const teamStore = useTeamStore();

const registerLink = computed(() => {
  const redirect = parseLoginRedirect(route.query.redirect);
  if (!redirect) return"/register";
  return `/register?redirect=${encodeURIComponent(redirect)}`;
});

const appVersion = ref("");
const username = ref("");
const password = ref("");
const visible = ref(false);
const rememberMe = ref(true);
const loading = ref(false);
const error = ref("");
const showChangePassword = ref(false);
const loginToken = ref(null);
const loginUsername = ref(null);

onMounted(async () => {
  try {
    const res = await axios.get("/api/public/version");
    if (res.data?.success && res.data.version) {
      appVersion.value = res.data.version;
    }
  } catch {
    /* optional */
  }
});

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
    visible.value = false;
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

<style scoped>
.login-shell {
  background: radial-gradient(ellipse at 18% 45%, #e6f0ff, transparent 60%),
    linear-gradient(125deg, #f8fbff 20%, #f3f7ff 75%, #e8f0ff);
}
</style>
