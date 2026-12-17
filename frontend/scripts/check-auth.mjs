import { createServer } from 'vite'
import { createPinia } from 'pinia'
import assert from 'node:assert/strict'

function storage() {
  const data = new Map()
  return {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key),
  }
}

globalThis.localStorage = storage()
globalThis.sessionStorage = storage()
const vite = await createServer({
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
try {
  const { useAuthStore } = await vite.ssrLoadModule('/src/stores/auth.js')
  for (const remember of [true, false]) {
    const auth = useAuthStore(createPinia())
    assert.equal(auth.isAuthenticated, false)
    auth.setSession({ token: 'test', username: 'sample', remember })
    assert.equal(auth.isAuthenticated, true)

    // 刷新后首次读取登录状态时，存储里已经有令牌。
    const reloaded = useAuthStore(createPinia())
    reloaded.syncFromStorage()
    reloaded.cookieSessionOk = true
    assert.equal(reloaded.isAuthenticated, true)
    reloaded.clearSession()
    assert.equal(reloaded.isAuthenticated, false, '退出后首页应立即显示登录入口')
  }
  const cookieOnly = useAuthStore(createPinia())
  cookieOnly.cookieSessionOk = true
  assert.equal(cookieOnly.isAuthenticated, true)
  cookieOnly.clearSession()
  assert.equal(cookieOnly.isAuthenticated, false)
  console.log('Homepage session checks passed')
} finally {
  await vite.close()
}
