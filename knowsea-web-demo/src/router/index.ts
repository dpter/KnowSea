import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { flatRoutes, platformPath } from '@/data/menu'
import { allowed, landing } from '@/stores/navigation'
import { auth } from '@/stores/auth'

// 路由级代码分割：视图按需加载，避免所有页面打进入口 chunk 拖慢首屏
const viewComponents: Record<string, () => Promise<any>> = {
  dashboard: () => import('@/views/DemoPage.vue'),
  platformOverview: () => import('@/views/PlatformOverview.vue'),
  platformEnvironment: () => import('@/views/PlatformOverview.vue'),
  platformDomains: () => import('@/views/PlatformDomains.vue'),
  platformApps: () => import('@/views/PlatformApps.vue'),
  platformReview: () => import('@/views/PlatformReview.vue'),
  platformUsage: () => import('@/views/PlatformUsage.vue'),
  library: () => import('@/views/LibraryPage.vue'),
  directory: () => import('@/views/DirectoryPage.vue'),
  grants: () => import('@/views/GrantPage.vue'),
  events: () => import('@/views/AccessEventsPage.vue'),
  chatHistory: () => import('@/views/ChatHistoryPage.vue'),
  chat: () => import('@/views/ChatPage.vue'),
  upload: () => import('@/views/UploadPage.vue'),
  retrieval: () => import('@/views/RetrievalConfigPage.vue'),
  modelLlm: () => import('@/views/ModelManagePage.vue'),
  quality: () => import('@/views/ChunkManagePage.vue'),
  embedding: () => import('@/views/RetrievalModelPage.vue'),
  rerank: () => import('@/views/RetrievalModelPage.vue'),
  billing: () => import('@/views/BillingPage.vue'),
  vectors: () => import('@/views/VectorPage.vue'),
  scheduler: () => import('@/views/SchedulerPage.vue'),
  alerts: () => import('@/views/AlertsPage.vue'),
  chunkManage: () => import('@/views/ChunkManagePage.vue'),
  knowledgeBaseList: () => import('@/views/KnowledgeBaseListPage.vue'),
  documentManage: () => import('@/views/DocumentManagePage.vue'),
  pipelineMonitor: () => import('@/views/PipelineMonitorPage.vue'),
  jobRetry: () => import('@/views/JobRetryPage.vue'),
  evalSets: () => import('@/views/EvaluationCenterPage.vue'),
  evalRetrieval: () => import('@/views/EvaluationCenterPage.vue'),
  evalGeneration: () => import('@/views/EvaluationCenterPage.vue'),
  evalReports: () => import('@/views/EvaluationCenterPage.vue'),
  fbQueue: () => import('@/views/FeedbackFlowPage.vue'),
  fbCalibrate: () => import('@/views/FeedbackFlowPage.vue'),
  fbBackflow: () => import('@/views/FeedbackFlowPage.vue'),
  connectors: () => import('@/views/ConnectorPage.vue'),
  sync: () => import('@/views/ConnectorPage.vue'),
}

/** 同一个页面组件按菜单项传不同的模式参数 */
const viewProps: Record<string, Record<string, unknown>> = {
  platformEnvironment: { environment: true },
  quality: { governance: true },
  embedding: { kind: 'embedding' }, rerank: { kind: 'rerank' },
  evalSets: { mode: 'sets' }, evalRetrieval: { mode: 'retrieval' },
  evalGeneration: { mode: 'generation' }, evalReports: { mode: 'reports' },
  fbQueue: { mode: 'queue' }, fbCalibrate: { mode: 'calibrate' }, fbBackflow: { mode: 'backflow' },
  connectors: { mode: 'connectors' }, sync: { mode: 'sync' },
}

const children: RouteRecordRaw[] = flatRoutes.map(r => ({
  path: r.path,
  name: r.path,
  component: viewComponents[r.view],
  props: viewProps[r.view],
  meta: { title: r.title, groupTitle: r.groupTitle, letter: r.letter, flat: r },
}))

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: () => auth.isLoggedIn.value ? landing() : '/login' },
  // 保留旧书签，重定向后仍由目标页面统一校验权限。
  { path: '/overview/workbench/pilot', redirect: platformPath },
  { path: '/scene/integration/scenarios', redirect: '/overview/workbench/apps' },
  { path: '/scene/integration/routing', redirect: '/overview/workbench/review' },
  { path: '/scene/integration/api', redirect: '/overview/workbench/usage' },
  { path: '/login', name: 'login', component: () => import('@/views/Login.vue') },
  {
    path: '/',
    component: () => import('@/components/AppLayout.vue'),
    children,
  },
  { path: '/:pathMatch(.*)*', redirect: landing },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
})

router.beforeEach(async (to, _from, next) => {
  if (to.path !== '/login' && !auth.isLoggedIn.value) {
    next({ path: '/login', query: { redirect: to.fullPath } })
    return
  }
  if (to.path === '/login' && auth.isLoggedIn.value) {
    next(landing())
    return
  }
  if (to.path !== '/login') {
    try { await auth.refresh() } catch {
      auth.logout()
      next('/login')
      return
    }
    if (!allowed(to.path)) {
      next(landing())
      return
    }
  }
  document.title = to.meta.title ? `${to.meta.title} - 知海 KnowSea` : '知海 KnowSea · 企业级 AI 知识底座'
  next()
})

export default router
