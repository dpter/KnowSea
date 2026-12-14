import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { flatRoutes, homePath } from '@/data/menu'
import { auth } from '@/stores/auth'
import AppLayout from '@/components/AppLayout.vue'
import DemoPage from '@/views/DemoPage.vue'
import ChatPage from '@/views/ChatPage.vue'
import UploadPage from '@/views/UploadPage.vue'
import RetrievalConfigPage from '@/views/RetrievalConfigPage.vue'
import ModelManagePage from '@/views/ModelManagePage.vue'
import ChunkManagePage from '@/views/ChunkManagePage.vue'
import DocumentManagePage from '@/views/DocumentManagePage.vue'
import PipelineMonitorPage from '@/views/PipelineMonitorPage.vue'
import JobRetryPage from '@/views/JobRetryPage.vue'
import Login from '@/views/Login.vue'

const viewComponents: Record<string, any> = {
  chat: ChatPage,
  upload: UploadPage,
  retrieval: RetrievalConfigPage,
  modelLlm: ModelManagePage,
  chunkManage: ChunkManagePage,
  documentManage: DocumentManagePage,
  pipelineMonitor: PipelineMonitorPage,
  jobRetry: JobRetryPage,
}

const children: RouteRecordRaw[] = flatRoutes.map(r => ({
  path: r.path,
  name: r.path,
  component: viewComponents[r.view || ''] || DemoPage,
  meta: { title: r.title, groupTitle: r.groupTitle, subTitle: r.subTitle, letter: r.letter, flat: r },
}))

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: homePath },
  { path: '/login', name: 'login', component: Login },
  {
    path: '/',
    component: AppLayout,
    children,
  },
  { path: '/:pathMatch(.*)*', redirect: homePath },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
})

router.beforeEach((to, _from, next) => {
  if (to.path !== '/login' && !auth.isLoggedIn.value) {
    next({ path: '/login', query: { redirect: to.fullPath } })
    return
  }
  if (to.path === '/login' && auth.isLoggedIn.value) {
    next(homePath)
    return
  }
  document.title = to.meta.title ? `${to.meta.title} - 知海 KnowSea` : '知海 KnowSea · 企业级 RAG 知识库平台'
  next()
})

export default router
