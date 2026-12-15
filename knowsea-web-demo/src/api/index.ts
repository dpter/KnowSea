/** 按业务模块分组的 API 调用，页面只依赖这里，不直接写 fetch。 */

import { del, get, patch, post, postForm, put, request, requestResponse } from './client'
import type {
  BillingReport, Rate, VectorInventory, IndexRun, MonitoringSnapshot, RetrievalModelKind, RuntimeModel, InferenceResult,
  SessionSummary, FavoriteItem, ChatResult, ChunkItem, ChunkStats, DocumentItem, DocumentStats, FailureStats, JobItem, JobStats, EvalRunItem, EvalRunDetail, EvalCase, EvalSetDetail,
  DocumentUploadResponse, EvaluationSetItem, FeedbackDetail, FeedbackStats, FeedbackUpdate, ConnectorItem, SyncRunItem, SyncStats,
  IngestJob, InstanceTestResult, KnowledgeBase, KnowledgeBaseInput, KnowledgeBaseListItem, ModelChange, ModelInstance, ModelProvider, ModelRoute,
  Page, RecentUpload, RetrievalConfigItem, RetrievalDepth, SearchResult, UploadCapabilities,
} from './types'

export const knowledgeApi = {
  listKb: (params?: { keyword?: string; page?: number; size?: number; active_only?: 'true'; action?: string }, signal?: AbortSignal) =>
    request<Page<KnowledgeBase>>('/knowledge-bases', { query: params, signal }),

  listWithCounts: (params: { keyword?: string; page: number; size: number }, signal?: AbortSignal) =>
    request<Page<KnowledgeBaseListItem>>('/knowledge-bases', { query: { ...params, include_counts: 'true' }, signal }),

  getKb: (id: string) => get<KnowledgeBase>(`/knowledge-bases/${id}`),
  createKb: (body: KnowledgeBaseInput) => post<KnowledgeBase>('/knowledge-bases', body),
  updateKb: (id: string, body: KnowledgeBaseInput) =>
    patch<KnowledgeBase>(`/knowledge-bases/${encodeURIComponent(id)}`, body),

  listDocuments: (kbId: string) =>
    get<Page<DocumentItem>>(`/knowledge-bases/${kbId}/documents`, { size: 100 }),

  listChunks: (documentId: string) => get<any[]>(`/documents/${documentId}/chunks`),
}

export const documentApi = {
  source: async (id: string) => (await requestResponse(`/documents/${id}/source`)).blob(),
  preview: (id: string) => get<ChunkItem[]>(`/documents/${id}/chunks`),
  status: (id: string, status: string) => patch<DocumentItem>(`/documents/${id}`, { status }),
  versions: (id: string) => get<DocumentItem[]>(`/documents/${id}/versions`),
  uploadVersion: (id: string, form: FormData) => postForm<IngestJob>(`/documents/${id}/versions`, form),
  capabilities: () => get<UploadCapabilities>('/knowledge-bases/upload-capabilities'),
  retryJob: (jobId: string) => post<IngestJob>(`/jobs/${jobId}/retry`, {}),
  upload: (kbId: string, formData: FormData) =>
    postForm<DocumentUploadResponse>(`/knowledge-bases/${kbId}/documents/upload`, formData),

  getLatestJob: (docId: string) => get<IngestJob | null>(`/documents/${docId}/jobs/latest`),
  getJob: (jobId: string) => get<IngestJob>(`/jobs/${jobId}`),
  recentUploads: (params?: { kb_id?: string; limit?: number }) =>
    get<RecentUpload[]>('/documents/recent', params),
  chunks: (params?: { keyword?: string; kb_id?: string; document_id?: string; issue?: string; vector_status?: string; page?: number; size?: number }) =>
    get<Page<ChunkItem>>('/documents/chunks', params),
  chunkStats: (params?: { keyword?: string; kb_id?: string; document_id?: string; governance?: string }) =>
    get<ChunkStats>('/documents/chunks/stats', params),
  retryVector: (id: string) => post<ChunkItem>(`/documents/chunks/${id}/retry-vector`, {}),
  updateChunk: (id: string, data: { content: string }) =>
    patch<ChunkItem>(`/documents/chunks/${id}`, data),
  jobs: (params?: { status?: string; source_type?: string; kb_id?: string; keyword?: string; page?: number; size?: number }) =>
    get<Page<JobItem>>('/jobs/list', params),
  jobStats: () => get<JobStats>('/jobs/stats'),
  failureStats: () => get<FailureStats>('/jobs/failure-stats'),
  manage: (params?: { keyword?: string; kb_id?: string; status?: string; page?: number; size?: number }) =>
    get<Page<DocumentItem>>('/documents/manage', params),
  manageStats: () => get<DocumentStats>('/documents/manage/stats'),
}

export const modelsApi = {
  createProfile: (kind: RetrievalModelKind, body: {name: string; folder: string; dimension?: number}) =>
    post<{id: string}>(`/models/runtime/${kind}/profiles`, body),
  deleteProfile: (kind: RetrievalModelKind, id: string) => del(`/models/runtime/${kind}/profiles/${id}`),
  activateRank: (id: string) => post(`/models/runtime/rerank/profiles/${id}/activate`, {}),
  runtime: (kind: RetrievalModelKind) => get<RuntimeModel>(`/models/runtime/${kind}`),
  tune: (kind: RetrievalModelKind, body: { batch_size: number; enabled: boolean }) =>
    put<RuntimeModel>(`/models/runtime/${kind}`, body),
  infer: (kind: RetrievalModelKind, body: { profile?: string; query: string; passages: string[] }) =>
    post<InferenceResult>(`/models/runtime/${kind}/test`, body),
  providers: () => get<ModelProvider[]>('/models/providers'),
  createProvider: (body: Partial<ModelProvider> & { api_key?: string }) =>
    post<ModelProvider>('/models/providers', body),
  updateProvider: (id: string, body: Partial<ModelProvider> & { api_key?: string; clear_api_key?: boolean }) =>
    patch<ModelProvider>(`/models/providers/${id}`, body),
  deleteProvider: (id: string) => del<{ deleted: string }>(`/models/providers/${id}`),

  instances: (capability?: string) =>
    get<ModelInstance[]>('/models/instances', capability ? { capability } : undefined),
  createInstance: (body: Partial<ModelInstance>) => post<ModelInstance>('/models/instances', body),
  updateInstance: (id: string, body: Partial<ModelInstance>) => patch<ModelInstance>(`/models/instances/${id}`, body),
  deleteInstance: (id: string) => del<{ deleted: string }>(`/models/instances/${id}`),
  testInstance: (id: string) => post<InstanceTestResult>(`/models/instances/${id}/test`, {}),

  routes: () => get<ModelRoute[]>('/models/routes'),
  setRoute: (body: { scene: string; instance_id?: string | null; fallback_instance_id?: string | null }) =>
    put<ModelRoute>('/models/routes', body),
  changes: (limit = 20) => get<ModelChange[]>('/models/changes', { limit }),
}

export const retrievalApi = {
  search: (body: {
    query: string
    knowledge_base_ids?: string[]
    top_k?: number
    threshold?: number
    mode?: 'vector' | 'bm25' | 'hybrid'
  }) => post<SearchResult>('/retrieval/search', body),
  configs: () => get<RetrievalConfigItem[]>('/retrieval/config'),
  depthOptions: () => get<RetrievalDepth[]>('/retrieval/config/options'),
  saveConfig: (body: { kb_id: string; depth: string; top_k?: number; recall_depth?: number; rerank_enabled?: boolean; threshold?: number }) =>
    put<RetrievalConfigItem>('/retrieval/config', body),
  preview: (body: { kb_id: string; query: string; depth?: string }) =>
    post<SearchResult>('/retrieval/config/preview', body),
}

export async function readChatStream(response: Response, onDelta: (part: string) => void): Promise<ChatResult> {
  if (!response.body) throw new Error('当前浏览器不支持流式回答')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      const lines = (pending + (value ?? '')).split('\n')
      pending = done ? '' : lines.pop()!
      for (const line of lines) {
        if (!line.trim()) continue
        const event = JSON.parse(line)
        if (event.error) throw new Error(event.error)
        if (event.result) return event.result
        if (event.delta) onDelta(event.delta)
      }
      if (done) throw new Error('回答传输中断，请刷新会话确认后重试')
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}

export const chatApi = {
  completions: (body: {
    question: string
    knowledge_base_ids?: string[]
    session_id?: string
    top_k?: number
    mode?: 'vector' | 'bm25' | 'hybrid'
  }, onDelta?: (part: string) => void, signal?: AbortSignal) => onDelta
    ? requestResponse('/chat/completions/stream', { method: 'POST', body: JSON.stringify(body), signal })
      .then(response => readChatStream(response, onDelta))
    : post<ChatResult>('/chat/completions', body),

  rename: (id: string, title: string) => patch<{title: string}>(`/chat/sessions/${id}`, { title }),
  remove: (id: string) => del(`/chat/sessions/${id}`),
  favorite: (session: string, id: string, enabled: boolean) =>
    put(`/chat/sessions/${session}/favorites/${id}?enabled=${enabled}`, {}),
  favorites: (page: number) => get<Page<FavoriteItem>>('/chat/favorites', { page, size: 20 }),

  sessionPage: (page: number, size: number, summary = false, keyword?: string) =>
    get<Page<SessionSummary>>('/chat/sessions/page', { page, size, keyword, summary: summary ? 'true' : undefined }),

  messages: (sessionId: string) => get<any[]>(`/chat/sessions/${sessionId}/messages`),

  feedback: (body: {
    question: string
    answer?: string
    feedback_type: 'like' | 'dislike' | 'correct' | 'miss' | 'handoff'
    session_id?: string
    message_id?: string
    correction?: string
    kb_id?: string
    issue_type?: string
  }) => post<{ id: string; status: string; priority: string }>('/chat/feedback', body),

  listFeedback: (params?: { status?: string; issue_type?: string; priority?: string; kb_id?: string }) =>
    get<FeedbackDetail[]>('/chat/feedback', params),
  feedbackStats: () => get<FeedbackStats>('/chat/feedback/stats'),
  updateFeedback: (id: string, body: FeedbackUpdate) => patch<FeedbackDetail & { started_jobs: { job_id: string; document_id: string }[] }>(
    `/chat/feedback/${id}`, body),
}

export const evaluationApi = {
  listSets: () => get<EvalSetDetail[]>('/evaluation-sets'),
  listRuns: (setId?: string, signal?: AbortSignal) => request<EvalRunItem[]>('/evaluation-sets/runs', {
    query: setId ? { set_id: setId } : undefined, signal,
  }),
  getRun: (runId: string) => get<EvalRunDetail>(`/evaluation-sets/runs/${runId}`),
  listCases: (setId: string) => get<EvalCase[]>(`/evaluation-sets/${setId}/cases`),
  createSet: (body: { name: string; kb_ids: string[] }) => post<EvaluationSetItem>('/evaluation-sets', body),
  deleteSet: (setId: string) => del<{ deleted: string }>(`/evaluation-sets/${setId}`),
  addCase: (setId: string, body: {
    question: string; expected_answer?: string | null; expected_docs?: string[]; should_refuse?: boolean
  }) => post<EvalCase>(`/evaluation-sets/${setId}/cases`, body),
  deleteCase: (caseId: string) => del<{ deleted: string }>(`/evaluation-sets/cases/${caseId}`),
  run: (setId: string, config: Record<string, any>) =>
    post<EvalRunItem>('/evaluation-sets/runs', { set_id: setId, config_snapshot: config }),
}

export const connectorApi = {
  list: () => get<ConnectorItem[]>('/connectors'),
  create: (body: {
    name: string; kb_id: string; path: string; recursive?: boolean; interval_minutes?: number; cron?: string | null
    security_level?: string; department?: string; tags?: string[]
  }) => post<ConnectorItem>('/connectors', body),
  update: (id: string, body: { name?: string; status?: 'active' | 'paused'; recursive?: boolean; path?: string; interval_minutes?: number; cron?: string | null }) =>
    patch<ConnectorItem>(`/connectors/${id}`, body),
  remove: (id: string) => del<{ deleted: string }>(`/connectors/${id}`),
  sync: (id: string, retryOf?: string) => post<SyncRunItem>(`/connectors/${id}/sync${retryOf ? `?retry_of=${encodeURIComponent(retryOf)}` : ''}`, {}),
  syncRuns: (connectorId?: string) => get<SyncRunItem[]>('/connectors/sync-runs', connectorId ? { connector_id: connectorId } : undefined),
  syncStats: () => get<SyncStats>('/connectors/sync-stats'),
}

export const monitoringApi = {
  test: () => post<{ok: boolean}>('/monitoring/notify-test', {}),
  snapshot: (page: number, size: number) => get<MonitoringSnapshot>('/monitoring', { page, size }),
  sample: () => post('/monitoring/sample', {}),
  configure: (metric: string, body: { threshold: number; enabled: boolean }) => put(`/monitoring/rules/${metric}`, body),
  acknowledge: (id: string) => post(`/monitoring/alerts/${id}/ack`, {}),
}

export const billingApi = {
  report: (days: number) => get<BillingReport>('/billing', { days }),
  rate: (body: Rate) => put('/billing/rate', body),
}
export const vectorApi = {
  inventory: () => get<VectorInventory>('/vectors'),
  runs: () => get<IndexRun[]>('/vectors/runs'),
  rebuild: (body: { profile?: string; retry_of?: string }) => post<IndexRun>('/vectors/rebuild', body),
  manage: (name: string, action: 'load' | 'release') => post(`/vectors/collections/${encodeURIComponent(name)}/${action}`, {}),
}
