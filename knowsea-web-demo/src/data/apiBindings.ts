/**
 * 页面配置 ↔ 后端接口 的绑定表。
 *
 * 这是「配置驱动页面」和「真实 API」之间的桥：
 * 页面配置保持原样（后端没启动时会继续用演示数据），
 * 命中绑定表的页面在加载后把表格 / 指标卡的数据替换成接口返回值。
 * 后续想接更多页面，只需要在这里加一条，不用改页面组件。
 */

import { chatApi, evaluationApi, knowledgeApi } from '@/api'
import { get } from '@/api/client'
import type { PageConfig, TableSection, StatsSection } from './pageTypes'

type Row = Record<string, any>

/** API 返回带 Z 的 UTC 时间；按浏览器本地时区显示，不再直接截字符串。 */
const fmtTime = (v?: string | null) => {
  if (!v) return '—'
  const date = new Date(v)
  if (Number.isNaN(date.getTime())) return v
  return date.toLocaleString('zh-CN', {
    hour12: false, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
  })
}

const kbNames: Record<string, string> = {
  'kb-customer-faq': '客服 FAQ 库',
  'kb-equipment': '工装设备库',
  'kb-policy': '制度规范库',
}

const docStatus: Record<string, string> = {
  uploaded: '草稿', queued: '排队中', parsing: '解析中', chunking: '切分中',
  embedding: '向量化中', indexing: '入库中', ready: '生效',
  reprocessing: '处理中', inactive: '停用', failed: '失败', deleted: '已删除',
}

const feedbackType: Record<string, string> = {
  like: '赞', dislike: '踩', correct: '纠错', miss: '未命中',
}

interface Binding {
  sectionTitle: string
  kind?: 'table' | 'stats'
  load: () => Promise<Row[] | Record<string, string | number>>
}

const bindings: Record<string, Binding[]> = {
  '/overview/workbench/overview': [
    {
      sectionTitle: '核心指标（近 24 小时）',
      kind: 'stats',
      load: async () => {
        const { data } = await get<{ data: Record<string, string | number> }>('/workbench/overview')
        return data
      },
    },
  ],

  '/data/knowledge/list': [
    {
      sectionTitle: '全部知识库',
      load: async () => {
        const { items } = await knowledgeApi.listKb({ size: 100 })
        const stats = await Promise.all(items.map(async kb => {
          const docs = await knowledgeApi.listDocuments(kb.id).catch(() => null)
          return {
            docs: docs?.total ?? 0,
            chunks: docs?.items.reduce((sum, d) => sum + d.chunk_count, 0) ?? 0,
          }
        }))
        return items.map((kb, i) => ({
          name: kb.name,
          domain: kb.domain || '—',
          docs: stats[i].docs,
          chunks: stats[i].chunks,
          models: [kb.llm_model, kb.embedding_model, kb.rerank_model].filter(Boolean).join(' / '),
          scope: kb.visibility,
          status: kb.status === 'active' ? '生效' : '停用',
          owner: kb.owner || '—',
        }))
      },
    },
  ],

  '/data/knowledge/documents': [
    {
      sectionTitle: '文档列表',
      load: async () => {
        const { items: kbs } = await knowledgeApi.listKb({ size: 100 })
        const lists = await Promise.all(kbs.map(kb => knowledgeApi.listDocuments(kb.id).catch(() => ({ items: [] }))))
        const names: Record<string, string> = Object.fromEntries(kbs.map(kb => [kb.id, kb.name]))
        return lists.flatMap(r => r.items).map(d => ({
          name: d.title,
          kb: names[d.kb_id] || d.kb_id,
          version: d.version,
          valid: d.valid_to || '长期',
          status: docStatus[d.status] || d.status,
          dept: d.department || '—',
          level: d.security_level,
          tags: (d.tags || []).join(', '),
          uploader: d.uploader || '—',
          time: fmtTime(d.updated_at),
        }))
      },
    },
  ],

  '/scene/chat/history': [
    {
      sectionTitle: '问答记录',
      load: async () => {
        const sessions = await chatApi.sessions()
        const rows = await Promise.all(sessions.map(async s => {
          const msgs = await chatApi.messages(s.id).catch(() => [])
          const user = msgs.find(m => m.role === 'user')
          const assistant = msgs.find(m => m.role === 'assistant')
          const kbName = s.kb_id ? (kbNames[s.kb_id] || s.kb_id) : '自动路由'
          const fb = assistant?.feedback
          return {
            id: s.id,
            question: user?.content || s.title,
            kb: kbName,
            hits: assistant?.citations?.length ?? 0,
            model: assistant?.model || '—',
            token: assistant?.token ?? 0,
            latency: `${assistant?.latency_ms ?? 0}ms`,
            feedback: fb === 'like' ? '赞' : fb === 'dislike' ? '踩' : '无',
            time: fmtTime(s.created_at),
          }
        }))
        return rows
      },
    },
  ],

  '/evaluation/center/sets': [
    {
      sectionTitle: '评测集列表',
      load: async () => {
        const sets = await evaluationApi.listSets()
        return sets.map(s => ({
          name: s.name,
          kb: s.kb_ids.map(k => kbNames[k] || k).join(', ') || '—',
          count: '—',
          version: s.version,
          negative: '—',
          owner: s.owner || '—',
          time: fmtTime(s.created_at),
          status: s.status === 'active' ? '生效' : '草稿',
        }))
      },
    },
  ],

  '/evaluation/feedback/queue': [
    {
      sectionTitle: '反馈队列',
      load: async () => {
        const items = await chatApi.listFeedback()
        return items.map(f => ({
          id: f.id,
          source: f.source === 'chat' ? '对话工作台' : f.source,
          question: f.question,
          type: feedbackType[f.feedback_type] || f.feedback_type,
          class: f.issue_type || '待分类',
          priority: f.priority,
          kb: f.kb_id ? (kbNames[f.kb_id] || f.kb_id) : '—',
          status: f.status === 'pending' ? '待复核' : f.status === 'processing' ? '处理中' : f.status,
        }))
      },
    },
  ],
}

export function hasBinding(path: string): boolean {
  return !!bindings[path]?.length
}

/** 拉取接口数据并覆盖配置中的对应区块；任一接口失败则整页回退演示数据。 */
export async function hydratePageConfig(path: string, base: PageConfig): Promise<PageConfig> {
  const list = bindings[path]
  if (!list?.length) return base

  const config: PageConfig = { ...base, sections: base.sections.map(s => ({ ...s })) }
  const results = await Promise.all(list.map(b => b.load()))

  list.forEach((binding, i) => {
    const data = results[i]
    const section = config.sections.find(s => s.title === binding.sectionTitle)
    if (!section) return
    if (binding.kind === 'stats') {
      (section as StatsSection).items = (section as StatsSection).items.map(item => ({
        ...item,
        value: (data as Row)[item.label] ?? item.value,
      }))
    } else {
      (section as TableSection).data = data as Row[]
    }
  })
  return config
}
