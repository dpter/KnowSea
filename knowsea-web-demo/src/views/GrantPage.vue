<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { catalog, principals, tiers, type Catalog } from '@/api/access'
import { get, put, del } from '@/api/client'
import { auth } from '@/stores/auth'
interface Grant {
  id: string
  principal: string
  tier: string
  valid_to: string | null
}
interface Decision {
  allowed: boolean
  actions: string[]
  reasons: string[]
  sources: Grant[]
}
const route = useRoute(),
  explain = route.path.endsWith('/explain')
const data = ref<Catalog>(),
  grants = ref<Grant[]>([]),
  kb = ref(''),
  user = ref(''),
  doc = ref('')
const decision = ref<Decision>(),
  loading = ref(false),
  saving = ref(false)
const form = reactive({ principal: '', tier: 'ask', valid_to: null as string | null })
const options = computed(() => (data.value ? principals(data.value) : []))
const name = (key: string) => options.value.find((i) => i.value === key)?.label || key
let version = 0
async function load() {
  const current = ++version
  decision.value = undefined
  grants.value = []
  if (!kb.value || explain) return
  loading.value = true
  try {
    const rows = await get<Grant[]>('/access/grants/' + encodeURIComponent(kb.value))
    if (current === version) grants.value = rows
  } catch (e: any) {
    ElMessage.error(e.message)
  } finally {
    if (current === version) loading.value = false
  }
}
watch(kb, () => {
  form.principal = ''
  form.tier = 'ask'
  form.valid_to = null
  doc.value = ''
  load()
})
watch([user, doc], () => {
  decision.value = undefined
  version++
})
async function change(row?: Grant) {
  const target = kb.value
  if (!row && !form.principal) return ElMessage.info('请先选择授权对象')
  const summary = row
    ? `撤销 ${name(row.principal)} 的直接授权？其他授权来源仍可能有效。`
    : `将 ${name(form.principal)} 的权限设为「${tiers[form.tier]}」？` +
      (form.tier === 'owner' ? '原负责人将失去负责人授权。' : '')
  try {
    await ElMessageBox.confirm(summary, '确认授权变更', { type: 'warning' })
  } catch {
    return
  }
  if (kb.value !== target) return
  saving.value = true
  try {
    if (row) await del('/access/grants/' + row.id)
    else await put('/access/grants/' + encodeURIComponent(target), form)
    ElMessage.success('授权已更新')
    await auth.refresh()
    await load()
  } catch (e: any) {
    ElMessage.error(e.message)
  } finally {
    saving.value = false
  }
}
async function inspect() {
  const current = ++version
  decision.value = undefined
  try {
    const result = await get<Decision>('/access/explain', {
      kb_id: kb.value,
      user_id: user.value,
      document_id: doc.value.trim() || undefined,
    })
    if (current === version) decision.value = result
  } catch (e: any) {
    ElMessage.error(e.message)
  }
}
onMounted(async () => {
  try {
    data.value = await catalog()
    kb.value = data.value.kbs.find((k) => k.id === route.query.kb)?.id || data.value.kbs[0]?.id || ''
  } catch (e: any) {
    ElMessage.error(e.message)
  }
})
</script>
<template>
  <div class="page">
    <h1>{{ route.meta.title }}</h1>
    <p>
      {{
        explain
          ? '按当前组织关系、有效授权和文档限制判断问答权限。'
          : '只有有效的知识授权与角色能力同时满足，才能操作资源。拒绝优先于允许。'
      }}
    </p>
    <el-card shadow="never" v-if="data">
      <el-empty v-if="!data.kbs.length" description="没有可管理的知识库" />
      <template v-else>
        <el-form label-position="top" class="filters" @submit.prevent>
          <el-form-item label="知识库"
            ><el-select v-model="kb" filterable
              ><el-option v-for="k in data.kbs" :key="k.id" :value="k.id" :label="k.name" /></el-select
          ></el-form-item>
          <template v-if="explain">
            <el-form-item label="用户"
              ><el-select v-model="user" filterable
                ><el-option
                  v-for="u in data.users"
                  :key="u.id"
                  :value="u.id"
                  :label="`${u.display_name || u.username} (${u.username})`" /></el-select
            ></el-form-item>
            <el-form-item label="文档 ID（选填）"
              ><el-input v-model="doc" clearable placeholder="留空仅判断知识库"
            /></el-form-item>
            <el-button type="primary" :disabled="!user" @click="inspect">查询权限</el-button>
          </template>
          <template v-else>
            <el-form-item label="授权对象"
              ><el-select v-model="form.principal" filterable placeholder="搜索部门、组或用户"
                ><el-option v-for="o in options" :key="o.value" v-bind="o" /></el-select
            ></el-form-item>
            <el-form-item label="权限"
              ><el-select v-model="form.tier" @change="form.valid_to = null"
                ><el-option
                  v-for="(text, key) in tiers"
                  :key="key"
                  :value="key"
                  :label="text"
                  :disabled="
                    key === 'owner' &&
                    (!form.principal.startsWith('user:') || !(auth.isAdmin.value || auth.can('owner', kb)))
                  " /></el-select
            ></el-form-item>
            <el-form-item label="有效期至（含当天）"
              ><el-date-picker
                v-model="form.valid_to"
                :disabled="form.tier === 'owner'"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="长期有效"
            /></el-form-item>
            <el-button type="primary" :loading="saving" @click="change()">保存授权</el-button>
          </template>
        </el-form>
        <el-alert
          v-if="decision"
          :closable="false"
          :type="decision.allowed ? 'success' : 'warning'"
          :title="decision.allowed ? '允许问答' : decision.reasons.join('；')"
          :description="
            '库级操作：' + (decision.actions.map((a) => data?.permissions[a] || tiers[a] || a).join('、') || '无')
          "
        />
        <template v-if="!explain || decision"
          ><h3>{{ explain ? '生效中的授权来源' : '授权记录' }}</h3>
          <el-table v-loading="loading" :data="decision?.sources || grants" empty-text="暂无授权记录">
            <el-table-column label="授权对象" min-width="220"
              ><template #default="{ row }">{{ name(row.principal) }}</template></el-table-column
            >
            <el-table-column label="协作权限" min-width="105"
              ><template #default="{ row }"
                ><el-tag :type="row.tier === 'deny' ? 'danger' : 'primary'">{{
                  tiers[row.tier]
                }}</el-tag></template
              ></el-table-column
            >
            <el-table-column label="有效期至" min-width="125"
              ><template #default="{ row }">{{ row.valid_to || '长期有效' }}</template></el-table-column
            >
            <el-table-column v-if="!explain" label="操作" width="145"
              ><template #default="{ row }"
                ><template v-if="row.tier !== 'owner'">
                  <el-button
                    link
                    type="primary"
                    @click="
                      Object.assign(form, { principal: row.principal, tier: row.tier, valid_to: row.valid_to })
                    "
                    >编辑</el-button
                  >
                  <el-button link type="danger" :disabled="saving" @click="change(row)">撤销</el-button>
                </template></template
              ></el-table-column
            >
          </el-table>
        </template>
      </template>
    </el-card>
  </div>
</template>
<style scoped>
h1 {
  font-size: 22px;
  margin: 0;
}
p {
  color: var(--el-text-color-secondary);
  font-size: 14px;
}
.filters {
  display: flex;
  align-items: flex-end;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 24px;
}
.filters .el-form-item {
  min-width: 175px;
  flex: 1;
  margin: 0;
}
.filters :deep(.el-date-editor) {
  width: 100%;
}
h3 {
  font-size: 16px;
  margin: 24px 0 10px;
}
</style>
