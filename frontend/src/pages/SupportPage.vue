<script setup>
import { computed, ref, watch, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { BookOpen, Package, ArrowUpRight, ArrowLeft, ArrowRight, ChevronRight, Search, Boxes, Rocket, Workflow, Server, ShieldCheck, Copy, Check, Link2, X } from 'lucide-vue-next'
import MarkdownIt from 'markdown-it'
import PublicHeader from '@/components/landing/PublicHeader.vue'
import { groups } from '@/help/catalog'
import { buildIndex, search } from '@/help/search'
import { copyToClipboard } from '@/utils/clipboard'

const files = import.meta.glob('../help/articles/*.md', { eager: true, query: '?raw', import: 'default' })
const index = buildIndex(id => files['../help/articles/' + id + '.md'])
const md = new MarkdownIt({ html: false, linkify: false })
const route = useRoute(), router = useRouter()
const input = ref(null), q = ref(''), copied = ref(''), feedback = ref('')
const doc = computed(() => index.find(d => d.id === route.params.article))
const results = computed(() => search(index, q.value))
const sections = computed(() => (doc.value?.sections || []).map(section => {
  // Only version-controlled Markdown is rendered. Keep code as text for exact copying.
  const parts = section.body.split(/^\x60{3}(\w*)\n([\s\S]*?)^\x60{3}\s*$/gm)
  const blocks = []
  for (let i = 0; i < parts.length; i += 3) {
    if (parts[i].trim()) blocks.push({ html: md.render(parts[i]) })
    if (parts[i+2]) blocks.push({ lang: parts[i+1], code: parts[i+2].trimEnd() })
  }
  return { ...section, blocks }
}))
const icons = [Rocket, Workflow, Package, Boxes, Server, ShieldCheck]
const next = computed(() => index[index.indexOf(doc.value) + 1])
const moduleIds = 'dashboard team step-build pipeline artifacts tasks export image-migration team-requests datasource registry template resource-package host deploy docker users teams roles logs api-docs'.split(' ')
const destination = computed(() => doc.value?.id === 'credentials' ? '/app/credentials'
  : doc.value?.id === 'team-requests' ? '/app/team?tab=requests'
  : moduleIds.includes(doc.value?.id) ? '/app/' + doc.value.id : null)
const previousTitle = document.title
let timer
watch(() => route.fullPath, () => {
  q.value = typeof route.query.q === 'string' ? route.query.q.slice(0,120) : ''
  document.title = (doc.value ? doc.value.title + ' · ' : '') + '技术支持 · App2Docker'
  copied.value = feedback.value = ''
}, { immediate: true })
onUnmounted(() => { document.title = previousTitle; clearTimeout(timer) })
function submit() {
  router.push({ path: '/support', query: q.value.trim() ? { q: q.value.trim() } : {} })
}
function reset() {
  q.value = ''
  if (route.query.q) router.replace({ path: route.path })
  nextTick(() => input.value?.focus())
}
async function copy(value, key) {
  const ok = await copyToClipboard(value)
  copied.value = ok ? key : ''
  feedback.value = ok ? '已复制' : '请手动复制'
  clearTimeout(timer)
  timer = setTimeout(() => { copied.value = feedback.value = '' }, 2200)
}
function copyLink(hash = '') {
  copy(location.origin + route.path + hash, 'link')
}
</script>

<template>
  <div class="min-h-dvh bg-canvas text-foreground">
    <PublicHeader/>
    <main>
      <div class="support-banner border-b" :class="doc ? 'py-5' : 'py-12 sm:py-14'">
        <div class="mx-auto max-w-[1240px] px-5 sm:px-8" :class="doc && 'flex flex-wrap items-center justify-between gap-4'">
          <div v-if="doc" class="flex items-center gap-2 text-sm text-slate-600">
            <RouterLink to="/support" class="inline-flex items-center gap-2 font-semibold"><BookOpen class="size-4"/>技术支持</RouterLink>
            <ChevronRight class="size-4"/>{{ doc.group }}
          </div>
          <div v-else class="mb-6 text-center">
            <h1 class="text-3xl font-bold tracking-tight sm:text-4xl">技术支持</h1>
            <p class="mt-3 text-slate-600">从首次安装到排查构建失败，按问题或模块查找操作步骤。</p>
          </div>
          <form role="search" class="flex w-full items-center gap-2 rounded-xl border border-slate-200 bg-white pl-4 pr-2 shadow-sm focus-within:border-blue-400 focus-within:ring-4 focus-within:ring-blue-100"
            :class="doc ? 'py-1.5 sm:max-w-md' : 'mx-auto max-w-2xl py-2'" @submit.prevent="submit">
            <Search class="size-5 shrink-0 text-slate-400"/>
            <UiInput ref="input" v-model="q" type="text" maxlength="120" class="border-0 px-1 shadow-none focus-visible:ring-0" placeholder="搜索部署、GitHub、固件打包…" aria-label="搜索技术支持" @keydown.esc="reset"/>
            <UiButton v-if="q" size="icon" variant="ghost" aria-label="清空搜索" @click="reset"><X/></UiButton>
            <UiButton type="submit" :size="doc ? 'sm' : 'lg'">搜索</UiButton>
          </form>
          <div v-if="!doc" class="mt-5 flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-sm text-slate-600">
            <RouterLink v-for="id in ['install','delivery','git-ci','packaging']" :key="id" :to="'/support/'+id" class="text-slate-600 hover:text-primary">{{ index.find(d => d.id === id).title }}</RouterLink>
          </div>
        </div>
      </div>

      <div v-if="q.trim()" class="mx-auto max-w-3xl px-5 py-9">
        <div class="mb-5 flex items-center justify-between">
          <h2 class="text-xl font-semibold" aria-live="polite">{{ results.length }} 篇相关文档</h2>
          <UiButton variant="ghost" @click="reset"><ArrowLeft/>返回{{ doc ? '正文' : '全部文档' }}</UiButton>
        </div>
        <div v-if="!results.length" class="rounded-xl border bg-slate-50 p-8 text-center">
          <p class="mb-3">未找到匹配内容，试试「镜像」「打包」或「权限」。</p>
          <RouterLink to="/support/troubleshooting">查看常见问题与排查</RouterLink>
        </div>
        <RouterLink v-for="r in results" :key="r.doc.id" :to="'/support/'+r.doc.id+(r.section ? '#'+r.section.anchor : '')" @click="q = ''"
          class="panel group mb-3 block p-5 hover:border-primary/40 hover:no-underline">
          <div class="mb-1 text-xs text-slate-500">{{ r.doc.group }}</div>
          <div class="font-semibold group-hover:underline">{{ r.doc.title }} <span v-if="r.section"> · {{ r.section.title }}</span></div>
          <p class="mt-2 line-clamp-2 break-words text-sm leading-6 text-slate-600">{{ r.section?.text || r.doc.summary }}</p>
        </RouterLink>
      </div>

      <div v-else-if="doc" class="mx-auto grid max-w-[1240px] items-start gap-8 px-5 py-8 sm:px-8 lg:grid-cols-[212px_minmax(0,1fr)] xl:grid-cols-[212px_minmax(0,1fr)_185px] xl:gap-10">
        <aside class="sticky top-24 hidden max-h-[calc(100vh-7rem)] overflow-y-auto pr-3 lg:block" aria-label="文档目录">
          <div v-for="[name,rows] in groups" :key="name" class="mb-5">
            <h2 class="mb-1.5 px-3 text-sm font-semibold">{{ name }}</h2>
            <RouterLink v-for="[id,title] in rows" :key="id" :to="'/support/'+id" class="block rounded-md px-3 py-2 text-sm hover:bg-slate-50 hover:no-underline"
              :class="id === doc.id ? 'bg-primary/10 font-semibold text-primary' : 'text-slate-600'">{{ title }}</RouterLink>
          </div>
        </aside>
        <article class="panel p-4 sm:p-7">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <h1 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ doc.title }}</h1>
            <UiButton size="sm" variant="outline" @click="copyLink(route.hash)"><Link2/>复制链接</UiButton>
          </div>
          <p class="my-5 leading-8 text-slate-600">{{ doc.summary }}</p>
          <RouterLink v-if="destination" :to="destination" class="mb-2 inline-flex items-center gap-1 text-sm font-medium">前往工作台操作 <ArrowUpRight class="size-4"/></RouterLink>
          <nav class="mt-4 flex flex-wrap gap-3 rounded-xl bg-slate-50 p-4 text-sm xl:hidden">
            <RouterLink v-for="s in sections" :key="s.anchor" :to="'#'+s.anchor">{{ s.title }}</RouterLink>
          </nav>
          <section v-for="s in sections" :id="s.anchor" :key="s.anchor" class="mt-9 scroll-mt-24">
            <h2 class="mb-4 text-xl font-semibold"><RouterLink :to="'#'+s.anchor" class="text-slate-900 hover:text-primary hover:no-underline">{{ s.title }}</RouterLink></h2>
            <template v-for="(b,i) in s.blocks" :key="i">
              <div v-if="b.html" class="prose-guide" v-html="b.html"/>
              <div v-else class="my-4 overflow-hidden rounded-xl bg-slate-950 text-slate-100">
                <div class="flex items-center justify-between border-b border-slate-700 px-4 py-1.5 text-xs text-slate-300">
                  {{ b.lang }}
                  <UiButton size="sm" variant="ghost" @click="copy(b.code,s.anchor+i)"><Check v-if="copied === s.anchor+i"/><Copy v-else/>复制代码</UiButton>
                </div>
                <pre class="overflow-x-auto p-4 text-sm leading-6"><code>{{ b.code }}</code></pre>
              </div>
            </template>
          </section>
          <div class="my-10 flex flex-wrap justify-between gap-4 border-t pt-6 text-sm">
            <RouterLink to="/support" class="inline-flex items-center gap-2"><ArrowLeft class="size-4"/>全部文档</RouterLink>
            <RouterLink v-if="next" :to="'/support/'+next.id" class="inline-flex items-center gap-2">下一篇 · {{ next.title }}<ArrowRight class="size-4"/></RouterLink>
          </div>
        </article>
        <aside class="sticky top-24 hidden border-l pl-5 text-sm xl:block">
          <h2 class="mb-3 font-semibold">本页内容</h2>
          <RouterLink v-for="s in sections" :key="s.anchor" :to="'#'+s.anchor" class="block py-2 leading-5 hover:text-primary" :class="route.hash === '#'+s.anchor ? 'text-primary' : 'text-slate-500'">{{ s.title }}</RouterLink>
        </aside>
        <div v-if="feedback" role="status" class="fixed bottom-6 left-1/2 -translate-x-1/2 rounded-md bg-slate-900 px-4 py-2 text-sm text-white">{{ feedback }}</div>
      </div>

      <div v-else class="mx-auto max-w-[1240px] px-5 py-10 sm:px-8">
        <p v-if="route.params.article" class="mb-5 text-sm text-slate-600">这个文档地址已失效，请从下方目录重新选择。</p>
        <h2 class="mb-6 flex items-center gap-3 text-2xl font-semibold">全部文档<span class="text-sm font-normal text-slate-500">{{ index.length }} 篇指南</span></h2>
        <div class="grid gap-5 md:grid-cols-2 lg:grid-cols-3">
          <section v-for="([name,rows],i) in groups" :key="name" class="panel p-5">
            <h3 class="mb-3 flex items-center gap-3 text-lg font-semibold"><span class="toolbar-icon"><component :is="icons[i]" class="size-5"/></span>{{ name }}</h3>
            <RouterLink v-for="[id,title] in rows" :key="id" :to="'/support/'+id" class="flex items-center justify-between gap-2 rounded-md px-2 py-2.5 text-sm text-slate-600 hover:bg-blue-50 hover:text-primary hover:no-underline">{{ title }}<ChevronRight class="size-4 text-slate-400"/></RouterLink>
          </section>
        </div>
      </div>
    </main>
  </div>
</template>

<style scoped>
.support-banner { background: radial-gradient(ellipse at 50% 0%,#deedff,transparent 80%),#f6faff; }
.prose-guide { color:#334155; line-height:1.95; overflow-wrap:anywhere; }
.prose-guide :deep(p), .prose-guide :deep(ul), .prose-guide :deep(ol) { margin: .75rem 0; }
.prose-guide :deep(ul), .prose-guide :deep(ol) { padding-left:1.55em; list-style:disc; }
.prose-guide :deep(ol) { list-style:decimal; }
.prose-guide :deep(li) { margin:.45rem 0; padding-left:.2rem; }
.prose-guide :deep(li::marker) { color:#2563eb; font-weight:600; }
.prose-guide :deep(code) { border-radius:5px; background:#eef3fa; color:#1e4a91; font-size:.88em; padding:.12em .32em; }
.prose-guide :deep(blockquote) { background:#f1f7ff; padding:.2rem 1rem; border-left:3px solid #60a5fa; font-size:.92rem; }
</style>
