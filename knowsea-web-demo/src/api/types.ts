/** 与后端 app/schemas 对齐的接口类型（练手版先手写，后续可用 openapi-typescript 生成）。 */

export interface PlatformClient { code: string; name: string; quota: number; members: string[]; active: boolean }
export interface PlatformDomain {
  code: string; name: string; kb_id: string; active: boolean; answer_mode: 'rag' | 'clauses'
}
export interface PlatformStatus {
  database: string; vector_store: string; open: boolean; answers: boolean; quality_demo: boolean
  domains: number; applications: number; pending: number; calls: number
}
export interface PlatformCatalog {
  applications: PlatformClient[]; domains: PlatformDomain[]; users: { id: string; name: string }[]
  grants: { app: string; domain: string; operation: string; valid_to: string }[]
  open: boolean; answers: boolean
}

export interface Page<T> {
  items: T[]
  total: number
  page: number
  size: number
}

export interface SessionSummary {
  id: string
  title: string
  created_at: string
  kb_id?: string | null
  kb_name?: string | null
  question?: string
  hits?: number
  model?: string | null
  token?: number | null
  latency_ms?: number | null
  feedback?: string | null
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

export interface KnowledgeBaseListItem extends KnowledgeBase {
  document_count: number | null
  published_chunk_count: number | null
}

export interface KnowledgeBaseInput {
  name: string
  domain?: string | null
  description?: string | null
  visibility: string
}

export interface DocumentItem {
  requires_review?: boolean
  source_type: string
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
  pending_review?: boolean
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
  edited_by?: string | null
  edited_at?: string | null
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
  document_id: string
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

export interface FavoriteItem { id: string; session_id: string; title: string; excerpt: string }

export interface ChatResult {
  user_message_id: string
  assistant_message_id: string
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

export type EvaluationRunStatus = 'queued' | 'running' | 'completed' | 'failed'

export interface EvalRunItem {
  metric_stats?: Record<string, { count: number; coverage: number; eligible?: number; missing?: number }>
  id: string
  set_id: string
  config_snapshot: Record<string, any>
  recall_at_5: number | null
  mrr: number | null
  hit_rate: number | null
  groundedness: number | null
  answer_relevancy: number | null
  context_precision: number | null
  context_recall: number | null
  refusal_accuracy: number | null
  case_count: number | null
  duration_ms: number | null
  status: EvaluationRunStatus
  created_at: string
  completed_cases: number | null
  error_message: string | null
}

export interface EvalCase {
  id: string
  set_id?: string
  question: string
  expected_answer?: string | null
  expected_docs: string[]
  should_refuse: boolean
  tags?: string[]
}

export interface EvalSetDetail extends EvaluationSetItem {
  kb_names?: string[]
  case_count: number
  refuse_count: number
}

export interface EvalCaseDetail {
  missed_docs?: string[] | null
  actual_action?: 'answer' | 'refuse' | 'clarify' | 'excerpt' | null
  judge_status?: 'unavailable' | 'failed' | 'partial' | 'complete' | null
  case_id: string
  question: string
  expected_docs: string[]
  hits?: { chunk_id: string; document_title: string; score: number }[]
  rank?: number | null
  answer: string | null
  refused: boolean | null
  model?: string | null
  query?: string
  notes?: string[]
  should_refuse: boolean
  scores?: Record<string, number | string | null> | null
}

export interface EvalRunDetail extends EvalRunItem {
  metrics: Record<string, number | null>
  details: EvalCaseDetail[]
}

export interface FeedbackDetail {
  message_id?: string | null
  correction?: string | null
  id: string
  source: string
  question: string
  answer?: string | null
  citations: any[]
  feedback_type: string
  issue_type?: string | null
  priority: string
  status: string
  kb_id?: string | null
  handler?: string | null
  resolution?: string | null
  backflow_target?: string | null
  eval_case_id?: string | null
  handled_at?: string | null
  created_at: string
}

export interface FeedbackStats {
  total: number
  pending: number
  processing: number
  backflowed: number
  ignored: number
  backflowed_7d: number
  high_priority: number
  by_issue_type: Record<string, number>
  pending_by_type: Record<string, number>
  by_channel: { evalset: number; document: number; manual: number }
  kb_names: Record<string, string>
}

export interface FeedbackUpdate {
  status?: 'processing' | 'backflowed' | 'ignored'
  issue_type?: string
  priority?: '高' | '中' | '低'
  resolution?: string
  backflow?: 'evalset' | 'document'
  set_id?: string
  expected_answer?: string
  should_refuse?: boolean
}

export interface ConnectorItem {
  id: string
  name: string
  kind: string
  kb_id: string
  kb_name: string
  path: string
  recursive: boolean
  status: string
  security_level: string
  department?: string | null
  tags: string[]
  document_count: number
  cron: string | null
  interval_minutes: number
  next_sync_at: string | null
  last_sync_at: string | null
  last_sync_status: string | null
  created_by?: string | null
  created_at: string
}

export interface SyncRunItem {
  trigger_type: 'manual' | 'scheduled' | 'retry'
  id: string
  connector_id: string
  connector_name?: string
  status: string
  scanned: number
  created: number
  updated: number
  unchanged: number
  duplicates: number
  rejected: number
  message?: string | null
  duration_ms: number
  created_at: string
}

export interface SyncStats {
  runs_today: number
  created_today: number
  updated_today: number
  failed_today: number
  running: number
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

export type RetrievalModelKind = 'embedding' | 'rerank'
export interface RuntimeModel {
  profile: string
  profiles: { id: string; name: string; dimension: number | null }[]
  kind: RetrievalModelKind
  model: string
  device: string
  state: 'unloaded' | 'loaded' | 'unavailable' | 'disabled' | 'sidecar' | 'configured'
  enabled: boolean
  batch_size: number
  dimension: number | null
  vector_store: string
  hybrid: boolean
  updated_by: string | null
  updated_at: string | null
}
export interface InferenceResult {
  ok: boolean
  message: string
  latency_ms: number
  dimension?: number
  sparse_terms?: number
  scores?: number[]
}

export interface AlertMetric {
  metric: string
  label: string
  unit: string
  threshold: number
  enabled: boolean
  value: number | null
  checked_at: string | null
}
export interface Incident {
  id: string
  metric: string
  threshold: number
  peak: number
  opened_at: string
  acknowledged_by: string | null
  acknowledged_at: string | null
  closed_at: string | null
  close_reason: 'disabled' | 'no_data' | 'recovered' | null
}
export interface MonitoringSnapshot {
  webhook: boolean
  deliveries: Record<string, number>
  metrics: AlertMetric[]
  active: Incident[]
  history: Incident[]
  total: number
}

export interface Usage {
  calls: number
  tokens: number
  cost: number | null
  unpriced: number
}
export interface Rate { model: string; input_price: number; output_price: number }
export interface BillingReport {
  summary: Usage
  models: (Usage & { name: string })[]
  trend: (Usage & { name: string })[]
  users: (Usage & { name: string })[]
  departments: (Usage & { name: string })[]
  rates: Rate[]
  options: string[]
}
export interface IndexRun {
  id: string
  profile: string
  collection: string
  status: string
  total: number
  written: number
  message: string | null
  created_at: string
  updated_at: string
}
export interface VectorInventory {
  backend: string
  model: string
  profile: string
  dimension: number
  active: string
  connected: boolean | null
  hybrid: boolean
  collections: Array<{
    name: string; state: string; count: number | null; dimension: number | null; sparse?: boolean; building: boolean
    indexes: { name: string; field: string; type: string; metric: string; state: string; indexed: number; pending: number }[]
  }>
}
