<script setup lang="ts">
import { auth } from '@/stores/auth'
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { documentApi } from '@/api'
import type { ChunkItem, ChunkStats } from '@/api/types'

const props = defineProps<{ governance?: boolean }>()
const route = useRoute()
const issue = ref('low_quality')
const retrying = ref('')
let requestId = 0
const loading = ref(false)
const rows = ref<ChunkItem[]>([])
const total = ref(0)
const stats = ref<ChunkStats | null>(null)
const page = ref(1)
const size = ref(20)

const filters = reactive({ keyword: '', kb_id: '', vector_status: '', document_id: '' })

const statusType = (s: string) => s === 'ready' ? 'success' : s === 'failed' ? 'danger' : 'warning'

async function load(): Promise<void> {
  const request = ++requestId
  loading.value = true
  const scope = {
    keyword: filters.keyword.trim() || undefined, kb_id: filters.kb_id || undefined,
    document_id: filters.document_id || undefined,
  }
  try {
    const [result, s] = await Promise.all([
      documentApi.chunks({ ...scope, issue: props.governance ? issue.value : undefined,
        vector_status: filters.vector_status || undefined, page: page.value, size: size.value }),
      documentApi.chunkStats({ ...scope, governance: props.governance ? 'true' : undefined }),
    ])
    if (request !== requestId) return
    if (page.value > 1 && !result.items.length) {
      page.value = Math.max(1, Math.ceil(result.total / size.value))
      return load()
    }
    rows.value = result.items
    total.value = result.total
    stats.value = s
  } catch (e: any) {
    if (request !== requestId) return
    rows.value = []
    total.value = 0
    stats.value = null
    ElMessage.error(`加载切片失败：${e?.message || '未知错误'}`)
  } finally {
    if (request === requestId) loading.value = false
  }
}

async function retry(row: ChunkItem) {
  if (retrying.value) return
  retrying.value = row.id
  try {
    const result = await documentApi.retryVector(row.id)
    if (result.vector_status === 'ready') ElMessage.success('切片已恢复检索')
    else ElMessage.warning('重试未成功，请检查向量模型与索引服务')
    await load()
  } catch (e: any) {
    ElMessage.error(e.message)
  } finally {
    retrying.value = ''
  }
}

function search() {
  page.value = 1
  load()
}

function onPage(p: number) {
  page.value = p
  load()
}


function summary(v: string | number) {
  return String(v ?? 0)
}

const quality = (v: number | null | undefined) =>
  v === null || v === undefined || Number(v) === 0 ? '—' : Number(v).toFixed(2)

const editor = reactive({ visible: false, saving: false, row: null as ChunkItem | null, content: '' })

function openEditor(row: ChunkItem) {
  editor.row = row
  editor.content = row.content
  editor.visible = true
}

async function saveEditor() {
  if (!editor.row) return
  editor.saving = true
  try {
    const saved = await documentApi.updateChunk(editor.row.id, { content: editor.content })
    editor.visible = false
    if (saved.pending_review) {
      ElMessage.success('已提交修订，审核通过前继续使用原文')
    } else if (saved.vector_status === 'ready') {
      ElMessage.success('切片已保存，并已重新向量化')
    } else {
      ElMessage.warning('正文已保存，但向量更新失败：请到质量校验重试，恢复前不参与检索')
    }
    await load()
  } catch (e: any) {
    ElMessage.error(`保存失败：${e?.message || '未知错误'}`)
  } finally {
    editor.saving = false
  }
}

onMounted(() => {
  const docId = String(route.query.document_id || '')
  if (docId) filters.document_id = docId
  load()
})
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div>
        <h1>{{ props.governance ? '质量校验' : '切片管理' }}</h1>
        <p v-if="props.governance">仅统计可编辑知识库中有效文档的当前版本。低质量指就绪切片中评分大于 0 且低于 0.5；未命中表示尚无检索命中记录，两项可重叠。</p>
        <p v-else>查看已发布切片的内容、定位、质量分与命中情况，可直接修改错字和不通顺的切片；数据来自业务库，越权知识库的切片不会出现在列表里。</p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="stats-grid" v-if="stats">
      <div class="stat-item"><span>切片总量</span><strong>{{ summary(stats.total) }}</strong></div>
      <div class="stat-item"><span>向量就绪</span><strong class="ok">{{ summary(stats.ready) }}</strong></div>
      <div class="stat-item"><span>低质量</span><strong class="warn">{{ summary(stats.low_quality) }}</strong></div>
      <div class="stat-item"><span>未命中</span><strong class="info">{{ summary(stats.never_hit) }}</strong></div>
      <div class="stat-item"><span>向量失败</span><strong class="bad">{{ summary(stats.failed) }}</strong></div>
      <div class="stat-item"><span>平均质量分</span><strong>{{ summary(stats.avg_quality) }}</strong></div>
    </div>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">{{ props.governance ? '待检查切片' : '切片列表' }}</span></template>
      <div class="filters">
        <el-input v-model="filters.keyword" placeholder="搜索切片内容" clearable style="width: 280px"
          @keyup.enter="search" />
        <KnowledgeSelect :action="props.governance ? 'chunk' : 'read'" v-model="filters.kb_id" clearable placeholder="全部知识库" style="width: 200px"
          @change="search" />
        <el-select v-if="props.governance" v-model="issue" style="width: 160px" @change="search">
          <el-option label="低质量" value="low_quality" />
          <el-option label="未命中" value="never_hit" />
          <el-option label="向量失败" value="failed" />
          <el-option label="等待向量化" value="pending" />
          <el-option label="全部切片" value="all" />
        </el-select>
        <el-select v-else v-model="filters.vector_status" clearable placeholder="全部向量状态" style="width: 160px"
          @change="search">
          <el-option label="就绪" value="ready" />
          <el-option label="等待" value="pending" />
          <el-option label="失败" value="failed" />
        </el-select>
        <el-button type="primary" @click="search">搜索</el-button>
      </div>

      <el-table :data="rows" size="small" border>
        <el-table-column label="切片 ID" width="140">
          <template #default="{ row }"><span class="mono">{{ row.id }}</span></template>
        </el-table-column>
        <el-table-column label="内容摘要" min-width="280" show-overflow-tooltip>
          <template #default="{ row }">{{ row.content }}</template>
        </el-table-column>
        <el-table-column label="所属文档" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.document_title || row.document_id }}</template>
        </el-table-column>
        <el-table-column label="知识库" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.kb_name || row.kb_id }}</template>
        </el-table-column>
        <el-table-column label="页码 / 章节" width="140" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.page_no ? `P${row.page_no}` : '—' }}{{ row.section_path ? ` / ${row.section_path}` : '' }}
          </template>
        </el-table-column>
        <el-table-column label="标签" width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ (row.tags || []).join(', ') || '—' }}</template>
        </el-table-column>
        <el-table-column label="质量分" width="130">
          <template #default="{ row }">
            {{ quality(row.quality_score) }}
            <el-tag v-if="row.edited_by" size="small" effect="plain" type="info">已编辑</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="命中" width="80">
          <template #default="{ row }">{{ row.hit_count }}</template>
        </el-table-column>
        <el-table-column label="向量状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="statusType(row.vector_status)">
              {{ row.vector_status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="98" fixed="right">
          <template #default="{ row }">
            <el-button v-if="props.governance && row.vector_status === 'failed' && auth.can('chunk',row.kb_id)"
              link type="primary" size="small" :loading="retrying === row.id" :disabled="!!retrying" @click="retry(row)">重试向量</el-button>
            <el-button v-else-if="auth.can('chunk',row.kb_id)" link type="primary" size="small" :disabled="row.vector_status !== 'ready'"
              @click="openEditor(row)">编辑</el-button>
          </template>
        </el-table-column>
        <el-table-column v-if="false" label="图片" width="60">
          <template #default="{ row }">{{ (row.images || []).length }}</template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination background layout="total, prev, pager, next" :total="total"
          v-model:current-page="page" :page-size="size" @current-change="onPage" />
      </div>
      <div v-if="!rows.length && !loading" class="empty">没有符合条件的切片</div>
    </el-card>

    <el-dialog v-model="editor.visible" title="编辑切片正文" width="640px" :close-on-click-modal="false">
      <div v-if="editor.row" class="edit-meta">
        <span>{{ editor.row.document_title || editor.row.document_id }}</span>
        <span>{{ editor.row.page_no ? `P${editor.row.page_no}` : '' }}{{ editor.row.section_path ? ` / ${editor.row.section_path}` : '' }}</span>
      </div>
      <el-input v-model="editor.content" type="textarea" :rows="10" maxlength="8000" show-word-limit />
      <p class="edit-hint">
        受控知识域内的切片编辑后需审核发布，普通库按原流程更新索引。重新入库会按原件重新解析正文。
      </p>
      <template #footer>
        <el-button @click="editor.visible = false">取消</el-button>
        <el-button type="primary" :loading="editor.saving" :disabled="!editor.content.trim()" @click="saveEditor">保存</el-button>
      </template>
    </el-dialog>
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
.edit-meta { display: flex; gap: 12px; font-size: 12px; color: var(--el-text-color-secondary); margin-bottom: 10px; }
.edit-hint { margin: 10px 0 0; font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.6; }
.ok { color: var(--el-color-success); }
.warn { color: var(--el-color-warning); }
.info { color: var(--el-color-info); }
.bad { color: var(--el-color-danger); }
</style>
