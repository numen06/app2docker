<script setup>
import { computed, ref } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { ArrowRight, ArrowUpRight, Bot, BookOpen, GitBranch, PackageCheck, Terminal, Server, ShieldCheck, Boxes, CodeXml, Layers, Search, Workflow } from 'lucide-vue-next'
import BrandLink from './BrandLink.vue'
import AutomationShowcase from './landing/AutomationShowcase.vue'
import BuildTargets from './landing/BuildTargets.vue'
import PublicHeader from './landing/PublicHeader.vue'
import DeliveryGraphic from './landing/DeliveryGraphic.vue'

const auth = useAuthStore()
const choice = ref('image')
const scenarios = [
  { value:'image', label:'Docker 镜像', guide:'delivery', steps:[
    [GitBranch,'选择代码','连接 Git 仓库并指定分支，也可以直接上传构建文件。'],
    [Layers,'构建镜像','复用 Dockerfile 模板，配置服务、资源包和镜像标签。'],
    [Boxes,'推送仓库','确认版本后推送到目标镜像仓库，或导出离线镜像包。'],
    [Server,'部署与验证','在目标主机触发部署，检查容器状态、日志和业务入口。'],
  ] },
  { value:'android', label:'Android 打包', guide:'android', steps:[
    [GitBranch,'接入项目','为匹配预设的项目选择 Android QA 模式，确认开发分支。'],
    [Terminal,'测试与打包','在独立构建环境运行测试，用临时签名生成验证包。'],
    [PackageCheck,'校验 APK','核对包名、版本号、签名指纹和文件摘要。'],
    [ShieldCheck,'确认发布状态','下载制品验证构建结果。正式测试分发需要单独的签名和发布授权。'],
  ] },
  { value:'workflow', label:'YAML 工作流', guide:'workflow', steps:[
    [CodeXml,'编写工作流','使用 GitHub Actions 核心语法定义触发条件和作业。'],
    [Workflow,'编排任务','通过 needs 指定先后顺序，用 run 执行构建脚本。'],
    [ShieldCheck,'授权凭证','按流水线分配凭证，仅在需要的步骤中引用。'],
    [PackageCheck,'归档产物','上传构建目录，在历史构建中查看每一步的耗时和结果。'],
  ] },
]
const current = computed(() => scenarios.find(s => s.value === choice.value))
const topics = [
  [Boxes, '构建资源', '管理数据源、镜像仓库、模板和资源包。', 'datasource'],
  [Workflow, '流水线与制品', '从首次运行到查询版本、校验文件和追踪任务。', 'pipeline'],
  [Server, '主机与部署', '接入 Rust 客户端，配置 Docker 和 Compose 部署。', 'host'],
  [ShieldCheck, '团队与权限', '邀请成员、分配角色，控制各项资源的使用范围。', 'team'],
]
const query = ref('')
</script>

<template>
  <div class="min-h-dvh bg-background text-foreground">
    <PublicHeader/>
    <main>
      <section class="hero relative isolate overflow-hidden border-b border-blue-100">
        <div class="mx-auto grid max-w-[1240px] items-center px-5 pb-6 pt-12 sm:px-8 md:grid-cols-[.98fr_1.02fr] md:py-14 lg:py-16">
          <div class="z-10">
            <div class="mb-6 flex items-center gap-2 text-sm font-semibold tracking-wide text-blue-700">
              <span class="h-0.5 w-7 bg-blue-600"></span>自托管 CI/CD 平台
            </div>
            <h1 class="text-[clamp(2.25rem,4.45vw,3.85rem)] font-bold leading-[1.22] tracking-[-0.045em]">
              从代码到部署，<br/><span class="text-blue-600">每一步都可追踪</span>
            </h1>
            <p class="mt-6 max-w-[30em] text-base leading-[1.9] text-slate-600 lg:text-lg">
              在 Qwen Code、Kimi Code CLI 或 Qoder 中发起构建、追踪日志。用 Rust Agent 接入内网主机，分担镜像构建，按授权部署应用。
            </p>
            <div class="mt-8 flex flex-wrap gap-3 font-medium">
              <RouterLink :to="auth.isAuthenticated ? '/app' : '/register'" class="inline-flex items-center gap-3 rounded-lg bg-primary px-5 py-3 text-white shadow-lg shadow-blue-500/15 hover:bg-blue-700 hover:no-underline">{{ auth.isAuthenticated ? '进入工作台' : '开始使用' }} <ArrowRight class="size-4"/></RouterLink>
              <RouterLink to="/app/user-center?tab=appkeys" class="inline-flex items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-4 py-3 text-blue-700 hover:bg-blue-100 hover:no-underline"><Bot class="size-5"/>连接 AI Agent</RouterLink>
              <RouterLink to="/support/install" class="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-5 py-3 text-slate-800 hover:border-blue-400 hover:text-primary hover:no-underline"><BookOpen class="size-[18px]"/>部署指南</RouterLink>
            </div>
          </div>
          <div class="relative mx-auto w-full max-w-[500px] md:max-w-none">
            <DeliveryGraphic/>
          </div>
        </div>
      </section>

      <div class="border-b">
        <div class="mx-auto flex max-w-[1240px] flex-wrap items-center gap-x-6 gap-y-3 px-5 py-5 text-sm sm:px-8">
          <span class="text-slate-500">代码托管与 CI/CD</span>
          <RouterLink v-for="(platform,i) in ['GitHub', 'Gitee', 'GitLab', '云效 Codeup']" :key="platform"
            :to="'/support/git-ci#step-'+(i+1)" class="inline-flex items-center gap-2 font-semibold text-slate-800 hover:text-primary hover:no-underline">
            <GitBranch :class="['text-slate-900','text-red-600','text-orange-500','text-blue-600'][i]" class="size-4"/>{{ platform }}
          </RouterLink>
          <RouterLink to="/support/git-ci" class="inline-flex items-center gap-1 font-medium sm:ml-auto">接入 CI/CD <ArrowRight class="size-4"/></RouterLink>
        </div>
      </div>
      <AutomationShowcase/>
      <BuildTargets/>
      <section id="delivery" class="mx-auto max-w-[1240px] scroll-mt-16 px-5 py-14 sm:px-8 lg:py-20">
        <div class="flex flex-wrap items-center justify-between gap-5">
          <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">选择你的交付流程</h2>
          <UiTabs v-model="choice" :items="scenarios" class="max-w-full"/>
        </div>
        <div :key="choice" class="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4" aria-live="polite">
          <article v-for="([icon,title,body],idx) in current.steps" :key="title" class="panel p-5 sm:p-6 supports-[grid-template-rows:subgrid]:grid supports-[grid-template-rows:subgrid]:row-span-3 grid-rows-subgrid gap-y-0">
            <div class="mb-5 flex items-center justify-between">
              <span class="rounded-xl bg-primary/10 p-3 text-primary"><component :is="icon" class="size-6"/></span>
              <span class="font-mono text-sm tracking-widest text-slate-400">0{{ idx + 1 }}</span>
            </div>
            <h3 class="text-lg font-semibold">{{ title }}</h3>
            <p class="mt-2 text-sm leading-6 text-slate-600">{{ body }}</p>
          </article>
        </div>
        <RouterLink :to="'/support/' + current.guide" class="mt-6 inline-flex items-center gap-2 text-sm font-semibold">查看{{ current.label }}教程 <ArrowRight class="size-4"/></RouterLink>
      </section>

      <section class="border-y bg-slate-50">
        <div class="mx-auto grid max-w-[1240px] gap-10 px-5 py-14 sm:px-8 lg:grid-cols-[2fr_3fr] lg:gap-20 lg:py-20">
          <div class="self-center">
            <h2 class="text-2xl font-bold sm:text-3xl">技术支持</h2>
            <p class="mb-6 mt-3 text-slate-600">查找部署步骤、模块用法和常见问题。</p>
            <form role="search" class="flex items-center gap-2 panel p-2 focus-within:ring-2 focus-within:ring-blue-200" @submit.prevent="$router.push({path:'/support',query:{q:query.trim()||undefined}})">
              <Search class="ml-2 size-5 shrink-0 text-slate-400"/>
              <UiInput v-model="query" type="search" aria-label="搜索帮助文档" placeholder="例如，怎么部署应用？" class="border-0 px-1 shadow-none focus-visible:ring-0"/>
              <UiButton type="submit" aria-label="搜索"><ArrowRight/></UiButton>
            </form>
            <RouterLink to="/support" class="mt-5 inline-flex items-center gap-1 text-sm font-medium">浏览全部文档 <ArrowUpRight class="size-4"/></RouterLink>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <RouterLink v-for="[icon,title,desc,slug] in topics" :key="slug" :to="'/support/'+slug" class="panel p-5 supports-[grid-template-rows:subgrid]:grid supports-[grid-template-rows:subgrid]:row-span-2 grid-rows-subgrid gap-y-0 transition-colors hover:border-blue-300 hover:no-underline hover:shadow-sm">
              <span class="flex items-center gap-2 font-semibold"><component :is="icon" class="size-5 text-primary"/>{{ title }}</span>
              <p class="mt-2 text-sm leading-6 text-slate-600">{{ desc }}</p>
            </RouterLink>
          </div>
        </div>
      </section>
    </main>
    <footer class="mx-auto flex max-w-[1240px] flex-wrap items-center gap-4 px-5 py-8 text-sm text-slate-500 sm:px-8">
      <BrandLink class="mr-auto"/>
      <RouterLink class="text-slate-600" to="/support">技术支持</RouterLink>
      <RouterLink class="text-slate-600" :to="auth.isAuthenticated ? '/app' : '/login'">{{ auth.isAuthenticated ? '工作台' : '登录' }}</RouterLink>
    </footer>
  </div>
</template>

<style scoped>
.hero { background: radial-gradient(ellipse 48% 95% at 77% 47%, #d9ebff 0%, transparent 95%), linear-gradient(120deg, #fff 6%, #f4f9ff 85%); }
.hero::before { content:""; position:absolute; inset:0; z-index:-1; background:radial-gradient(#6a9fea66 .85px, transparent 1px) 0 0/19px 19px; mask-image:linear-gradient(95deg,transparent 28%, #000 88%); }
@media (max-width:767px) { .hero::before {mask-image:linear-gradient(transparent 40%, #000);} .hero {background:linear-gradient(#fff,#ebf4ff);} }
</style>
