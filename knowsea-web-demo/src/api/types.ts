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
  kb_name?: string
}

export interface DocumentStats {
  total: number
  ready: number
  draft: number
  expiring: number
  expired: number
  total_chunks: number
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

export interface ModelProvider {
  id: string
  name: string
  kind: 'remote' | 'local'
  base_url: string
  api_key_env?: string | null
  has_key: boolean
  timeout: number
  status: 'active' | 'disabled'
  remark?: string | null
  created_at: string
  updated_at: string
}

export interface ModelInstance {
  id: string
  provider_id: string
  provider_name: string
  provider_kind?: 'remote' | 'local'
  name: string
  model_id: string
  capability: 'llm' | 'embedding' | 'rerank'
  max_tokens: number
  temperature: number
  status: 'active' | 'disabled'
  remark?: string | null
  created_at: string
  updated_at: string
}

export interface ModelRoute {
  scene: string
  scene_label: string
  instance_id?: string | null
  instance_name: string
  fallback_instance_id?: string | null
  fallback_name: string
  updated_by?: string | null
  updated_at?: string | null
  effective_model?: string
  effective_source?: string
}

export interface ModelChange {
  id: string
  scene?: string | null
  scene_label: string
  action: string
  target: string
  detail: Record<string, any>
  operator?: string | null
  created_at: string
}

export interface InstanceTestResult {
  ok: boolean
  latency_ms: number
  model?: string
  message: string
}

export interface ChunkItem {
  id: string
  document_id: string
  kb_id: string
  content: string
  block_order?: number | null
  block_type?: string | null
  page_no?: number | null
  section_path?: string | null
  tags: string[]
  quality_score: number
  hit_count: number
  vector_status: string
  embedding_model?: string | null
  retrieval_note?: string | null
  images: string[]
  document_title?: string
  kb_name?: string
  created_at: string
}

export interface ChunkStats {
  total: number
  ready: number
  failed: number
  pending: number
  low_quality: number
  never_hit: number
  avg_quality: number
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

export interface JobItem extends IngestJob {
  document_title?: string
  kb_id?: string
  kb_name?: string
}

export interface FailureStats {
  failed: number
  retryable: number
  manual: number
  retried_today: number
  by_code: Array<{ code: string; count: number; action: 'retry' | 'manual' }>
}

export interface JobStats {
  total: number
  running: number
  success: number
  failed: number
  upload: number
  connector: number
  avg_duration_ms: number
}

export interface IngestJob {
  id: string
  document_id?: string | null
  source_type?: string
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

export interface RouteStat {
  name: string
  hit_count: number
  weight: number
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
  routes?: string[]
  rrf_score?: number | null
  rerank_score?: number | null
  retrieval_note?: string | null
  images?: string[]
}

export interface SearchResult {
  query: string
  mode: string
  total: number
  chunks: SearchHit[]
  took_ms: number
  routes?: RouteStat[]
  rerank_applied?: boolean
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

export interface RetrievalDepth {
  depth: 'fast' | 'standard' | 'deep'
  label: string
  description: string
  top_k: number
  recall_depth: number
  rerank_enabled: boolean
  threshold: number
}

export interface RetrievalConfigItem extends RetrievalDepth {
  kb_id: string
  kb_name: string
  configured: boolean
}

export interface EvalRunItem {
  id: string
  set_id: string
  config_snapshot: Record<string, any>
  recall_at_5: number
  mrr: number
  hit_rate: number
  groundedness: number
  answer_relevancy: number
  context_precision: number
  context_recall: number
  refusal_accuracy: number
  case_count: number
  duration_ms: number
  status: string
  created_at: string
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
