import { createRouter, createWebHistory } from 'vue-router'
import { getToken } from '@/utils/auth'
import { useAuthStore } from '@/stores/auth'
import { useTeamStore } from '@/stores/team'
import LoginPage from '@/components/LoginPage.vue'

const LandingPage = () => import('@/components/LandingPage.vue')
const RegisterPage = () => import('@/components/RegisterPage.vue')
const CreateTeamOnboarding = () => import('@/components/CreateTeamOnboarding.vue')
const WorkspaceLayout = () => import('@/layouts/WorkspaceLayout.vue')

function isTeamAdmin(teamStore, teamId) {
  const m = teamStore.memberships.find((x) => x.team?.team_id === teamId)
  if (!m) return false
  const r = m.role
  return r === 'owner' || r === 'admin'
}

const resourceRoutes = [
  ['host-info', '/app/host/:resourceId', 'host', '主机详情'],
  ['role-permissions', '/app/roles/:resourceId', 'roles', '角色权限'],
  ['request-info', '/app/team-requests/:resourceId', 'team-requests', '申请详情'],
  ['template-info', '/app/template/:resourceId', 'template', '模板详情'],
  ['source-files', '/app/datasource/:resourceId/dockerfiles', 'datasource', 'Dockerfile 管理'],
  ['credential-history', '/app/pipeline/credentials/:resourceId/history', 'pipeline', '凭证使用记录'],
  ['run-evidence', '/app/pipeline/:pipelineId/history/:resourceId', 'pipeline', '运行追踪'],
].map(([name, path, section, title]) => ({
  name, path, component: WorkspaceLayout,
  meta: { requiresAuth: true, resource: { section, title, permission: 'menu.' + (section === 'roles' ? 'users' : section) } },
}))

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  scrollBehavior(to, from, saved) {
    if (saved) return saved
    if (to.meta.resource || ['build-task', 'deploy-task', 'deploy-config'].includes(to.name)) return { top: 0 }
    if (to.name === 'support' && /^#step-\d+$/.test(to.hash)) return { el: to.hash, top: 98 }
    if (to.name === 'landing') {
      const behavior = from.name === 'landing' && !window.matchMedia('(prefers-reduced-motion: reduce)').matches
        ? 'smooth' : 'auto'
      if (['#delivery', '#targets', '#automation'].includes(to.hash)) {
        return { el: to.hash, top: document.querySelector('header')?.offsetHeight || 73, behavior }
      }
      return { top: 0, behavior }
    }
    if (to.path !== from.path && (to.name === 'support' || from.name === 'support' || !to.meta.requiresAuth)) return { top: 0 }
  },
  routes: [
    ...resourceRoutes,
    {
      path: '/',
      name: 'landing',
      component: LandingPage,
    },
    {
      path: '/support/:article?',
      name: 'support',
      component: () => import('@/pages/SupportPage.vue'),
    },
    {
      path: '/login',
      name: 'login',
      component: LoginPage,
    },
    {
      path: '/register',
      name: 'register',
      component: RegisterPage,
    },
    {
      path: '/onboarding',
      name: 'onboarding',
      component: CreateTeamOnboarding,
      meta: { requiresAuth: true },
    },
    {
      path: '/app',
      redirect: (to) => ({
        path: '/app/dashboard',
        query: { ...to.query },
      }),
    },
    {
      path: '/app/pipeline/new',
      name: 'pipeline-create',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/app/pipeline/:pipelineId/edit',
      redirect: (to) => ({
        path: `/app/pipeline/${to.params.pipelineId}`,
        query: { tab: 'basic' },
      }),
    },
    {
      path: '/app/pipeline/:pipelineId/history',
      name: 'pipeline-history',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/app/pipeline/:pipelineId',
      name: 'pipeline-detail',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/app/build-config-editor',
      redirect: '/app/pipeline',
    },
    {
      path: '/app/tasks/:taskId',
      name: 'build-task',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/app/tasks/deploy/:taskId',
      name: 'deploy-task',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/app/deploy/:configId',
      name: 'deploy-config',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/app/user-center',
      name: 'user-center',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/app/:tab',
      name: 'admin',
      component: WorkspaceLayout,
      meta: { requiresAuth: true },
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

async function resolveAuthed() {
  const authStore = useAuthStore()
  if (getToken()) {
    authStore.syncFromStorage()
  }
  try {
    await authStore.fetchMe()
    return authStore.isAuthenticated
  } catch {
    authStore.clearSession()
    return false
  }
}

async function ensureAuthContext(authStore, teamStore) {
  try {
    await authStore.fetchMe()
  } catch {
    authStore.clearSession()
    return false
  }
  await teamStore.fetchTeams()
  teamStore.ensureActiveTeam()
  return true
}

async function defaultAuthedPath(authStore, teamStore) {
  await ensureAuthContext(authStore, teamStore)
  const firstId = teamStore.memberships[0]?.team?.team_id
  if (firstId && !teamStore.activeTeamId) {
    await teamStore.setCurrentTeam(firstId)
  }
  if (teamStore.hasTeams || authStore.isGlobalAdmin) {
    return '/app/dashboard'
  }
  return '/onboarding'
}

function needsTeamMembership(authStore, teamStore) {
  return !teamStore.hasTeams && !authStore.isGlobalAdmin
}

router.beforeEach(async (to, from, next) => {
  if (to.path === '/app/team-requests') return next({ path: '/app/team', query: { ...to.query, tab: 'requests' }, replace: true })
  if (to.path === '/app/pipeline' && to.query.tab === 'credentials') {
    const { tab, ...query } = to.query
    return next({ path: '/app/credentials', query, replace: true })
  }
  if (to.name === 'support' || to.name === 'landing') {
    if (!from.matched.length) await resolveAuthed()
    return next()
  }
  const authStore = useAuthStore()
  const teamStore = useTeamStore()
  const needsAuthCheck =
    to.meta.requiresAuth ||
    to.path === '/login' ||
    to.path === '/register' ||
    to.path === '/onboarding'
  const authed = needsAuthCheck ? await resolveAuthed() : authStore.isAuthenticated

  if (to.meta.requiresAuth && !authed) {
    next(`/login?redirect=${encodeURIComponent(to.fullPath)}`)
    return
  }

  if (authed) {
    const ctxOk = await ensureAuthContext(authStore, teamStore)
    if (!ctxOk) {
      next(`/login?redirect=${encodeURIComponent(to.fullPath)}`)
      return
    }
  }

  const legacyTeamMatch = to.path.match(/^\/teams\/([^/]+)/)
  if (authed && legacyTeamMatch) {
    const tid = legacyTeamMatch[1]
    const allowed = teamStore.memberships.some((m) => m.team?.team_id === tid)
    if (!allowed) {
      if (needsTeamMembership(authStore, teamStore)) {
        next('/onboarding')
        return
      }
      next('/app/dashboard')
      return
    }
    await teamStore.setCurrentTeam(tid)
    next({ path: '/app/team', replace: true })
    return
  }

  if (to.meta.requiresAdmin && authed) {
    const tid = String(to.params.teamId || teamStore.activeTeamId || '')
    if (!tid || !isTeamAdmin(teamStore, tid)) {
      next(tid ? '/app/team' : await defaultAuthedPath(authStore, teamStore))
      return
    }
  }

  const hasInviteQuery =
    typeof to.query.invite === 'string' && to.query.invite.trim().length > 0
  if (authed && to.path === '/onboarding' && teamStore.hasTeams && !hasInviteQuery) {
    next(await defaultAuthedPath(authStore, teamStore))
    return
  }

  if (
    authed &&
    to.meta.requiresAuth &&
    to.path !== '/onboarding' &&
    !to.params.teamId &&
    to.path.startsWith('/app') &&
    needsTeamMembership(authStore, teamStore)
  ) {
    next('/onboarding')
    return
  }

  if (authed && (to.path === '/login' || to.path === '/register')) {
    next(await defaultAuthedPath(authStore, teamStore))
    return
  }

  next()
})

export default router
