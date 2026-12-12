<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import DynamicPage from '@/components/DynamicPage.vue'
import { getPageConfig } from '@/data/pages'
import { hasBinding, hydratePageConfig } from '@/data/apiBindings'
import type { PageConfig } from '@/data/pageTypes'

const route = useRoute()
const config = ref<PageConfig>(getPageConfig(route.path))
const live = ref<boolean | undefined>(undefined)
const loading = ref(false)

watch(() => route.path, async (path) => {
  const base = getPageConfig(path)
  config.value = base
  live.value = hasBinding(path) ? false : undefined
  if (!hasBinding(path)) return

  loading.value = true
  try {
    config.value = await hydratePageConfig(path, base)
    live.value = true
  } catch (e) {
    // 后端没启动 / 接口报错时静默回退到演示数据，页面依然可用
    console.warn('[knowsea] 实时数据加载失败，已回退演示数据：', e)
    config.value = base
    live.value = false
  } finally {
    loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div>
    <div v-if="live !== undefined" class="data-source-bar">
      <span :class="['source-dot', live ? 'online' : 'offline']"></span>
      <span>{{ live ? '已连接后端 API · 当前表格为实时数据' : '后端未连接 · 当前为演示数据' }}</span>
      <span v-if="loading" class="source-loading">加载中…</span>
    </div>
    <DynamicPage :config="config" :live="live" />
  </div>
</template>
