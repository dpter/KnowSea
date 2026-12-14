<script setup lang="ts">
import { onMounted, onScopeDispose, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { knowledgeApi } from '@/api'
import type { KnowledgeBaseInput, KnowledgeBaseListItem } from '@/api/types'
import { auth } from '@/stores/auth'

const isAdmin = auth.isAdmin
const rows = ref<KnowledgeBaseListItem[]>([])
const total = ref(0)
const page = ref(1)
const size = 20
const searchInput = ref('')
const keyword = ref('')
const loading = ref(false)
const loadError = ref('')
let controller: AbortController | undefined
let disposed = false

const editor = reactive({
  open: false, id: '', name: '', domain: '', description: '', visibility: '私有',
  saving: false, error: '',
})

async function load(): Promise<void> {
  if (disposed) return
  controller?.abort()
  const request = new AbortController()
  controller = request
  loading.value = true
  loadError.value = ''
  try {
    const result = await knowledgeApi.listWithCounts({
      keyword: keyword.value || undefined, page: page.value, size,
    }, request.signal)
    if (request.signal.aborted) return
    const lastPage = Math.max(1, Math.ceil(result.total / size))
    if (page.value > lastPage) {
      page.value = lastPage
      return load()
    }
    rows.value = result.items
    total.value = result.total
  } catch (error) {
    if (request.signal.aborted) return
    rows.value = []
    total.value = 0
    loadError.value = error instanceof Error ? error.message : '加载失败，请重试'
  } finally {
    if (controller === request) {
      controller = undefined
      loading.value = false
    }
  }
}

function search() {
  keyword.value = searchInput.value.trim()
  page.value = 1
  void load()
}

function changePage(next: number) {
  page.value = next
  void load()
}

function openEditor(row?: KnowledgeBaseListItem) {
  Object.assign(editor, {
    open: true, id: row?.id || '', name: row?.name || '', domain: row?.domain || '',
    description: row?.description || '', visibility: row?.visibility ?? '私有', error: '',
  })
}

async function save() {
  if (editor.saving) return
  const body: KnowledgeBaseInput = {
    name: editor.name.trim(), domain: editor.domain.trim() || null,
    description: editor.description.trim() || null, visibility: editor.visibility.trim(),
  }
  if (!body.name || !body.visibility) {
    editor.error = '请填写知识库名称和可见范围说明'
    return
  }
  editor.saving = true
  editor.error = ''
  const id = editor.id
  try {
    if (id) await knowledgeApi.updateKb(id, body)
    else await knowledgeApi.createKb(body)
    if (!id) await auth.refresh()
    if (disposed) return
    editor.open = false
    ElMessage.success(id ? '知识库已更新' : '知识库已创建')
    if (!id) {
      searchInput.value = ''
      search()
    } else {
      await load()
    }
  } catch (error) {
    editor.error = error instanceof Error ? error.message : '保存失败，请重试'
  } finally {
    editor.saving = false
  }
}

onMounted(load)
onScopeDispose(() => { disposed = true; controller?.abort() })
</script>

<template>
  <div class="page">
    <div class="page-heading">
      <div>
        <h1>知识库列表</h1>
        <p>按业务域管理知识库。文档数和已发布切片数只统计当前账号可见的内容。</p>
      </div>
      <el-button v-if="auth.can('create')" type="primary" @click="openEditor()">新建知识库</el-button>
    </div>

    <el-card class="section-card" shadow="never" v-loading="loading">
      <template #header><span class="section-title">全部知识库</span></template>
      <div class="toolbar">
        <el-input v-model="searchInput" placeholder="搜索知识库名称或业务域" clearable
          aria-label="搜索知识库" @keyup.enter="search" @clear="search" />
        <el-button type="primary" @click="search">搜索</el-button>
        <el-button @click="load">刷新</el-button>
      </div>
      <el-alert v-if="loadError" :title="`知识库加载失败：${loadError}`" type="error" :closable="false" show-icon />
      <template v-else>
        <el-table :data="rows" row-key="id" size="small" border empty-text="暂无匹配的知识库">
          <el-table-column prop="name" label="知识库名称" min-width="175" show-overflow-tooltip />
          <el-table-column label="业务域" min-width="105" show-overflow-tooltip>
            <template #default="{ row }">{{ row.domain || '—' }}</template>
          </el-table-column>
          <el-table-column label="文档数" width="90" align="right">
            <template #default="{ row }">{{ row.document_count ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="已发布切片" width="105" align="right">
            <template #default="{ row }">{{ row.published_chunk_count ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="关联模型" min-width="155" show-overflow-tooltip>
            <template #default="{ row }">{{ [row.llm_model, row.embedding_model, row.rerank_model].filter(Boolean).join(' / ') || '—' }}</template>
          </el-table-column>
          <el-table-column prop="visibility" label="授权范围" min-width="120" show-overflow-tooltip />
          <el-table-column label="状态" width="85">
            <template #default="{ row }">
              <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">
                {{ row.status === 'active' ? '生效' : row.status === 'archived' ? '归档' : row.status === 'inactive' ? '停用' : row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="创建人" width="105" show-overflow-tooltip>
            <template #default="{ row }">{{ row.owner || '—' }}</template>
          </el-table-column>
          <el-table-column v-if="isAdmin || auth.hasResource('manage')" label="操作" width="120">
            <template #default="{ row }"><template v-if="auth.can('manage', row.id)">
              <el-button link type="primary" @click="openEditor(row)">编辑</el-button>
              <el-button link type="primary" @click="$router.push({path:'/system/permissions/grants', query:{kb:row.id}})">授权</el-button>
            </template></template>
          </el-table-column>
        </el-table>
        <el-pagination class="pagination" background layout="total, prev, pager, next"
          :current-page="page" :page-size="size" :total="total" @current-change="changePage" />
      </template>
    </el-card>

    <el-dialog v-model="editor.open" :title="editor.id ? '编辑知识库' : '新建知识库'"
      width="min(520px, 94vw)" :show-close="!editor.saving" :close-on-click-modal="false"
      :close-on-press-escape="!editor.saving">
      <el-alert v-if="editor.error" :title="editor.error" type="error" :closable="false" class="form-error" />
      <el-form label-position="top" :disabled="editor.saving" @submit.prevent="save">
        <el-form-item label="知识库名称" required><el-input v-model="editor.name" maxlength="128" /></el-form-item>
        <el-form-item label="业务域"><el-input v-model="editor.domain" maxlength="64" /></el-form-item>
        <el-alert :closable="false" type="info" :title="editor.id ? '请在知识授权中修改可见范围。' : '新建知识库默认为私有，创建后可授权给部门、用户组或个人。'" />
        <el-form-item label="描述"><el-input v-model="editor.description" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="editor.saving" @click="editor.open = false">取消</el-button>
        <el-button type="primary" :loading="editor.saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 14px; }
.toolbar .el-input { width: min(100%, 270px); }
.toolbar .el-button { margin-left: 0; }
.pagination { justify-content: flex-end; margin-top: 14px; }
.form-error { margin-bottom: 14px; }
small { color: var(--el-text-color-secondary); }
</style>
