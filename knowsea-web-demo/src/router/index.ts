import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { flatRoutes, homePath } from '@/data/menu'
import { auth } from '@/stores/auth'

// 路由级代码分割：视图按需加载，避免所有页面打进入口 chunk 拖慢首屏
const DemoPage = () => import('@/views/DemoPage.vue')

const viewComponents: Record<string, () => Promise<any>> = {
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
  component: viewComponents[r.view || ''] || DemoPage,
  props: viewProps[r.view || ''],
  meta: { title: r.title, groupTitle: r.groupTitle, subTitle: r.subTitle, letter: r.letter, flat: r },
}))

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: homePath },
  { path: '/login', name: 'login', component: () => import('@/views/Login.vue') },
  {
    path: '/',
    component: () => import('@/components/AppLayout.vue'),
    children,
  },
  { path: '/:pathMatch(.*)*', redirect: homePath },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
})

import { allowed, landing } from '@/stores/navigation'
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
  document.title = to.meta.title ? `${to.meta.title} - 知海 KnowSea` : '知海 KnowSea · 企业级 RAG 知识库平台'
  next()
})

export default router
