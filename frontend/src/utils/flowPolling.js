const live = new Set(['queued', 'pending', 'running', 'building', 'deploying'])

export function isLiveFlow(info) {
  return !!info?.run && (live.has(info.run.status) ||
    info.hooks?.some(h => live.has(h.deployment_status)) === true)
}

// Serial polling. Switching tasks disposes the old reader, including any late response.
export function flowReader({ load, update, error, visible = document }) {
  let timer, request, last, active = false, disposed = false
  function schedule(delay) {
    clearTimeout(timer)
    if (active && !disposed && !visible.hidden) timer = setTimeout(refresh, delay)
  }
  async function refresh() {
    if (request || disposed) return
    clearTimeout(timer)
    request = new AbortController()
    try {
      const data = await load(request.signal)
      if (disposed) return
      active = isLiveFlow(data)
      const snapshot = JSON.stringify(data)
      if (last !== snapshot) {
        update(data)
        last = snapshot
      }
      error(null)
      schedule(4000)
    } catch (err) {
      if (disposed) return
      if ([401, 403, 404].includes(err.response?.status)) active = false
      error(err)
      schedule(10000)
    } finally {
      request = null
    }
  }
  function visibility() {
    if (visible.hidden) clearTimeout(timer)
    else if (active) refresh()
  }
  visible.addEventListener('visibilitychange', visibility)
  return {
    refresh,
    stop() {
      disposed = true
      clearTimeout(timer)
      request?.abort()
      visible.removeEventListener('visibilitychange', visibility)
    },
  }
}
