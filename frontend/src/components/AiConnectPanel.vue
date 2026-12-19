<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import axios from 'axios'
import { Bot, Copy, Fingerprint, KeyRound } from 'lucide-vue-next'
import { useTeamStore } from '@/stores/team'
import { copyToClipboard } from '@/utils/clipboard'
import { connectPrompt } from '@/utils/aiConnect'
import AlertBanner from '@/components/ui/AlertBanner.vue'

const emit = defineEmits(['connected'])
const team = useTeamStore()
const secure = location.protocol === 'https:'
const mode = ref('certificate')
const target = ref('agents')
const days = ref(30)
const name = ref('AI Agent')
const busy = ref(false)
const ticket = ref(null)
const feedback = ref('')
const error = ref('')
const seconds = ref(0)
const disabled = computed(() => busy.value || !!ticket.value)
let timer, disposed = false

function clear(message = '') {
  clearInterval(timer)
  ticket.value = null
  feedback.value = message
  error.value = ''
}

function claimed() {
  clear('凭证已签发，可在下方管理。请在助手中查看连接和流水线查询结果。')
  emit('connected')
}

async function check(id) {
  try {
    const { data } = await axios.get('/api/ai-connect/tickets/' + id, {timeout: 4000})
    if (ticket.value?.id !== id) return
    if (data.state === 'claimed') claimed()
    else if (data.state === 'invalid') clear('指令已失效，可重新生成。')
  } catch { /* A temporary outage must not extend the local countdown. */ }
}

async function copy() {
  const current = ticket.value
  if (!current) return
  const ok = await copyToClipboard(current.prompt)
  if (ticket.value !== current) return
  feedback.value = ok ? '已复制，请立即粘贴给可信的 AI 助手。' : ''
  if (!ok) error.value = '复制失败，请允许浏览器访问剪贴板后重试。'
  else error.value = ''
}

async function generate() {
  if (disabled.value) return
  busy.value = true
  clear()
  const teamId = team.activeTeamIdForApi
  try {
    const {data} = await axios.post('/api/ai-connect/tickets', {
      name: name.value.trim(), team_id: teamId, days: days.value, mode: mode.value,
    })
    if (disposed || teamId !== team.activeTeamIdForApi) return
    ticket.value = { id: data.id, prompt: connectPrompt(location.origin, data, mode.value, target.value) }
    const deadline = Date.now() + data.ttl * 1000
    seconds.value = data.ttl
    timer = setInterval(() => {
      seconds.value = Math.ceil((deadline - Date.now()) / 1000)
      if (seconds.value <= 0) clear('接入指令已过期，请重新生成。')
      else if (seconds.value % 5 === 0 && !document.hidden) check(data.id)
    }, 1000)
    await copy()
  } catch (e) {
    error.value = e.response?.data?.detail || '生成失败，请检查登录状态和团队权限。'
  } finally {
    busy.value = false
  }
}

async function cancel() {
  const id = ticket.value?.id
  if (!id || busy.value) return
  busy.value = true
  try {
    const {data} = await axios.delete('/api/ai-connect/tickets/' + id)
    if (ticket.value?.id !== id) return
    if (data.cancelled) clear('已作废接入指令。')
    else await check(id)
  } catch { error.value = '作废失败，请重试。' }
  finally { busy.value = false }
}
watch(() => team.activeTeamIdForApi, () => clear())
onBeforeUnmount(() => { disposed = true; clear() })
</script>

<template>
  <section class="mb-6 space-y-4 rounded-xl border bg-muted/25 p-4 sm:p-5" aria-label="连接 AI Agent">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="flex items-center gap-2 font-semibold"><Bot class="size-5 text-primary"/>连接 AI Agent</h2>
      <RouterLink class="text-sm text-primary" to="/support/api-docs#step-4">接入指南</RouterLink>
    </div>
    <p class="text-sm leading-6 text-muted-foreground">Qwen Code、Kimi Code CLI、Qoder 和 Codex 选共享目录。使用 DeepSeek 或豆包时，按编程助手选择目录。请将指令交给可信的助手，在 macOS 或 Linux 上安装 CLI 和 Skill。需要 Python 3.9+。只验连并列出流水线，不触发构建或部署。</p>
    <div class="grid gap-3 sm:grid-cols-2" role="group" aria-label="认证方式">
      <UiButton v-for="option in [
        ['certificate', Fingerprint, '证书认证', '本机生成密钥，仅上传公钥。推荐使用。'],
        ['api-key', KeyRound, 'API Key', '签发 App2Docker 密钥，自动保存到目标机。'],
      ]" :key="option[0]" variant="outline" :disabled="disabled" :aria-pressed="mode===option[0]"
        class="h-auto min-w-0 justify-start gap-3 whitespace-normal p-3 text-left disabled:opacity-80 aria-pressed:border-primary aria-pressed:bg-primary/5"
        @click="mode=option[0]">
        <component :is="option[1]" class="size-5 shrink-0 text-primary"/>
        <span>{{ option[2] }}<span class="mt-1 block text-xs font-normal leading-5 text-muted-foreground">{{ option[3] }}</span></span>
      </UiButton>
    </div>
    <div class="grid gap-3 sm:grid-cols-3">
      <UiLabel class="grid min-w-0 gap-2 text-sm">助手目录
        <UiNativeSelect v-model="target" :disabled="disabled">
          <option value="agents">共享目录 · .agents</option>
          <option value="claude">Claude Code · .claude</option>
        </UiNativeSelect>
      </UiLabel>
      <UiLabel class="grid min-w-0 gap-2 text-sm">凭证名称
        <UiInput v-model="name" maxlength="100" :disabled="disabled"/>
      </UiLabel>
      <UiLabel class="grid min-w-0 gap-2 text-sm">凭证有效期
        <UiNativeSelect v-model="days" :disabled="disabled">
          <option v-for="n in [7,30,90]" :key="n" :value="n">{{ n }} 天</option>
        </UiNativeSelect>
      </UiLabel>
    </div>
    <p class="break-words text-xs leading-5 text-muted-foreground">默认团队为「{{ team.activeTeam?.name || '未选择' }}」。凭证继承当前账号权限，不限于该团队。指令含一次性接入码，5 分钟内有效。重新生成会作废账号下未使用的旧码。</p>
    <AlertBanner v-if="!secure" variant="warning" message="请使用 HTTPS 访问本站以接入 AI Agent。"/>
    <AlertBanner :message="error"/>
    <div class="flex flex-wrap items-center gap-2">
      <template v-if="ticket">
        <UiButton size="sm" :disabled="busy" @click="copy"><Copy/>重新复制</UiButton>
        <UiButton size="sm" variant="outline" :disabled="busy" @click="cancel">作废指令</UiButton>
        <span class="text-xs tabular-nums text-muted-foreground">{{ seconds }} 秒后失效</span>
      </template>
      <UiButton v-else :disabled="busy || !secure || !team.activeTeamIdForApi || !name.trim()" @click="generate">
        <Copy/>生成并复制接入指令
      </UiButton>
      <span role="status" class="text-sm text-emerald-700">{{ feedback }}</span>
    </div>
  </section>
</template>
