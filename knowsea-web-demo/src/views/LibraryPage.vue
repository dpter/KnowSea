<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import KnowledgeSelect from '@/components/KnowledgeSelect.vue'
import { knowledgeApi } from '@/api'
import { get } from '@/api/client'
import type { Chunk, DocumentItem, Page } from '@/api/types'

const kb = ref(''),
  page = ref(1),
  total = ref(0),
  loading = ref(false)
const rows = ref<DocumentItem[]>([]),
  chunks = ref<Chunk[]>([])
const title = ref(''),
  open = ref(false),
  reading = ref(false)
let sequence = 0
watch(kb, () => {
  page.value = 1
  open.value = false
  load()
})
async function load() {
  const id = ++sequence
  loading.value = true
  try {
    const data = await get<Page<DocumentItem>>('/knowledge-bases/' + encodeURIComponent(kb.value) + '/documents', {
      page: page.value,
      size: 20,
      published_only: 'true',
    })
    if (id === sequence) {
      rows.value = data.items
      total.value = data.total
    }
  } catch (e: any) {
    if (id === sequence) {
      rows.value = []
      total.value = 0
      ElMessage.error(e.message)
    }
  } finally {
    if (id === sequence) loading.value = false
  }
}
let readId = 0
async function read(row: DocumentItem) {
  const id = ++readId
  chunks.value = []
  title.value = row.title
  open.value = true
  reading.value = true
  try {
    const result = await knowledgeApi.listChunks(row.id)
    if (id === readId) chunks.value = result
  } catch (e: any) {
    ElMessage.error(e.message)
  } finally {
    if (id === readId) reading.value = false
  }
}
</script>
<template>
  <div class="page">
    <div class="page-heading">
      <div>
        <h1>我的知识库</h1>
        <p>浏览已获得阅读权限的有效文档。仅问答的知识库请在对话工作台使用。</p>
      </div>
      <KnowledgeSelect
        action="read"
        active-only
        select-first
        v-model="kb"
        style="width: 250px"
        placeholder="选择知识库"
      />
    </div>
    <el-card shadow="never" v-loading="loading">
      <el-table :data="rows" empty-text="暂无可阅读的文档">
        <el-table-column label="文档" min-width="240"
          ><template #default="{ row }"
            ><el-button link type="primary" @click="read(row)">{{ row.title }}</el-button></template
          ></el-table-column
        >
        <el-table-column label="版本" prop="version" width="115" />
        <el-table-column label="归属部门" prop="department" min-width="130" />
        <el-table-column label="密级" prop="security_level" width="90" />
        <el-table-column label="有效期至" width="140"
          ><template #default="{ row }">{{ row.valid_to || '长期' }}</template></el-table-column
        >
      </el-table>
      <el-pagination
        style="margin-top: 15px"
        layout="total,prev,pager,next"
        :total="total"
        v-model:current-page="page"
        :page-size="20"
        @current-change="load"
      />
    </el-card>
    <el-drawer v-model="open" :title="title" size="min(740px,96vw)" destroy-on-close @closed="chunks = []">
      <article v-loading="reading">
        <section v-for="c in chunks" :key="c.id">
          <small>{{ c.section_path }}{{ c.page_no ? ` · 第 ${c.page_no} 页` : '' }}</small>
          <p>{{ c.content }}</p>
        </section>
        <el-empty v-if="!reading && !chunks.length" description="暂无已发布正文" />
      </article>
    </el-drawer>
  </div>
</template>
<style scoped>
article {
  min-height: 150px;
}
article p {
  line-height: 1.9;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
small {
  color: var(--el-text-color-secondary);
}
</style>
