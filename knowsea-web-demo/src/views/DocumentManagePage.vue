<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { documentApi, knowledgeApi } from '@/api'
import type { DocumentItem, DocumentStats, KnowledgeBase, Page } from '@/api/types'

const loading = ref(false)
const rows = ref<DocumentItem[]>([])
const total = ref(0)
const stats = ref<DocumentStats | null>(null)
const kbs = ref<KnowledgeBase[]>([])
const page = ref(1)
const size = ref(20)

const filters = reactive({ keyword: '', kb_id: '', status: '' })

const statusType = (s: string) => {
  if (s === 'ready') return 'success'
  if (s === 'expired') return 'danger'
  if (s === 'uploaded' || s === 'parsed') return 'warning'
  return 'info'
}
const levelType = (level: string) => level === '机密' ? 'danger' : level === '公开' ? 'success' : 'info'

async function load() {
  loading.value = true
  try {
    const [result, s, kbResult] = await Promise.all([
      documentApi.manage({
        keyword: filters.keyword || undefined,
        kb_id: filters.kb_id || undefined,
        status: filters.status || undefined,
        page: page.value, size: size.value,
      }),
      documentApi.manageStats(),
      knowledgeApi.listKb({ page: 1, size: 100 }),
    ])
    rows.value = (result as Page<DocumentItem>).items
    total.value = (result as Page<DocumentItem>).total
    stats.value = s
    kbs.value = kbResult.items
  } catch (e: any) {
    ElMessage.error(`加载文档失败：${e?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

function search() { page.value = 1; load() }
function onPage(p: number) { page.value = p; load() }
function kbName(id: string) { return kbs.value.find(k => k.id === id)?.name || id }
function validText(v?: string | null) { return v || '长期' }

onMounted(load)
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div>
        <h1>文档管理</h1>
        <p>跨知识库查看文档的版本、有效期、密级与状态；列表已按当前用户的知识库、密级和部门权限过滤。</p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="stats-grid" v-if="stats">
      <div class="stat-item"><span>文档总数</span><strong>{{ stats.total }}</strong></div>
      <div class="stat-item"><span>已生效</span><strong class="ok">{{ stats.ready }}</strong></div>
      <div class="stat-item"><span>处理中</span><strong class="warn">{{ stats.draft }}</strong></div>
      <div class="stat-item"><span>即将到期</span><strong class="warn">{{ stats.expiring }}</strong></div>
      <div class="stat-item"><span>已过期</span><strong class="bad">{{ stats.expired }}</strong></div>
      <div class="stat-item"><span>切片总数</span><strong>{{ stats.total_chunks }}</strong></div>
    </div>

    <el-card class="section-card" shadow="never">
      <template #header><span class="section-title">文档列表</span></template>
      <div class="filters">
        <el-input v-model="filters.keyword" placeholder="搜索文档名称或上传人" clearable style="width: 260px"
          @keyup.enter="search" />
        <el-select v-model="filters.kb_id" clearable placeholder="全部知识库" style="width: 190px" @change="search">
          <el-option v-for="k in kbs" :key="k.id" :label="k.name" :value="k.id" />
        </el-select>
        <el-select v-model="filters.status" clearable placeholder="全部状态" style="width: 150px" @change="search">
          <el-option label="已生效" value="ready" />
          <el-option label="上传中" value="uploaded" />
          <el-option label="解析中" value="parsed" />
          <el-option label="已过期" value="expired" />
        </el-select>
        <el-button type="primary" @click="search">搜索</el-button>
      </div>

      <el-table :data="rows" size="small" border>
        <el-table-column label="文档名称" min-width="230" show-overflow-tooltip>
          <template #default="{ row }">{{ row.title }}</template>
        </el-table-column>
        <el-table-column label="知识库" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.kb_name || kbName(row.kb_id) }}</template>
        </el-table-column>
        <el-table-column label="版本" width="85">
          <template #default="{ row }">{{ row.version }}</template>
        </el-table-column>
        <el-table-column label="有效期至" width="120">
          <template #default="{ row }">{{ validText(row.valid_to) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="95">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="statusType(row.status)">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="切片" width="75">
          <template #default="{ row }">{{ row.chunk_count }}</template>
        </el-table-column>
        <el-table-column label="部门" width="110" show-overflow-tooltip>
          <template #default="{ row }">{{ row.department || '—' }}</template>
        </el-table-column>
        <el-table-column label="密级" width="85">
          <template #default="{ row }">
            <el-tag size="small" effect="light" :type="levelType(row.security_level)">{{ row.security_level }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="标签" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ (row.tags || []).join(', ') || '—' }}</template>
        </el-table-column>
        <el-table-column label="上传人" width="90" show-overflow-tooltip>
          <template #default="{ row }">{{ row.uploader || '—' }}</template>
        </el-table-column>
        <el-table-column label="更新时间" width="150">
          <template #default="{ row }">{{ String(row.updated_at).replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination background layout="total, prev, pager, next" :total="total"
          v-model:current-page="page" :page-size="size" @current-change="onPage" />
      </div>
      <div v-if="!rows.length && !loading" class="empty">没有符合条件的文档</div>
    </el-card>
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
.ok { color: var(--el-color-success); }
.warn { color: var(--el-color-warning); }
.bad { color: var(--el-color-danger); }
</style>
