/** 按业务模块分组的 API 调用，页面只依赖这里，不直接写 fetch。 */

import { get, post, postForm } from './client'
import type {
  ChatResult, DocumentItem, DocumentUploadResponse, EvaluationSetItem, FeedbackItem,
  IngestJob, KnowledgeBase, Page, RecentUpload, SearchResult, UploadCapabilities,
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
