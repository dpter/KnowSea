/** 与后端 app/schemas 对齐的接口类型（练手版先手写，后续可用 openapi-typescript 生成）。 */

export interface Page<T> {
  items: T[]
  total: number
  page: number
  size: number
}

export interface KnowledgeBase {
  id: string
  name: string
  domain?: string | null
  description?: string | null
  status: string
  visibility: string
  embedding_model?: string | null
  rerank_model?: string | null
  llm_model?: string | null
  owner?: string | null
  created_at: string
  updated_at: string
}

export interface DocumentItem {
  id: string
  kb_id: string
  title: string
  version: string
  valid_to?: string | null
  status: string
  department?: string | null
  security_level: string
  tags: string[]
  uploader?: string | null
  content_hash?: string | null
  chunk_count: number
  created_at: string
  updated_at: string
}

export interface RecentUpload {
  id: string
  kb_id: string
  kb_name: string
  title: string
  file_size: number
  content_hash?: string | null
  status: string
  chunk_count: number
  uploader?: string | null
  created_at: string
  updated_at: string
  job_id?: string | null
  job_status?: string | null
  job_stage?: string | null
  job_error_code?: string | null
  job_error_message?: string | null
  job_attempt: number
}

export interface Chunk {
  id: string
  document_id: string
  kb_id: string
  content: string
  page_no?: number | null
  section_path?: string | null
  tags: string[]
  quality_score: number
  hit_count: number
  vector_status: string
}

export interface DocumentUploadResult {
  filename: string
  status: 'created' | 'duplicate' | 'rejected' | 'failed'
  error_code?: string | null
  document_id?: string | null
  job_id?: string | null
  content_hash?: string | null
  object_uri?: string | null
  message?: string | null
}

export interface DocumentUploadResponse {
  total: number
  created: number
  duplicated: number
  rejected: number
  failed: number
  items: DocumentUploadResult[]
}

export interface IngestStage {
  stage: string
  elapsed_ms: number
  detail?: string | null
}

export interface IngestRunLog {
  elapsed_ms: number
  stage: string
  level: 'INFO' | 'WARNING' | 'ERROR'
  message: string
}

export interface IngestJob {
  id: string
  document_id?: string | null
  stage: string
  status: string
  stage_history?: IngestStage[] | null
  run_logs?: IngestRunLog[] | null
  attempt: number
  error_code?: string | null
  error_message?: string | null
  duration_ms: number
  operator?: string | null
  created_at: string
}

export interface SearchHit {
  chunk_id: string
  document_id: string
  document_title: string
  kb_id: string
  content: string
  score: number
  page_no?: number | null
  section_path?: string | null
}

export interface SearchResult {
  query: string
  mode: string
  total: number
  chunks: SearchHit[]
  took_ms: number
}

export interface Citation {
  chunk_id: string
  document_title: string
  loc: string
  score: number
  content: string
  images?: string[]
}

export interface TraceStep {
  stage: string
  detail: string
  cost_ms: number
}

export interface ChatResult {
  session_id: string
  answer: string
  refused: boolean
  refuse_reason?: string | null
  citations: Citation[]
  retrieved: SearchHit[]
  trace: TraceStep[]
  model: string
  token: number
  latency_ms: number
}

export interface FeedbackItem {
  id: string
  source: string
  question: string
  feedback_type: string
  issue_type?: string | null
  priority: string
  status: string
  kb_id?: string | null
}

export interface EvaluationSetItem {
  id: string
  name: string
  version: string
  kb_ids: string[]
  owner?: string | null
  status: string
  created_at: string
}

export interface UploadCapabilities {
  extensions: string[]
  max_file_mb: number
  max_batch_mb: number
  max_files: number
}
