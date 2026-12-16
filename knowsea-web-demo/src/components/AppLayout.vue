<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Fold, Expand, FullScreen, ArrowDown, SwitchButton,
  UserFilled, HomeFilled, Close
} from '@element-plus/icons-vue'
import { type FlatRoute, iconMap } from '@/data/menu'
import { auth } from '@/stores/auth'
import { checkBackend } from '@/api/client'

import { landing, allowed, visibleMenu } from '@/stores/navigation'
const homePath = computed(landing)
const assistant = ref(false)
const route = useRoute()
const router = useRouter()
const collapsed = ref(false)
const keyword = ref('')
const isFullscreen = ref(false)
const backendOnline = ref<boolean | null>(null)
let healthTimer: number | undefined

async function refreshBackendStatus() {
  backendOnline.value = await checkBackend()
}

onMounted(() => {
  refreshBackendStatus()
  // 定时探活：后端随时可能启停，状态要能自己更新，不用手动刷新页面
  healthTimer = window.setInterval(refreshBackendStatus, 10000)
})

onBeforeUnmount(() => {
  if (healthTimer) window.clearInterval(healthTimer)
})

interface Tab { path: string; title: string }
const tabs = ref<Tab[]>([])

const filteredGroups = computed(() => visibleMenu(keyword.value, assistant.value))

const currentFlat = computed(() => route.meta.flat as FlatRoute)

const defaultOpeneds = computed(() => keyword.value.trim()
  ? filteredGroups.value.map(group => group.id) : [currentFlat.value.groupId])

watch(() => route.path, (path) => {
  if (path === '/login' || !route.meta.title) return
  tabs.value = tabs.value.filter(tab => allowed(tab.path))
  if (!path.startsWith('/scene/chat/')) assistant.value = false
  const title = String(route.meta.title)
  if (!tabs.value.some(t => t.path === path)) {
    tabs.value.push({ path, title })
  }
}, { immediate: true })

function go(path: string) {
  keyword.value = ''
  router.push(path)
}

function closeTab(path: string) {
  const idx = tabs.value.findIndex(t => t.path === path)
  if (idx < 0) return
  tabs.value.splice(idx, 1)
  if (route.path === path) {
    const next = tabs.value[Math.max(0, idx - 1)]
    if (next) router.push(next.path)
  }
}

function toggleFullscreen() {
  if (!document.fullscreenElement) {
    document.documentElement.requestFullscreen?.().then(() => { isFullscreen.value = true }).catch(() => {})
  } else {
    document.exitFullscreen?.().then(() => { isFullscreen.value = false })
  }
}

async function logout() {
  try {
    await ElMessageBox.confirm('确认退出登录？', '提示', { confirmButtonText: '退出', cancelButtonText: '取消', type: 'warning' })
    auth.logout()
    router.push('/login')
  } catch { /* 用户取消 */ }
}

function onCommand(cmd: string) {
  if (cmd === 'logout') logout()
  else if (cmd === 'profile') ElMessage.info(`${auth.username.value} · 允许密级：${auth.user.value?.securityLevels?.join('、') || '未设置'}`)
}
</script>

<template>
  <el-container class="app-shell">
    <el-aside class="app-aside" :width="collapsed ? '64px' : '248px'">
      <div class="aside-logo" :class="{ collapsed }">
        <div class="logo-mark">知</div>
        <div v-if="!collapsed" class="logo-info">
          <div class="logo-name">知海 <em>KnowSea</em></div>
          <div class="logo-sub">企业级 AI 知识底座</div>
        </div>
      </div>

      <div v-if="!collapsed" class="nav-search">
        <el-input v-model="keyword" placeholder="搜索菜单" clearable size="small">
          <template #prefix><el-icon><component :is="iconMap.Search" /></el-icon></template>
        </el-input>
      </div>

      <div class="nav-scroll">
        <el-menu :key="`${assistant}-${collapsed}-${keyword.trim()}`" :default-active="route.path"
          :default-openeds="defaultOpeneds" :collapse="collapsed" :unique-opened="!keyword.trim()"
          class="side-menu" background-color="transparent" text-color="#aebdd4" active-text-color="#ffffff">
          <el-sub-menu v-for="group in filteredGroups" :key="group.id" :index="group.id">
            <template #title>
              <el-icon><component :is="iconMap[group.icon]" /></el-icon>
              <span>{{ group.title }}</span>
            </template>
            <el-menu-item v-for="page in group.pages" :key="page.path" :index="page.path" @click="go(page.path)">
              {{ page.title }}
            </el-menu-item>
          </el-sub-menu>
        </el-menu>
        <div v-if="!filteredGroups.length" class="nav-empty">没有匹配的菜单</div>
      </div>

      <div v-if="!collapsed" class="aside-footer">
        <span class="env-dot"></span> {{ auth.user.value?.displayName || auth.username.value }} · 已登录
      </div>
    </el-aside>

    <el-container class="app-right">
      <el-header class="app-header">
        <div class="header-left">
          <el-icon class="collapse-btn" @click="collapsed = !collapsed">
            <component :is="collapsed ? Expand : Fold" />
          </el-icon>
          <el-breadcrumb separator="/" class="breadcrumb">
            <el-breadcrumb-item :to="{ path: homePath }"><el-icon><component :is="HomeFilled" /></el-icon></el-breadcrumb-item>
            <el-breadcrumb-item>{{ currentFlat?.letter }} · {{ currentFlat?.groupTitle }}</el-breadcrumb-item>
            <el-breadcrumb-item>{{ currentFlat?.title }}</el-breadcrumb-item>
          </el-breadcrumb>
        </div>
        <div class="header-right">
          <el-tag v-if="backendOnline !== null" :type="backendOnline ? 'success' : 'warning'" effect="light" size="small">
            {{ backendOnline ? 'API 在线' : '后端离线' }}
          </el-tag>
          <el-tooltip content="全屏" placement="bottom">
            <el-icon class="header-icon" @click="toggleFullscreen"><component :is="FullScreen" /></el-icon>
          </el-tooltip>
          <el-button v-if="auth.can('ask') && homePath !== '/scene/chat/workbench'" text
            @click="keyword = ''; assistant = !assistant; go(assistant ? '/scene/chat/workbench' : homePath)">
            {{ assistant ? '管理工作台' : '知识助手' }}
          </el-button>
          <el-dropdown @command="onCommand" trigger="click">
            <div class="user-entry">
              <div class="avatar">{{ (auth.user.value?.displayName || auth.username.value).slice(0,1) }}</div>
              <span class="user-name">{{ auth.username.value }}</span>
              <el-icon><component :is="ArrowDown" /></el-icon>
            </div>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile"><el-icon><component :is="UserFilled" /></el-icon> 个人信息</el-dropdown-item>
                <el-dropdown-item command="logout" divided><el-icon><component :is="SwitchButton" /></el-icon> 退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <div class="tab-bar">
        <div class="tab-list">
          <div v-for="tab in tabs.filter(t => !assistant || t.path.startsWith('/scene/chat/'))" :key="tab.path" class="tab-item" :class="{ active: route.path === tab.path }"
            @click="go(tab.path)">
            <span>{{ tab.title }}</span>
            <el-icon v-if="tab.path !== homePath" class="tab-close" @click.stop="closeTab(tab.path)"><component :is="Close" /></el-icon>
          </div>
        </div>
      </div>

      <el-main class="app-main">
        <router-view v-slot="{ Component }">
          <component :is="Component" :key="route.path" />
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>
