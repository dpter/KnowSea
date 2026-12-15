<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { documentApi } from '@/api'
import { imgUrl } from '@/api/urls'
import type { ChunkItem } from '@/api/types'

const visible = ref(false)
const busy = ref(false)
const title = ref('')
const id = ref('')
const target = ref('')
const chunks = ref<ChunkItem[]>([])
const body = ref<HTMLElement>()
const pdf = ref('')
const viewPdf = ref(false)
const warning = ref('')
let seq = 0

function clear() {
  seq++
  if (pdf.value) URL.revokeObjectURL(pdf.value)
  pdf.value = ''
  viewPdf.value = false
  chunks.value = []
  warning.value = ''
}
onBeforeUnmount(clear)

async function locate() {
  await nextTick()
  body.value?.querySelector('.matched')?.scrollIntoView({ block: 'center' })
}
async function open(documentId: string, name: string, chunkId = '') {
  clear()
  const request = seq
  title.value = name
  id.value = documentId
  target.value = chunkId
  visible.value = busy.value = true
  try {
    const list = await documentApi.preview(documentId)
    if (seq !== request) return
    chunks.value = list
    if (chunkId && !list.some(c => c.id === chunkId)) warning.value = '该引用对应的切片已更新，无法精确定位。'
    if (name.toLowerCase().endsWith('.pdf')) {
      try {
        const file = await documentApi.source(documentId)
        if (seq !== request) return
        if (file.type === 'application/pdf') {
          pdf.value = URL.createObjectURL(file)
          viewPdf.value = true
        }
      } catch { if (seq === request) warning.value = 'PDF 原件暂不可用，以下为解析正文。' }
    }
  } catch (e: any) {
    if (seq === request) warning.value = e.message
  } finally {
    if (seq === request) { busy.value = false; await locate() }
  }
}
async function download(documentId: string, name: string) {
  try {
    const file = await documentApi.source(documentId)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(file)
    link.download = name
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
  } catch (e: any) { ElMessage.error(e.message) }
}
defineExpose({ open, download })
</script>

<template>
  <el-dialog v-model="visible" :title="title" append-to-body destroy-on-close width="min(920px, 95vw)" @close="clear" @opened="locate">
    <el-alert v-if="warning" :title="warning" type="warning" :closable="false" />
    <div v-loading="busy" ref="body" class="preview-body">
      <iframe v-if="viewPdf" :title="title" :src="`${pdf}#page=${chunks.find(c => c.id === target)?.page_no || 1}`" />
      <template v-else>
        <section v-for="c in chunks" :key="c.id" :class="{ matched: c.id === target }">
          <small>{{ c.section_path }} {{ c.page_no ? `第 ${c.page_no} 页` : '' }}</small>
          <p>{{ c.content }}</p>
          <img v-for="src in c.images" :key="src" :src="imgUrl(src)" loading="lazy" alt="文档附图" />
        </section>
        <el-empty v-if="!busy && !chunks.length && !warning" description="暂无已发布正文，可尝试下载原件" />
      </template>
    </div>
    <template #footer>
      <el-button v-if="pdf" @click="viewPdf = !viewPdf; locate()">{{ viewPdf ? '查看解析正文' : '查看 PDF' }}</el-button>
      <el-button @click="visible = false">关闭</el-button>
      <el-button type="primary" @click="download(id, title)">下载原件</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.preview-body { height: 63vh; overflow: auto; }
iframe { width: 100%; height: 100%; border: 0; }
section { padding: 12px 18px; border-left: 3px solid transparent; }
.matched { background: #eef4ff; border-color: #2f6bff; }
p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.8; margin: 4px 0; }
img { max-width: 100%; }
small { color: var(--ks-muted); }
</style>
