<template>
  <div class="auth-shell flex min-h-dvh flex-col text-slate-950">
    <PublicHeader :account-link="switchLink"/>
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
          <h1 class="text-[26px] font-bold tracking-tight">{{ register ? '创建账号' : '登录工作台' }}</h1>
          <p class="text-sm text-slate-500">
            {{ register ? '注册后即可创建或加入团队。' : '使用团队账号管理构建、制品和部署。' }}
          </p>
        </CardHeader>
        <CardContent class="px-6 pb-6 sm:px-9">
          <slot/>
        </CardContent>
        <CardFooter class="flex-row items-center justify-center gap-1 px-6 py-5 text-sm text-slate-500">
          {{ register ? '已有账号？' : '还没有账号？' }}
          <RouterLink :to="switchLink" class="font-medium text-primary">{{ register ? '去登录' : '立即注册' }}</RouterLink>
        </CardFooter>
      </Card>
    </main>
    <footer class="flex items-center justify-center gap-4 px-4 pb-6 text-xs text-slate-500">
      <RouterLink to="/" class="text-inherit">返回首页</RouterLink>
      <span v-if="appVersion">App2Docker v{{ appVersion }}</span>
      <a :href="GITEE_REPO_URL" target="_blank" rel="noopener noreferrer" class="text-inherit">Gitee</a>
    </footer>
  </div>
</template>

<script setup>
import axios from "axios";
import { computed, onMounted, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";
import { parseLoginRedirect } from "@/utils/auth";
import PublicHeader from "./landing/PublicHeader.vue";
import DeliveryGraphic from "./landing/DeliveryGraphic.vue";
import Card from "@/components/ui/card/Card.vue";
import CardHeader from "@/components/ui/card/CardHeader.vue";
import CardContent from "@/components/ui/card/CardContent.vue";
import CardFooter from "@/components/ui/card/CardFooter.vue";

const props = defineProps({ register: Boolean });
const route = useRoute();
const GITEE_REPO_URL = "https://gitee.com/numen06/app2docker";
const appVersion = ref("");
const switchLink = computed(() => {
  const path = props.register ? "/login" : "/register";
  const redirect = parseLoginRedirect(route.query.redirect);
  return redirect ? path + "?redirect=" + encodeURIComponent(redirect) : path;
});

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
</script>

<style scoped>
.auth-shell {
  background: radial-gradient(ellipse at 18% 45%, #e6f0ff, transparent 60%),
    linear-gradient(125deg, #f8fbff 20%, #f3f7ff 75%, #e8f0ff);
}
</style>
