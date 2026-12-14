<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { knowledgeApi } from '@/api'
import type { KnowledgeBase } from '@/api/types'

const model = defineModel<string | string[]>({ required: true })
const props = defineProps<{ activeOnly?: boolean; selectFirst?: boolean; allOption?: boolean; action?: string }>()
const size = 30
const page = ref(1)
const total = ref(0)
const loading = ref(false)
const options = ref<KnowledgeBase[]>([])
const selected = ref<KnowledgeBase[]>([])
const ids = computed(() => Array.isArray(model.value) ? model.value : model.value ? [model.value] : [])
let keyword = ''
let controller: AbortController | undefined
let requested: { term: string; target: number } | undefined

// 翻页时保留已选项的名称，但不把上一页的候选混入搜索结果。
watch([ids, options], () => {
  const known = new Map([...selected.value, ...options.value].map(item => [item.id, item]))
  selected.value = ids.value.flatMap(id => known.get(id) || [])
}, { immediate: true })
const retained = computed(() => selected.value.filter(k => !options.value.some(item => item.id === k.id)))

async function load(term = '', target = 1) {
  // Element Plus 在打开下拉框时会再次以空关键词调用 remote-method。
  if (requested?.term === term && requested.target === target) return
  requested = { term, target }
  controller?.abort()
  const request = new AbortController()
  controller = request
  loading.value = true
  try {
    const result = await knowledgeApi.listKb({ keyword: term || undefined, page: target, size,
      active_only: props.activeOnly ? 'true' : undefined, ...(props.action ? {action:props.action} : {}) }, request.signal)
    if (request.signal.aborted) return
    keyword = term
    options.value = result.items
    total.value = result.total
    page.value = target
    if (props.selectFirst && !model.value && !term && target === 1 && result.items.length) {
      model.value = result.items[0].id
    }
  } catch (error: any) {
    if (!request.signal.aborted) {
      requested = undefined
      ElMessage.warning(`知识库加载失败：${error.message}`)
    }
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}

// 从历史会话、已有连接器进入时，已选库可能不在当前页。
watch([ids, loading], async (_values, _old, onCleanup) => {
  const id = ids.value[0]
  if (loading.value || !id || Array.isArray(model.value) || selected.value.some(k => k.id === id)) return
  let stale = false
  onCleanup(() => { stale = true })
  try {
    const item = await knowledgeApi.getKb(id)
    if (!stale) selected.value = [item]
  } catch { /* 库已不可见时仅保留原 ID */ }
})
onMounted(() => load())
onScopeDispose(() => controller?.abort())
</script>

<template>
  <el-select v-model="model" filterable remote :remote-method="load" :loading="loading"
    @visible-change="(open: boolean) => { if (open && (!requested || keyword)) load() }">
    <el-option v-if="allOption" label="全部知识库" value="" />
    <el-option v-for="k in retained" :key="k.id" :value="k.id" :label="k.name" style="display: none" />
    <el-option v-for="k in options" :key="k.id" :value="k.id" :label="k.name" />
    <template #footer v-if="total > size">
      <el-pagination size="small" layout="prev, slot, next" :total="total" :page-size="size" :current-page="page"
        @current-change="(value: number) => load(keyword, value)">
        <span>{{ page }} / {{ Math.ceil(total / size) }}</span>
      </el-pagination>
    </template>
  </el-select>
</template>
