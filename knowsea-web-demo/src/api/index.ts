/** 按业务模块分组的 API 调用，页面只依赖这里，不直接写 fetch。 */

import { del, get, patch, post, postForm, put } from './client'
import type {
  ChatResult, DocumentItem, DocumentUploadResponse, EvaluationSetItem, FeedbackItem,
  IngestJob, InstanceTestResult, KnowledgeBase, ModelChange, ModelInstance, ModelProvider, ModelRoute,
  Page, RecentUpload, SearchResult, UploadCapabilities,
} from './types'

export const knowledgeApi = {
  listKb: (params?: { keyword?: string; page?: number; size?: number }) =>
    get<Page<KnowledgeBase>>('/knowledge-bases', params),

  getKb: (id: string) => get<KnowledgeBase>(`/knowledge-bases/${id}`),

  listDocuments: (kbId: string) =>
    get<Page<DocumentItem>>(`/knowledge-bases/${kbId}/documents`, { size: 100 }),

  listChunks: (documentId: string) => get<any[]>(`/documents/${documentId}/chunks`),
}

export const documentApi = {
  capabilities: () => get<UploadCapabilities>('/knowledge-bases/upload-capabilities'),
  retryJob: (jobId: string) => post<IngestJob>(`/jobs/${jobId}/retry`, {}),
  upload: (kbId: string, formData: FormData) =>
    postForm<DocumentUploadResponse>(`/knowledge-bases/${kbId}/documents/upload`, formData),

  getLatestJob: (docId: string) => get<IngestJob | null>(`/documents/${docId}/jobs/latest`),
  getJob: (jobId: string) => get<IngestJob>(`/jobs/${jobId}`),
  recentUploads: (params?: { kb_id?: string; limit?: number }) =>
    get<RecentUpload[]>('/documents/recent', params),
}

export const modelsApi = {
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
}

export const chatApi = {
  completions: (body: {
    question: string
    knowledge_base_ids?: string[]
    session_id?: string
    top_k?: number
    mode?: 'vector' | 'bm25' | 'hybrid'
  }) => post<ChatResult>('/chat/completions', body),

  sessions: () => get<any[]>('/chat/sessions'),

  messages: (sessionId: string) => get<any[]>(`/chat/sessions/${sessionId}/messages`),

  feedback: (body: {
    question: string
    answer?: string
    feedback_type: 'like' | 'dislike' | 'correct' | 'miss'
    session_id?: string
    kb_id?: string
    issue_type?: string
  }) => post<{ id: string; status: string; priority: string }>('/chat/feedback', body),

  listFeedback: () => get<FeedbackItem[]>('/chat/feedback'),
}

export const evaluationApi = {
  listSets: () => get<EvaluationSetItem[]>('/evaluation-sets'),
}
