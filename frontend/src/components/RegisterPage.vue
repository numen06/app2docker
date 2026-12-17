<template>
  <AuthLayout register>
    <form class="space-y-5" @submit.prevent="submit">
      <AuthField id="reg-user" v-model="username" label="用户名" autocomplete="username" placeholder="请输入用户名" required/>
      <AuthField id="reg-email" v-model="email" type="email" label="邮箱（选填）" autocomplete="email" placeholder="name@example.com"/>
      <AuthField id="reg-pass" v-model="password" type="password" label="密码" autocomplete="new-password"
        placeholder="至少 6 位" minlength="6" :loading="loading" required/>
      <p v-if="error" role="alert" class="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{{ error }}</p>
      <Button type="submit" class="h-12 w-full rounded-lg text-base shadow-md shadow-blue-500/15" :loading="loading">
        {{ loading ? '注册中…' : '注册并登录' }}<ArrowRight v-if="!loading"/>
      </Button>
    </form>
  </AuthLayout>
</template>

<script setup>
import axios from "axios";
import { ArrowRight } from "lucide-vue-next";
import { ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import AuthLayout from "./AuthLayout.vue";
import AuthField from "./AuthField.vue";
import { parseLoginRedirect } from "@/utils/auth";
import { useAuthStore } from "@/stores/auth";
import { useTeamStore } from "@/stores/team";
import Button from "@/components/ui/button/Button.vue";

const router = useRouter();
const route = useRoute();
const authStore = useAuthStore();
const teamStore = useTeamStore();

const username = ref("");
const password = ref("");
const email = ref("");
const loading = ref(false);
const error = ref("");

async function submit() {
  if (loading.value) return;
  error.value = "";
  loading.value = true;
  try {
    const res = await axios.post("/api/register", {
      username: username.value.trim(),
      password: password.value,
      email: email.value.trim() || undefined,
    });
    const d = res.data || {};
    if (!d.success || !d.token) {
      error.value = d.detail || d.error || "注册失败";
      loading.value = false;
      return;
    }
    authStore.setSession({
      token: d.token,
      username: d.username,
      remember: true,
    });
    try {
      await authStore.fetchMe();
    } catch {
      /* ignore */
    }
    const redirect = parseLoginRedirect(route.query.redirect);
    if (redirect) {
      await router.replace(redirect);
      loading.value = false;
      return;
    }
    await teamStore.fetchTeams();
    const id = teamStore.currentTeamId;
    if (id) {
      await router.replace("/app/dashboard");
    } else if (authStore.isGlobalAdmin) {
      await router.replace("/app/dashboard");
    } else {
      await router.replace("/onboarding");
    }
    loading.value = false;
  } catch (e) {
    const detail = e?.response?.data?.detail;
    error.value =
      typeof detail === "string"
        ? detail
        : e?.response?.data?.error || e?.message || "注册失败，请稍后重试";
    loading.value = false;
  }
}
</script>
