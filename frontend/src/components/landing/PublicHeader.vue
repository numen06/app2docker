<script setup>
import { useAuthStore } from "@/stores/auth";
import { Box, ArrowRight } from "lucide-vue-next";
const auth = useAuthStore();
</script>

<template>
  <header class="sticky top-0 z-30 border-b border-slate-200/80 bg-white/95 backdrop-blur">
    <div class="mx-auto flex h-16 max-w-[1240px] items-center gap-3 px-4 sm:h-[72px] sm:gap-8 sm:px-8">
      <RouterLink to="/" aria-label="App2Docker 首页" title="返回首页" class="mr-auto flex items-center gap-2 text-[17px] font-bold tracking-tight text-slate-950 hover:no-underline sm:mr-6 sm:text-xl">
        <span class="grid size-8 place-items-center rounded-[10px] bg-gradient-to-br from-blue-500 to-blue-700 text-white shadow-sm sm:size-9">
          <Box :size="23" :stroke-width="2.2"/>
        </span>
        App2Docker
      </RouterLink>
      <nav class="flex items-center gap-7 whitespace-nowrap text-sm font-medium text-slate-600 sm:mr-auto" aria-label="公开导航">
        <RouterLink to="/" exact-active-class="text-primary" class="hidden text-inherit hover:text-primary hover:no-underline md:inline">产品首页</RouterLink>
        <RouterLink v-if="$route.name === 'landing'" to="/#targets" class="hidden text-inherit hover:text-primary hover:no-underline lg:inline">打包类型</RouterLink>
        <RouterLink v-if="$route.name === 'landing'" to="/#delivery" class="hidden text-inherit hover:text-primary hover:no-underline md:inline">交付流程</RouterLink>
        <RouterLink to="/support/install" class="hidden text-inherit hover:text-primary hover:no-underline lg:inline">部署指南</RouterLink>
        <RouterLink to="/support" :class="$route.name === 'support' ? 'text-primary' : 'text-slate-600'" class="hover:text-primary hover:no-underline">技术支持</RouterLink>
      </nav>
      <div class="flex items-center gap-5 text-sm font-medium">
        <RouterLink v-if="!auth.isAuthenticated" to="/login" class="text-slate-800 hover:text-primary hover:no-underline">登录</RouterLink>
        <RouterLink :to="auth.isAuthenticated ? '/app' : '/register'" class="hidden items-center gap-2 rounded-lg bg-primary px-4 py-2.5 text-white hover:bg-blue-700 hover:no-underline sm:flex" :class="{'max-sm:flex':auth.isAuthenticated}">
          {{ auth.isAuthenticated ? '工作台' : '注册账号' }}<ArrowRight class="hidden size-4 sm:block"/>
        </RouterLink>
      </div>
    </div>
  </header>
</template>
