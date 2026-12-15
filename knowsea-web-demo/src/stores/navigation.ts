import { auth, can, hasResource } from './auth'
import { flatRoutes, homePath } from '@/data/menu'

export function allowed(path: string) {
  if (path === homePath) return can('overview')
  // 无业务视图且未绑定实时数据的配置页不作为可操作菜单开放。
  if (!flatRoutes.some(r => r.path === path && r.view)) return false
  if (path === '/scene/chat/library') return hasResource('read')
  if (path === '/scene/chat/history') return true
  if (path.startsWith('/scene/chat/')) return can('ask') || hasResource('ask')
  if (path.startsWith('/system/access/') || path.endsWith('/permissions/roles')) return can('directory')
  if (path.startsWith('/system/permissions/')) return auth.isAdmin.value || hasResource('manage')
  if (path.startsWith('/system/audit/')) return can('audit')
  if (path === '/system/settings/alerts') return can('monitor')
  if (path === '/model/models/billing') return can('billing')
  if (path === '/model/models/vectorstore') return can('vectors')
  if (path === '/data/jobs/scheduler') return hasResource('connectors') || hasResource('retry') || can('vectors')
  if (path.startsWith('/model/models/')) return can('models')
  if (path === '/data/sources/upload') return hasResource('edit')
  if (path.startsWith('/data/sources/')) return hasResource('connectors')
  if (path === '/data/jobs/quality') return hasResource('chunk')
  if (path.startsWith('/data/jobs/')) return hasResource('retry')
  if (path === '/data/knowledge/list') return can('create') || hasResource('manage') || hasResource('edit')
  if (path === '/data/knowledge/retrieval-config') return hasResource('manage')
  if (path.startsWith('/data/knowledge/'))
    return hasResource('edit') || hasResource('manage') || hasResource('chunk')
  if (path.startsWith('/evaluation/center/')) return hasResource('evaluate')
  if (path.startsWith('/evaluation/feedback/')) return hasResource('review')
  return auth.isAdmin.value
}
export function landing() {
  return (
    [
      homePath,
      '/system/access/users',
      '/model/models/llm',
      '/data/knowledge/list',
      '/evaluation/center/sets',
      '/system/audit/events',
      '/scene/chat/workbench',
      '/evaluation/feedback/queue',
      '/scene/chat/library',
      '/data/knowledge/retrieval-config',
    ].find(allowed) ||
    flatRoutes.find((r) => allowed(r.path))?.path ||
    '/scene/chat/history'
  )
}
