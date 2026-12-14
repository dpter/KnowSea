<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { documentApi, knowledgeApi } from '@/api'
import IngestTaskDialog from '@/components/IngestTaskDialog.vue'
import type { JobItem, JobStats, KnowledgeBase, Page } from '@/api/types'

const router = useRouter()
const loading = ref(false)
const rows = ref<JobItem[]>([])
const total = ref(0)
const stats = ref<JobStats | null>(null)
const kbs = ref<KnowledgeBase[]>([])
const page = ref(1)
const size = ref(20)

const filters = reactive({ keyword: '', kb_id: '', status: '', source_type: '' })
const dialogVisible = ref(false)
const dialogJobId = ref('')
const dialogTitle = ref('')

const statusType = (s: string) =>
  s === 'success' ? 'success' : s === 'failed' || s === 'cancelled' ? 'danger'
    : s === 'queued' || s === 'running' ? 'warning' : 'info'

const statusLabel: Record<string, string> = {
  queued: '排队中', running: '处理中', success: '成功', failed: '失败', cancelled: '已取消',
}
const stageLabel = (s: string) => ({
  queued: '排队中', validating: '校验原件', parsing: '解析文档',
  image_enrichment: '图片增强', chunking: '切分文档', embedding: '生成向量',
  indexing: '写入索引', publishing: '发布文档', ready: '入库完成',
}[s] || s)

async function load() {
  loading.value = true
  try {
    const [result, s, kbResult] = await Promise.all([
      documentApi.jobs({
        keyword: filters.keyword || undefined,
        kb_id: filters.kb_id || undefined,
        status: filters.status || undefined,
        source_type: filters.source_type || undefined,
        page: page.value, size: size.value,
      }),
      documentApi.jobStats(),
      knowledgeApi.listKb({ page: 1, size: 100 }),
    ])
    rows.value = (result as Page<JobItem>).items
    total.value = (result as Page<JobItem>).total
    stats.value = s
    kbs.value = kbResult.items
  } catch (e: any) {
    ElMessage.error(`加载任务失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

function search() { page.value = 1; load() }
function onPage(p: number) { page.value = p; load() }

function openDetail(row: JobItem) {
  dialogJobId.value = row.id
  dialogTitle.value = row.document_title || row.id
  dialogVisible.value = true
}

function sourceLabel(row: JobItem) {
  return row.source_type === 'connector' ? '业务系统' : '文件上传'
}
function duration(ms: number) { return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms` }
function viewChunks(docId: string) {
  router.push({ path: '/data/knowledge/chunks', query: { document_id: docId } })
}
function time(v: string) { return String(v).replace('T', ' ').slice(0, 19) }

onMounted(load)
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div>
        <h1>管线监控</h1>
        <p>全局入库任务中心：文件上传与业务系统接入的任务都在这里，可看执行日志、阶段时间线与失败原因。</p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="stats-grid" v-if="stats">
      <div class="stat-item"><span>任务总数</span><strong>{{ stats.total }}</strong></div>
      <div class="stat-item"><span>处理中</span><strong class="warn">{{ stats.running }}</strong></div>
      <div class="stat-item"><span>成功</span><strong class="ok">{{ stats.success }}</strong></div>
      <div class="stat-item"><span>失败</span><strong class="bad">{{ stats.failed }}</strong></div>
      <div class="stat-item"><span>文件上传</span><strong>{{ stats.upload }}</strong></div>
      <div class="stat-item"><span>业务系统</span><strong>{{ stats.connector }}</strong></div>
    </div>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">任务列表</span></template>
      <div class="filters">
        <el-input v-model="filters.keyword" placeholder="搜索文档名或任务 ID" clearable style="width: 240px"
          @keyup.enter="search" />
        <el-select v-model="filters.source_type" clearable placeholder="全部来源" style="width: 150px" @change="search">
          <el-option label="文件上传" value="upload" />
          <el-option label="业务系统接入" value="connector" />
        </el-select>
        <el-select v-model="filters.kb_id" clearable placeholder="全部知识库" style="width: 180px" @change="search">
          <el-option v-for="k in kbs" :key="k.id" :label="k.name" :value="k.id" />
        </el-select>
        <el-select v-model="filters.status" clearable placeholder="全部状态" style="width: 140px" @change="search">
          <el-option v-for="(label, key) in statusLabel" :key="key" :label="label" :value="key" />
        </el-select>
        <el-button type="primary" @click="search">搜索</el-button>
      </div>

      <el-table :data="rows" size="small" border>
        <el-table-column label="任务 ID" width="160">
          <template #default="{ row }"><span class="mono">{{ row.id.slice(0, 16) }}</span></template>
        </el-table-column>
        <el-table-column label="文档" min-width="230" show-overflow-tooltip>
          <template #default="{ row }">{{ row.document_title || '（无关联文档）' }}</template>
        </el-table-column>
        <el-table-column label="来源" width="120">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="row.source_type === 'connector' ? 'warning' : 'primary'">
              {{ sourceLabel(row) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="知识库" width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ row.kb_name || '—' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="statusType(row.status)">
              {{ statusLabel[row.status] || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="当前阶段" width="115">
          <template #default="{ row }">{{ stageLabel(row.stage) }}</template>
        </el-table-column>
        <el-table-column label="重试" width="70">
          <template #default="{ row }">{{ row.attempt || 0 }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="85">
          <template #default="{ row }">{{ duration(row.duration_ms || 0) }}</template>
        </el-table-column>
        <el-table-column label="触发时间" width="150">
          <template #default="{ row }">{{ time(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openDetail(row)">处理详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination background layout="total, prev, pager, next" :total="total"
          v-model:current-page="page" :page-size="size" @current-change="onPage" />
      </div>
      <div v-if="!rows.length && !loading" class="empty">没有符合条件的任务</div>
    </el-card>

    <IngestTaskDialog v-model="dialogVisible" :job-id="dialogJobId" :title="dialogTitle" @view-chunks="viewChunks" />
  </div>
</template>

<style scoped>
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin-bottom: 16px; }
.stat-item { border: 1px solid var(--el-border-color-light); border-radius: 8px; padding: 12px 14px; background: var(--el-bg-color); display: flex; flex-direction: column; gap: 6px; }
.stat-item span { font-size: 12px; color: var(--el-text-color-secondary); }
.stat-item strong { font-size: 20px; font-weight: 500; }
.filters { display: flex; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.empty { color: var(--el-text-color-placeholder); font-size: 13px; padding: 16px 0; text-align: center; }
.mono { font-family: monospace; font-size: 12px; }
.ok { color: var(--el-color-success); }
.warn { color: var(--el-color-warning); }
.bad { color: var(--el-color-danger); }
</style>
