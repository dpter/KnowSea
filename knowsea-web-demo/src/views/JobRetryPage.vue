<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { documentApi } from '@/api'
import IngestTaskDialog from '@/components/IngestTaskDialog.vue'
import type { FailureStats, JobItem, Page } from '@/api/types'

const loading = ref(false)
const rows = ref<JobItem[]>([])
const total = ref(0)
const stats = ref<FailureStats | null>(null)
const page = ref(1)
const size = ref(20)
const filters = reactive({ keyword: '', action: '' })
const retrying = ref<Record<string, boolean>>({})

const dialogVisible = ref(false)
const dialogJobId = ref('')
const dialogTitle = ref('')

const stageLabel = (s: string) => ({
  queued: '排队中', validating: '校验原件', parsing: '解析文档',
  image_enrichment: '图片增强', chunking: '切分文档', embedding: '生成向量',
  indexing: '写入索引', publishing: '发布文档', ready: '入库完成',
}[s] || s)

const manualCodes = new Set([
  'EMPTY_FILE', 'INVALID_FILENAME', 'INVALID_PDF', 'INVALID_TEXT_ENCODING',
  'INVALID_SOURCE', 'EMPTY_PARSE_RESULT', 'PARSER_SECTION_EMPTY',
  'UNSUPPORTED_CAPABILITY', 'INDEX_BACKEND_UNSUPPORTED',
])
const isManual = (code?: string) => !!code && manualCodes.has(code)

async function load() {
  loading.value = true
  try {
    const [result, s] = await Promise.all([
      documentApi.jobs({ status: 'failed', keyword: filters.keyword || undefined,
                         page: page.value, size: size.value }),
      documentApi.failureStats(),
    ])
    let items = (result as Page<JobItem>).items
    if (filters.action === 'retry') items = items.filter(j => !isManual(j.error_code || undefined))
    if (filters.action === 'manual') items = items.filter(j => isManual(j.error_code || undefined))
    rows.value = items
    total.value = filters.action ? items.length : (result as Page<JobItem>).total
    stats.value = s
  } catch (e: any) {
    ElMessage.error(`加载失败任务失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

function search() { page.value = 1; load() }

async function retry(row: JobItem) {
  await ElMessageBox.confirm(
    `重试任务「${row.document_title || row.id}」？会用同一幂等键处理，不产生重复版本。`,
    '确认重试', { type: 'warning', confirmButtonText: '开始重试' },
  )
  retrying.value[row.id] = true
  try {
    await documentApi.retryJob(row.id)
    ElMessage.success('已重新排队，可在管线监控中查看进度')
    await load()
  } catch (e: any) {
    ElMessage.error(e?.message || '重试失败')
  } finally {
    delete retrying.value[row.id]
  }
}

function openDetail(row: JobItem) {
  dialogJobId.value = row.id
  dialogTitle.value = row.document_title || row.id
  dialogVisible.value = true
}

function time(v: string) { return String(v).replace('T', ' ').slice(0, 19) }

onMounted(load)
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div>
        <h1>失败重试</h1>
        <p>按错误码定位失败原因，可安全重试的直接重排；源文档问题需要人工处理后重新上传。</p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="stats-grid" v-if="stats">
      <div class="stat-item"><span>失败任务</span><strong class="bad">{{ stats.failed }}</strong></div>
      <div class="stat-item"><span>可安全重试</span><strong class="ok">{{ stats.retryable }}</strong></div>
      <div class="stat-item"><span>需人工介入</span><strong class="warn">{{ stats.manual }}</strong></div>
      <div class="stat-item"><span>今日已重试</span><strong>{{ stats.retried_today }}</strong></div>
    </div>

    <el-card v-if="stats?.by_code?.length" class="section-card" shadow="never">
      <template #header><span class="section-title">按错误码归类</span></template>
      <div class="code-list">
        <el-tag v-for="c in stats.by_code" :key="c.code" size="small" effect="light"
          :type="c.action === 'manual' ? 'warning' : 'danger'" class="code-tag">
          {{ c.code }} · {{ c.count }} 次 · {{ c.action === 'manual' ? '人工' : '可重试' }}
        </el-tag>
      </div>
    </el-card>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">失败任务列表</span></template>
      <div class="filters">
        <el-input v-model="filters.keyword" placeholder="搜索任务 ID、错误码或文档" clearable style="width: 270px"
          @keyup.enter="search" />
        <el-select v-model="filters.action" clearable placeholder="全部处理方式" style="width: 170px" @change="search">
          <el-option label="可安全重试" value="retry" />
          <el-option label="需人工介入" value="manual" />
        </el-select>
        <el-button type="primary" @click="search">搜索</el-button>
      </div>

      <el-table :data="rows" size="small" border>
        <el-table-column label="任务 ID" width="150">
          <template #default="{ row }"><span class="mono">{{ row.id.slice(0, 14) }}</span></template>
        </el-table-column>
        <el-table-column label="文档" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">{{ row.document_title || '（无关联文档）' }}</template>
        </el-table-column>
        <el-table-column label="失败阶段" width="110">
          <template #default="{ row }">{{ stageLabel(row.stage) }}</template>
        </el-table-column>
        <el-table-column label="失败原因" min-width="240" show-overflow-tooltip>
          <template #default="{ row }">{{ row.error_message || '—' }}</template>
        </el-table-column>
        <el-table-column label="错误码" width="165">
          <template #default="{ row }"><span class="mono">{{ row.error_code || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="重试次数" width="85">
          <template #default="{ row }">{{ row.attempt || 0 }}</template>
        </el-table-column>
        <el-table-column label="建议" width="105">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="isManual(row.error_code || undefined) ? 'warning' : 'success'">
              {{ isManual(row.error_code || undefined) ? '人工介入' : '可重试' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="150">
          <template #default="{ row }">{{ time(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="140" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openDetail(row)">日志</el-button>
            <el-button v-if="row.document_id && !isManual(row.error_code || undefined)" link type="success" size="small"
              :loading="retrying[row.id]" @click="retry(row)">重试</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination background layout="total, prev, pager, next" :total="total"
          v-model:current-page="page" :page-size="size" @current-change="load" />
      </div>
      <div v-if="!rows.length && !loading" class="empty">没有符合条件的失败任务</div>
    </el-card>

    <el-alert type="info" :closable="false" show-icon title="幂等与隔离"
      description="重试使用同一任务 ID 与幂等键，不会产生重复版本或重复切片；失败任务不会污染已生效数据。" />

    <IngestTaskDialog v-model="dialogVisible" :job-id="dialogJobId" :title="dialogTitle" />
  </div>
</template>

<style scoped>
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin-bottom: 16px; }
.stat-item { border: 1px solid var(--el-border-color-light); border-radius: 8px; padding: 12px 14px; background: var(--el-bg-color); display: flex; flex-direction: column; gap: 6px; }
.stat-item span { font-size: 12px; color: var(--el-text-color-secondary); }
.stat-item strong { font-size: 20px; font-weight: 500; }
.filters { display: flex; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.code-list { display: flex; gap: 8px; flex-wrap: wrap; }
.code-tag { font-family: monospace; }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.empty { color: var(--el-text-color-placeholder); font-size: 13px; padding: 16px 0; text-align: center; }
.mono { font-family: monospace; font-size: 12px; }
.ok { color: var(--el-color-success); }
.warn { color: var(--el-color-warning); }
.bad { color: var(--el-color-danger); }
</style>
