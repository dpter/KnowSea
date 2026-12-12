<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { User, Lock, View, Hide, ArrowRight } from '@element-plus/icons-vue'
import { auth } from '@/stores/auth'
import { homePath } from '@/data/menu'

const router = useRouter()
const route = useRoute()
const formRef = ref()
const loading = ref(false)
const showPwd = ref(false)
const form = reactive({ username: 'admin', password: 'admin', remember: true })

const rules = {
  username: [{ required: true, message: '请输入账号', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
}

function handleLogin() {
  formRef.value?.validate((valid: boolean) => {
    if (!valid) return
    loading.value = true
    setTimeout(() => {
      if (auth.login(form.username, form.password)) {
        ElMessage.success('登录成功，欢迎使用知海 KnowSea')
        const redirect = route.query.redirect as string
        router.push(redirect && redirect.startsWith('/') ? redirect : homePath)
      } else {
        ElMessage.error('账号或密码错误，演示账号：admin / admin')
      }
      loading.value = false
    }, 500)
  })
}
</script>

<template>
  <div class="login-page">
    <div class="login-brand">
      <div class="brand-top">
        <div class="brand-logo">
          <span class="logo-mark">知</span>
          <span class="logo-text">知海 <em>KnowSea</em></span>
        </div>
        <div class="brand-tagline">企业级 RAG 知识库平台</div>
      </div>
      <div class="brand-center">
        <h2>让企业知识<br />真正被找到、被信任、被沉淀</h2>
        <p>入库可治理 · 检索可溯源 · 业务可接入 · 效果可评测 · 权限可审计</p>
        <div class="brand-features">
          <div><span>01</span> 数据治理前置，版本与有效期全程可控</div>
          <div><span>02</span> 混合检索 + 重排，答案逐条溯源到文档</div>
          <div><span>03</span> 反馈回流评测闭环，知识库持续自我迭代</div>
          <div><span>04</span> 本地 / 外网模型灵活切换，支持私有化部署</div>
        </div>
      </div>
      <div class="brand-bottom">© 2026 KnowSea · Demo 演示环境</div>
    </div>

    <div class="login-panel">
      <div class="login-card">
        <div class="login-title">欢迎回来</div>
        <div class="login-subtitle">登录管理控制台，开始探索知海知识库</div>
        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" size="large" @keyup.enter="handleLogin">
          <el-form-item label="账号" prop="username">
            <el-input v-model="form.username" placeholder="请输入账号" :prefix-icon="User" autocomplete="username" />
          </el-form-item>
          <el-form-item label="密码" prop="password">
            <el-input v-model="form.password" :type="showPwd ? 'text' : 'password'" placeholder="请输入密码"
              autocomplete="current-password" @keyup.enter="handleLogin">
              <template #prefix><el-icon><component :is="Lock" /></el-icon></template>
              <template #suffix>
                <el-icon class="pwd-eye" @click="showPwd = !showPwd"><component :is="showPwd ? Hide : View" /></el-icon>
              </template>
            </el-input>
          </el-form-item>
          <div class="login-options">
            <el-checkbox v-model="form.remember">记住账号</el-checkbox>
            <el-link type="primary" :underline="false">忘记密码？</el-link>
          </div>
          <el-button type="primary" class="login-btn" :loading="loading" @click="handleLogin">
            登 录 <el-icon><component :is="ArrowRight" /></el-icon>
          </el-button>
        </el-form>
        <div class="demo-tip">
          <el-tag type="info" effect="light">演示账号</el-tag>
          <span>admin / admin（已自动填充，可直接登录）</span>
        </div>
      </div>
    </div>
  </div>
</template>
