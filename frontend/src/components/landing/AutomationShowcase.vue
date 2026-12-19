<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { ArrowRight, Bot, Check, Copy, Network, Server, SquareTerminal, Boxes, Container } from 'lucide-vue-next'
import { copyToClipboard } from '@/utils/clipboard'

const commands = [
  { label:'构建镜像', prompt:'构建当前已推送的提交，不推送镜像。', command:'app2docker build --source git --no-push --json' },
  { label:'查流水线', prompt:'列出我所在团队可用的流水线。', command:'app2docker pipeline list --json' },
  { label:'跟踪日志', prompt:'实时查看指定任务的日志。请替换 TASK_ID。', command:'app2docker task logs TASK_ID --follow' },
]
const modes = [
  { label:'内网代理', targets:[[Container, 'Portainer'], [SquareTerminal, 'SSH 主机']],
    text:'发现本机 Portainer，或代理已登记的内网地址。凭证验证后，每台目标主机独立管理。' },
  { label:'分担构建', targets:[[Boxes, '构建镜像'], [Server, '回传镜像']],
    text:'空闲的独立 Agent 接收同团队的单架构 Docker 镜像构建任务，完成后将镜像回传服务端。' },
  { label:'执行部署', targets:[[Container, 'Docker'], [Boxes, 'Compose']],
    text:'新主机默认用于部署，发布权限单独开启。授权后按已有配置部署，回传执行日志和检查结果。' },
]
const commandIndex = ref(0)
const modeIndex = ref(0)
const example = computed(() => commands[commandIndex.value])
const mode = computed(() => modes[modeIndex.value])
const feedback = ref('')
let timer
async function copy() {
  const current = example.value
  const copied = await copyToClipboard(current.command)
  if (current !== example.value) return
  feedback.value = copied ? '已复制' : '请手动复制'
  clearTimeout(timer)
  timer = setTimeout(() => { feedback.value = '' }, 2200)
}
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <section id="automation" aria-label="CLI 与 Agent" class="scroll-mt-20 border-b bg-slate-50/80">
    <div class="mx-auto grid max-w-[1240px] gap-6 px-5 py-12 sm:px-8 lg:grid-cols-2 lg:gap-y-0 lg:py-16">
      <article class="panel flex min-w-0 flex-col p-5 sm:p-7 lg:row-span-4 lg:grid lg:grid-rows-subgrid">
        <h2 class="flex items-center gap-3 text-2xl font-bold tracking-tight">
          <span class="rounded-xl bg-blue-50 p-2 text-blue-600"><Bot/></span>AI + CLI
        </h2>
        <p class="mt-4 leading-7 text-slate-600">加载 <code class="whitespace-nowrap text-sm text-blue-700">app2docker-build</code> Skill 后，AI 编码助手可调用 CLI 提交构建、读取 JSON 结果，并根据日志定位失败步骤。</p>
        <div class="mt-5 flex-1 space-y-4">
          <div class="choices" role="group" aria-label="CLI 示例">
            <UiButton v-for="(item,i) in commands" :key="item.label" variant="ghost" size="compact"
              :aria-pressed="i===commandIndex" @click="commandIndex=i; feedback=''">{{ item.label }}</UiButton>
          </div>
          <div class="flex min-h-[204px] flex-col overflow-hidden rounded-xl bg-[#0e1d38] text-white">
            <div class="flex items-center justify-between border-b border-white/10 px-4 py-2 text-xs text-blue-100">
              <span class="inline-flex items-center gap-2"><SquareTerminal class="size-4"/>命令示例</span>
              <UiButton size="compact" variant="ghost" class="h-8 px-2 text-xs hover:bg-white/10 hover:text-white"
                aria-label="复制 CLI 命令" @click="copy">
                <Check v-if="feedback==='已复制'"/><Copy v-else/><span aria-live="polite">{{ feedback || '复制' }}</span>
              </UiButton>
            </div>
            <div class="flex flex-1 flex-col justify-center gap-3 p-4 sm:px-5" aria-live="polite">
              <p class="text-sm leading-6 text-blue-100">{{ example.prompt }}</p>
              <div class="flex items-start gap-2 font-mono text-[13px] leading-6 sm:text-sm">
                <span aria-hidden="true" class="select-none text-sky-400">$</span>
                <code class="select-all text-teal-200">
                  <template v-for="(word,i) in example.command.split(' ')" :key="i">{{ i ? ' ' : '' }}<span class="whitespace-nowrap">{{ word }}</span></template>
                </code>
              </div>
            </div>
          </div>
        </div>
        <RouterLink class="guide" to="/support/api-docs#step-2">配置 CLI 与 AI 助手 <ArrowRight class="size-4"/></RouterLink>
      </article>

      <article class="panel flex min-w-0 flex-col p-5 sm:p-7 lg:row-span-4 lg:grid lg:grid-rows-subgrid">
        <h2 class="flex items-center gap-3 text-2xl font-bold tracking-tight">
          <span class="rounded-xl bg-teal-50 p-2 text-teal-700"><Network/></span>Rust Agent
        </h2>
        <p class="mt-4 leading-7 text-slate-600">一条命令接入 Linux 主机。独立 Agent 空闲时可切换构建和部署用途。内置和独立 Agent 都能代理多台内网主机。</p>
        <div class="mt-5 flex-1 space-y-4">
          <div class="choices" role="group" aria-label="Rust Agent 能力">
            <UiButton v-for="(item,i) in modes" :key="item.label" variant="ghost" size="compact"
              :aria-pressed="i===modeIndex" @click="modeIndex=i">{{ item.label }}</UiButton>
          </div>
          <div class="network flex min-h-[204px] flex-col justify-center rounded-xl border border-blue-100 p-4 sm:px-5" aria-live="polite">
            <div class="flex items-center justify-center" aria-hidden="true">
              <div class="flex flex-col items-center gap-2 rounded-xl bg-blue-600 px-3 py-4 text-xs font-semibold text-white shadow-lg shadow-blue-600/15 sm:px-6 sm:text-sm">
                <Server class="size-6"/>Rust Agent
              </div>
              <svg class="h-24 min-w-6 max-w-24 flex-1" viewBox="0 0 96 96" preserveAspectRatio="none" fill="none">
                <path d="M0 48H36Q48 48 48 36V32Q48 20 60 20H96M36 48Q48 48 48 60V64Q48 76 60 76H96" stroke="#6595ed" stroke-width="2"/>
              </svg>
              <div class="grid gap-4">
                <div v-for="([icon,name]) in mode.targets" :key="name" class="flex h-10 items-center gap-2 whitespace-nowrap rounded-lg border border-blue-100 bg-white px-2 text-xs font-medium text-slate-800 shadow-sm sm:px-4 sm:text-sm">
                  <component :is="icon" class="size-4 text-blue-600"/>{{ name }}
                </div>
              </div>
            </div>
            <p class="mt-4 text-sm leading-6 text-slate-700">{{ mode.text }}</p>
          </div>
        </div>
        <RouterLink class="guide" to="/support/host">接入 Rust Agent <ArrowRight class="size-4"/></RouterLink>
      </article>
    </div>
  </section>
</template>

<style scoped>
.choices { display:flex; gap:.25rem; }
.choices button { flex:1 1 0; min-width:0; padding:.5rem .125rem; color:#475569; font-size:clamp(.75rem,3.4vw,.875rem); }
.choices button[aria-pressed=true] { color:#1d4ed8; background:#eaf2ff; }
.network { background:radial-gradient(#bad4fc90 1px,transparent 1px) 0 0/16px 16px,linear-gradient(125deg,#f6faff,#edf6ff); }
.guide { display:inline-flex; align-items:center; gap:.5rem; align-self:flex-start; margin-top:1.5rem; font-size:.875rem; font-weight:600; }
</style>
