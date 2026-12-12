<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Fold, Expand, Search, Bell, FullScreen, ArrowDown, SwitchButton,
  Setting, UserFilled, HomeFilled, Close
} from '@element-plus/icons-vue'
import { menuGroups, homePath, iconMap } from '@/data/menu'
import { auth } from '@/stores/auth'
import { checkBackend } from '@/api/client'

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
const tabs = ref<Tab[]>([{ path: homePath, title: '核心看板' }])

const filteredGroups = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return menuGroups
  return menuGroups.map(g => ({
    ...g,
    children: g.children.filter(sub =>
      sub.title.toLowerCase().includes(kw) || sub.pages.some(p => p.title.toLowerCase().includes(kw))
    ),
  })).filter(g => g.children.length)
})

const currentFlat = computed(() => route.meta.flat as any)

const defaultOpeneds = computed(() => {
  const keys: string[] = []
  const currentGroup = menuGroups.find(g => g.id === route.path.split('/')[1])
  menuGroups.forEach(g => {
    const subs = g === currentGroup ? g.children : g.children.slice(0, 1)
    subs.forEach(s => keys.push(`${g.id}-${s.id}`))
  })
  return keys
})

watch(() => route.path, (path) => {
  if (path === '/login' || !route.meta.title) return
  const title = String(route.meta.title)
  if (!tabs.value.some(t => t.path === path)) {
    tabs.value.push({ path, title })
  }
}, { immediate: true })

function go(path: string) {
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
  else if (cmd === 'settings') router.push('/system/settings/storage')
  else if (cmd === 'profile') ElMessage.info('演示环境：账号 admin，角色 管理员')
}
</script>

<template>
  <el-container class="app-shell">
    <el-aside class="app-aside" :width="collapsed ? '64px' : '248px'">
      <div class="aside-logo" :class="{ collapsed }">
        <div class="logo-mark">知</div>
        <div v-if="!collapsed" class="logo-info">
          <div class="logo-name">知海 <em>KnowSea</em></div>
          <div class="logo-sub">企业级 RAG 知识库平台</div>
        </div>
      </div>

      <div v-if="!collapsed" class="nav-search">
        <el-input v-model="keyword" placeholder="搜索菜单" clearable size="small">
          <template #prefix><el-icon><component :is="iconMap.Search" /></el-icon></template>
        </el-input>
      </div>

      <div class="nav-scroll">
        <el-menu :default-active="route.path" :default-openeds="defaultOpeneds" :collapse="collapsed"
          :unique-opened="false" class="side-menu" background-color="transparent" text-color="#aebdd4" active-text-color="#ffffff">
          <template v-for="group in filteredGroups" :key="group.id">
            <div v-if="!collapsed" class="nav-group-label">
              <span class="nav-letter">{{ group.letter }}</span>{{ group.title }}
            </div>
            <template v-for="sub in group.children" :key="sub.id">
              <el-sub-menu :index="`${group.id}-${sub.id}`">
                <template #title>
                  <el-icon><component :is="iconMap[sub.icon]" /></el-icon>
                  <span>{{ sub.title }}</span>
                </template>
                <el-menu-item v-for="p in sub.pages" :key="p.id" :index="`/${group.id}/${sub.id}/${p.id}`"
                  @click="go(`/${group.id}/${sub.id}/${p.id}`)">
                  {{ p.title }}
                </el-menu-item>
              </el-sub-menu>
            </template>
          </template>
        </el-menu>
        <div v-if="!filteredGroups.length" class="nav-empty">没有匹配的菜单</div>
      </div>

      <div v-if="!collapsed" class="aside-footer">
        <span class="env-dot"></span> 演示环境 · V1.0 Demo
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
            <el-breadcrumb-item>{{ currentFlat?.subTitle }}</el-breadcrumb-item>
            <el-breadcrumb-item>{{ currentFlat?.title }}</el-breadcrumb-item>
          </el-breadcrumb>
        </div>
        <div class="header-right">
          <el-tag v-if="backendOnline !== null" :type="backendOnline ? 'success' : 'warning'" effect="light" size="small">
            {{ backendOnline ? 'API 在线' : '演示模式' }}
          </el-tag>
          <el-tooltip content="全局搜索（演示）" placement="bottom">
            <el-icon class="header-icon"><component :is="Search" /></el-icon>
          </el-tooltip>
          <el-tooltip content="全屏" placement="bottom">
            <el-icon class="header-icon" @click="toggleFullscreen"><component :is="FullScreen" /></el-icon>
          </el-tooltip>
          <el-tooltip content="4 条待办提醒" placement="bottom">
            <div class="header-bell" @click="router.push('/overview/workbench/todos')">
              <el-icon class="header-icon"><component :is="Bell" /></el-icon>
              <span class="bell-dot">4</span>
            </div>
          </el-tooltip>
          <el-dropdown @command="onCommand" trigger="click">
            <div class="user-entry">
              <div class="avatar">管</div>
              <span class="user-name">{{ auth.username.value }}</span>
              <el-icon><component :is="ArrowDown" /></el-icon>
            </div>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile"><el-icon><component :is="UserFilled" /></el-icon> 个人信息</el-dropdown-item>
                <el-dropdown-item command="settings"><el-icon><component :is="Setting" /></el-icon> 系统设置</el-dropdown-item>
                <el-dropdown-item command="logout" divided><el-icon><component :is="SwitchButton" /></el-icon> 退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <div class="tab-bar">
        <div class="tab-list">
          <div v-for="tab in tabs" :key="tab.path" class="tab-item" :class="{ active: route.path === tab.path }"
            @click="go(tab.path)">
            <span>{{ tab.title }}</span>
            <el-icon v-if="tab.path !== homePath" class="tab-close" @click.stop="closeTab(tab.path)"><component :is="Close" /></el-icon>
          </div>
        </div>
      </div>

      <el-main class="app-main">
        <router-view v-slot="{ Component }">
          <component :is="Component" />
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>
