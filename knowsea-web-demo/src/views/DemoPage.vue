<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import DynamicPage from '@/components/DynamicPage.vue'
import { getPageConfig } from '@/data/pages'
import { hasBinding, hydratePageConfig, overviewPath } from '@/data/apiBindings'
import type { PageConfig } from '@/data/pageTypes'

const route = useRoute()
const config = ref<PageConfig>(getPageConfig(route.path))
const live = ref<boolean | undefined>(undefined)
const loading = ref(false)

const retry = ref(0)
const loadError = ref('')

watch([() => route.path, retry], async ([path], _, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  const base = getPageConfig(path)
  config.value = base
  loadError.value = ''
  live.value = undefined
  loading.value = hasBinding(path)
  if (!loading.value) return
  try {
    const result = await hydratePageConfig(path, base)
    if (stale) return
    config.value = result
    live.value = true
  } catch (e) {
    if (stale) return
    if (path === overviewPath) {
      loadError.value = e instanceof Error ? e.message : '请稍后重试'
    } else {
      live.value = false
    }
  } finally {
    if (!stale) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div>
    <div v-if="loading" class="data-source-bar">正在加载数据…</div>
    <div v-else-if="loadError" class="data-source-bar" role="alert">
      <span>看板数据加载失败：{{ loadError }}</span>
      <el-button size="small" @click="retry++">重试</el-button>
    </div>
    <div v-else-if="live !== undefined" class="data-source-bar">
      <span :class="['source-dot', live ? 'online' : 'offline']"></span>
      <span>{{ live ? '已连接后端 API' : '接口加载失败 · 当前为演示数据' }}</span>
    </div>
    <DynamicPage :config="config" :live="live" />
  </div>
</template>
