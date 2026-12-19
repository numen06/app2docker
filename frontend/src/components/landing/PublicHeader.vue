<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { ArrowRight, Menu, X } from "lucide-vue-next";
import { useAuthStore } from "@/stores/auth";
import BrandLink from "@/components/BrandLink.vue";
import Button from "@/components/ui/button/Button.vue";

defineProps({ accountLink: { type: String, default: "/register" } });
const auth = useAuthStore();
const route = useRoute();
const open = ref(false);
const toggle = ref(null);
const isAuthPage = computed(() => ["/login", "/register"].includes(route.path));
const accountLabel = computed(() => {
  if (auth.isAuthenticated) return "工作台";
  return route.path === "/register" ? "登录" : "注册账号";
});
const section = ref("/" + route.hash);
let scrollTimer;
const links = [
  ["/", "产品首页"], ["/#automation", "CLI 与 Agent"], ["/#targets", "打包类型"], ["/#delivery", "交付流程"],
  ["/support/install", "部署指南"], ["/support", "技术支持"],
];
const active = computed(() => {
  if (route.name === "landing") return section.value;
  if (route.name === "support") return route.path === "/support/install" ? route.path : "/support";
  return "";
});

// Scrolling changes only the indicator. Navigation is always initiated by a click.
function updateSection() {
  if (route.name !== "landing") return;
  // A tall viewport can reach the bottom before the last heading reaches the header.
  if (window.scrollY > 0 && window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1) {
    section.value = "/#delivery";
    return;
  }
  section.value = ["/#delivery", "/#targets", "/#automation"].find(path => {
    const el = document.getElementById(path.slice(2));
    return el && el.getBoundingClientRect().top <= 90;
  }) || "/";
}
function onScroll() {
  // Skip intermediate sections while a menu click scrolls through the page.
  clearTimeout(scrollTimer);
  scrollTimer = setTimeout(updateSection, 120);
}
async function toggleMenu(event) {
  toggle.value = event.currentTarget;
  open.value = !open.value;
  if (open.value && event.detail === 0) {
    await nextTick();
    document.querySelector("#public-menu a")?.focus();
  }
}
function dismiss() {
  if (open.value) toggle.value?.focus();
  open.value = false;
}
watch(() => route.fullPath, () => {
  open.value = false;
  clearTimeout(scrollTimer);
  if (route.name === "landing") section.value = "/" + route.hash;
});
onMounted(() => {
  if (route.name === "landing") {
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
  }
});
onBeforeUnmount(() => {
  clearTimeout(scrollTimer);
  window.removeEventListener("scroll", onScroll);
  window.removeEventListener("resize", onScroll);
});
</script>

<template>
  <header class="sticky top-0 z-30 border-b border-slate-200/80 bg-white/95 backdrop-blur"
    @keydown.esc="dismiss" @focusout="e => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) open = false }">
    <div class="mx-auto flex h-16 max-w-[1240px] items-center gap-3 px-4 sm:h-[72px] sm:gap-5 sm:px-8 xl:gap-8">
      <BrandLink class="mr-auto xl:mr-6" @click="open = false"/>
      <nav id="public-menu" aria-label="公开导航"
        :class="open ? 'flex' : 'hidden'"
        class="absolute inset-x-0 top-full max-h-[calc(100dvh-73px)] flex-col overflow-y-auto overscroll-contain lg:max-h-none lg:overflow-visible border-y bg-white p-3 shadow-md lg:static lg:mr-auto lg:flex lg:flex-row lg:items-center lg:gap-1 xl:gap-3 lg:border-0 lg:bg-transparent lg:p-0 lg:shadow-none">
        <RouterLink v-for="[to,label] in links" :key="to" :to="to" custom
          :replace="route.name === 'landing' && (to === '/' || to.startsWith('/#'))" v-slot="{ href, navigate }">
          <a :href="href" :aria-current="active === to ? 'page' : undefined"
            class="whitespace-nowrap rounded-lg px-3 py-3 text-sm font-medium hover:text-primary hover:no-underline lg:px-2 lg:py-2 xl:px-3"
            :class="active === to ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted'"
            @click="open = false; navigate($event)">{{ label }}</a>
        </RouterLink>
        <RouterLink v-if="!auth.isAuthenticated && !isAuthPage" to="/register"
          class="rounded-lg px-3 py-3 text-sm font-medium text-primary sm:hidden" @click="open = false">注册账号</RouterLink>
      </nav>
      <div class="flex items-center gap-3 whitespace-nowrap text-sm font-medium sm:gap-5">
        <RouterLink v-if="!auth.isAuthenticated && !isAuthPage" to="/login" class="text-slate-800 hover:text-primary hover:no-underline">登录</RouterLink>
        <RouterLink :to="auth.isAuthenticated ? '/app' : accountLink"
          class="items-center gap-2 rounded-lg bg-primary px-3 py-2 text-white hover:bg-blue-700 hover:no-underline sm:px-4 sm:py-2.5"
          :class="auth.isAuthenticated || isAuthPage ? 'flex' : 'hidden sm:flex'">
          {{ accountLabel }}<ArrowRight class="hidden size-4 sm:block"/>
        </RouterLink>
        <Button as="button" size="icon" variant="ghost" class="lg:hidden" aria-controls="public-menu"
          :aria-expanded="open" :aria-label="open ? '关闭菜单' : '打开菜单'" @click="toggleMenu">
          <X v-if="open"/><Menu v-else/>
        </Button>
      </div>
    </div>
    <div v-if="open" class="absolute inset-x-0 top-full -z-10 h-dvh bg-slate-900/15 lg:hidden" @click="dismiss"/>
  </header>
</template>
