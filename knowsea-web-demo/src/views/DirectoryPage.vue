<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { catalog, type Catalog, type DirectoryUser, type OrgNode, type Role } from '@/api/access'
import { post } from '@/api/client'
import { auth } from '@/stores/auth'

const route = useRoute()
const mode = route.path.split('/').pop()!
const kind = mode === 'groups' ? 'group' : 'org'
const noun = ({ users: '用户', orgs: '部门', groups: '用户组', roles: '角色' } as Record<string, string>)[mode]
const data = ref<Catalog>()
const keyword = ref(''),
  branch = ref(''),
  loading = ref(false),
  saving = ref(false),
  open = ref(false)
const error = ref('')
const draft = ref<Record<string, any>>({})
const orgs = computed(() => data.value?.nodes.filter((n) => n.kind === 'org') || [])
const groups = computed(() => data.value?.nodes.filter((n) => n.kind === 'group') || [])
const label = (id: string) => data.value?.nodes.find((n) => n.id === id)?.name || '—'
const userLabel = (id: string) => data.value?.users.find((u) => u.id === id)?.display_name || '—'
const roleLabel = (id: string) => data.value?.roles.find((r) => r.id === id)?.name || id
const matches = (...values: string[]) =>
  values.join(' ').toLowerCase().includes(keyword.value.trim().toLowerCase())
interface TreeItem {
  id: string
  label: string
  children: TreeItem[]
}
function tree(parent: string | null): TreeItem[] {
  return orgs.value
    .filter((n) => n.parent_id === parent)
    .map((n) => ({ id: n.id, label: n.name, children: tree(n.id) }))
}
const treeData = computed(() => tree(null))
const users = computed(
  () =>
    data.value?.users.filter(
      (u) =>
        matches(u.display_name, u.username, u.employee_no) &&
        (!branch.value || u.main === branch.value || u.nodes.includes(branch.value)),
    ) || [],
)
const nodes = computed(
  () =>
    data.value?.nodes.filter(
      (n) =>
        n.kind === kind &&
        matches(n.name, n.code) &&
        (!branch.value || n.id === branch.value || n.parent_id === branch.value),
    ) || [],
)
const roles = computed(() => data.value?.roles.filter((r) => matches(r.name)) || [])
const members = (id: string) =>
  data.value?.users.filter((u) => u.main === id || u.nodes.includes(id)).map((u) => u.id) || []
const assignable = computed(() =>
  data.value?.roles.filter(
    (r) =>
      (r.id !== 'super' || mode === 'users') &&
      (auth.isAdmin.value || ['member', 'manager', 'editor', 'reviewer'].includes(r.id)),
  ),
)
async function load() {
  loading.value = true
  try {
    data.value = await catalog()
  } catch (e: any) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}
function edit(row?: DirectoryUser | Role | OrgNode) {
  error.value = ''
  if (mode === 'users') {
    const u = row as DirectoryUser | undefined
    draft.value = u
      ? {
          ...u,
          roles: [...u.roles],
          secondary: u.nodes.filter((id) => orgs.value.some((n) => n.id === id)),
          groups: u.nodes.filter((id) => groups.value.some((n) => n.id === id)),
        }
      : { main: branch.value || 'root', secondary: [], groups: [], roles: ['member'], level: '内部', active: true }
    delete draft.value.nodes
  } else if (mode === 'roles') {
    const r = row as Role | undefined
    draft.value = { id: r?.id, name: r?.name || '', permissions: [...(r?.permissions || [])] }
  } else {
    draft.value = row
      ? { ...row, members: members(row.id) }
      : { kind, active: true, parent_id: kind === 'org' ? branch.value || 'root' : null, members: [], roles: [] }
  }
  open.value = true
}
async function save() {
  saving.value = true
  error.value = ''
  try {
    const body = { ...draft.value }
    if (!body.password) delete body.password
    if (body.valid_to === '') body.valid_to = null
    if (!body.manager_id) delete body.manager_id
    if (mode === 'users') {
      if (!body.username?.trim() || !body.display_name?.trim()) throw Error('请填写登录名和姓名')
      if ((!body.id || body.password) && (body.password?.length || 0) < 8) throw Error('密码至少 8 位')
      body.secondary = body.secondary.filter((id: string) => id !== body.main)
    } else if (!body.name?.trim() || (mode !== 'roles' && !body.code?.trim())) throw Error('请填写名称和编码')
    await post(`/access/${['users', 'roles'].includes(mode) ? mode : 'nodes'}`, body)
    open.value = false
    ElMessage.success('已保存')
    await auth.refresh()
    await load()
  } catch (e: any) {
    error.value = e.message
  } finally {
    saving.value = false
  }
}
onMounted(load)
</script>
<template>
  <div class="page" v-loading="loading">
    <div class="heading">
      <div>
        <h1>{{ route.meta.title }}</h1>
        <p>
          {{
            mode === 'roles'
              ? '角色定义操作能力，知识授权决定可操作的资源范围。'
              : mode === 'groups'
                ? '通过用户组管理跨部门协作，组成员共享该组的角色与授权。'
                : '组织归属用于部门授权；调岗时请一并复核个人授权。'
          }}
        </p>
      </div>
      <el-button type="primary" v-if="mode !== 'roles' || auth.isAdmin.value" @click="edit()"
        >新增{{ noun }}</el-button
      >
    </div>
    <div class="layout" v-if="data">
      <el-card v-if="['users', 'orgs'].includes(mode)" shadow="never" class="tree">
        <div class="heading">
          <b>组织架构</b><el-button link type="primary" @click="branch = ''">全部</el-button>
        </div>
        <el-tree
          :data="treeData"
          node-key="id"
          default-expand-all
          :highlight-current="!!branch"
          :expand-on-click-node="false"
          @node-click="(n: TreeItem) => (branch = n.id)"
        />
      </el-card>
      <el-card shadow="never" class="table"
        ><div class="heading">
          <el-input
            v-model="keyword"
            clearable
            :placeholder="mode === 'users' ? '搜索姓名、账号或工号' : '搜索名称或编码'"
            style="width: 270px"
          />
          <el-button @click="load">刷新</el-button>
        </div>
        <el-table v-if="mode === 'users'" :data="users" row-key="id">
          <el-table-column label="姓名 / 账号" min-width="145"
            ><template #default="{ row }"
              ><b>{{ row.display_name }}</b>
              <p>{{ row.username }}</p></template
            ></el-table-column
          >
          <el-table-column label="主部门" min-width="110"
            ><template #default="{ row }">{{ label(row.main) }}</template></el-table-column
          >
          <el-table-column prop="position" label="岗位" min-width="90" />
          <el-table-column label="直接角色" min-width="155"
            ><template #default="{ row }"
              ><el-tag v-for="r in row.roles" :key="r" size="small">{{ roleLabel(r) }}</el-tag></template
            ></el-table-column
          >
          <el-table-column prop="level" label="最高密级" width="95" />
          <el-table-column label="账号" width="80"
            ><template #default="{ row }"
              ><el-tag :type="row.active ? 'success' : 'info'">{{
                row.active ? '启用' : '停用'
              }}</el-tag></template
            ></el-table-column
          >
          <el-table-column label="操作" fixed="right" width="75"
            ><template #default="{ row }"
              ><el-button link type="primary" @click="edit(row)">编辑</el-button></template
            ></el-table-column
          >
        </el-table>
        <el-table v-else-if="mode === 'roles'" :data="roles">
          <el-table-column prop="name" label="角色" width="150" />
          <el-table-column label="功能权限" min-width="300"
            ><template #default="{ row }"
              ><el-tag v-for="p in row.permissions" :key="p" size="small" type="info">{{
                data.permissions[p]
              }}</el-tag></template
            ></el-table-column
          >
          <el-table-column label="类型" width="90"
            ><template #default="{ row }">{{ row.builtin ? '内置' : '自定义' }}</template></el-table-column
          >
          <el-table-column width="85"
            ><template #default="{ row }"
              ><el-button v-if="!row.builtin && auth.isAdmin.value" link type="primary" @click="edit(row)"
                >编辑</el-button
              ></template
            ></el-table-column
          >
        </el-table>
        <el-table v-else :data="nodes">
          <el-table-column prop="name" label="名称" min-width="140" /><el-table-column
            prop="code"
            label="编码"
            min-width="125"
            show-overflow-tooltip
          />
          <el-table-column v-if="kind === 'org'" label="上级部门" min-width="115"
            ><template #default="{ row }">{{ label(row.parent_id) }}</template></el-table-column
          >
          <el-table-column label="负责人" width="110"
            ><template #default="{ row }">{{ userLabel(row.manager_id) }}</template></el-table-column
          >
          <el-table-column label="成员" width="75"
            ><template #default="{ row }">{{ members(row.id).length }}</template></el-table-column
          >
          <el-table-column label="状态" width="80"
            ><template #default="{ row }">{{ row.active ? '启用' : '停用' }}</template></el-table-column
          >
          <el-table-column label="操作" width="75"
            ><template #default="{ row }"
              ><el-button link type="primary" @click="edit(row)">编辑</el-button></template
            ></el-table-column
          >
        </el-table>
      </el-card>
    </div>
    <el-drawer v-model="open" :title="(draft.id ? '编辑' : '新增') + noun" size="min(520px,96vw)" destroy-on-close>
      <el-form v-if="data" label-position="top" @submit.prevent="save">
        <template v-if="mode === 'users'">
          <el-form-item label="登录名" required
            ><el-input v-model="draft.username" :disabled="!!draft.id" maxlength="64"
          /></el-form-item>
          <el-form-item label="姓名" required
            ><el-input v-model="draft.display_name" maxlength="64"
          /></el-form-item>
          <el-form-item :label="draft.id ? '重置密码（留空不变）' : '初始密码'" :required="!draft.id"
            ><el-input
              v-model="draft.password"
              type="password"
              autocomplete="new-password"
              show-password
              placeholder="至少 8 位"
          /></el-form-item>
          <el-form-item label="主部门"
            ><el-select v-model="draft.main" filterable
              ><el-option v-for="n in orgs" :key="n.id" :label="n.name" :value="n.id" /></el-select
          ></el-form-item>
          <el-form-item label="兼职部门"
            ><el-select v-model="draft.secondary" multiple filterable
              ><el-option
                v-for="n in orgs"
                :key="n.id"
                :disabled="n.id === draft.main"
                :label="n.name"
                :value="n.id" /></el-select
          ></el-form-item>
          <el-form-item label="用户组"
            ><el-select v-model="draft.groups" multiple filterable
              ><el-option v-for="n in groups" :key="n.id" :label="n.name" :value="n.id" /></el-select
          ></el-form-item>
          <el-form-item label="最高密级"
            ><el-radio-group v-model="draft.level"
              ><el-radio-button v-for="l in data.levels" :key="l" :value="l">{{
                l
              }}</el-radio-button></el-radio-group
            ></el-form-item
          >
          <el-form-item label="工号 / 岗位"
            ><el-col :span="11"><el-input v-model="draft.employee_no" placeholder="工号" /></el-col
            ><el-col :offset="1" :span="12"><el-input v-model="draft.position" placeholder="岗位" /></el-col
          ></el-form-item>
          <el-form-item label="电子邮箱"><el-input v-model="draft.email" /></el-form-item>
        </template>
        <el-form-item v-else label="名称" required><el-input v-model="draft.name" maxlength="80" /></el-form-item>
        <template v-if="mode === 'orgs' || mode === 'groups'">
          <el-form-item label="编码" required><el-input v-model="draft.code" maxlength="64" /></el-form-item>
          <el-form-item v-if="kind === 'org' && draft.id !== 'root'" label="上级部门"
            ><el-select v-model="draft.parent_id" filterable
              ><el-option
                v-for="n in orgs"
                :key="n.id"
                :disabled="n.id === draft.id"
                :label="n.name"
                :value="n.id" /></el-select
          ></el-form-item>
          <el-form-item label="负责人（不自动授权）"
            ><el-select v-model="draft.manager_id" filterable clearable
              ><el-option
                v-for="u in data.users"
                :key="u.id"
                :value="u.id"
                :label="u.display_name || u.username" /></el-select
          ></el-form-item>
          <el-form-item v-if="kind === 'group'" label="成员"
            ><el-select v-model="draft.members" multiple filterable
              ><el-option
                v-for="u in data.users"
                :key="u.id"
                :value="u.id"
                :label="u.display_name || u.username" /></el-select
          ></el-form-item>
        </template>
        <el-form-item v-if="mode === 'users' || mode === 'groups'" label="直接角色"
          ><el-select v-model="draft.roles" multiple
            ><el-option v-for="r in assignable" :key="r.id" :value="r.id" :label="r.name" /></el-select
        ></el-form-item>
        <el-form-item v-if="mode === 'roles'" label="功能权限"
          ><el-checkbox-group v-model="draft.permissions"
            ><el-checkbox v-for="(v, k) in data.permissions" :key="k" :value="k">{{
              v
            }}</el-checkbox></el-checkbox-group
          ></el-form-item
        >
        <template v-else-if="draft.id !== 'root'"
          ><el-form-item label="有效期至（含当天）"
            ><el-date-picker type="date" value-format="YYYY-MM-DD" v-model="draft.valid_to" placeholder="长期有效"
          /></el-form-item>
          <el-switch v-model="draft.active" active-text="启用" inactive-text="停用"
        /></template>
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
      </el-form>
      <template #footer
        ><el-button @click="open = false">取消</el-button
        ><el-button type="primary" :loading="saving" @click="save">保存</el-button></template
      >
    </el-drawer>
  </div>
</template>
<style scoped>
.heading,
.layout {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.heading {
  margin-bottom: 16px;
}
.layout {
  align-items: flex-start;
  flex-wrap: wrap;
}
.tree {
  width: 235px;
  overflow: auto;
}
.table {
  flex: 1;
  min-width: min(550px, 100%);
}
h1 {
  font-size: 22px;
  margin: 0;
}
p {
  color: var(--el-text-color-secondary);
  font-size: 13px;
  margin: 5px 0 0;
}
.el-tag {
  margin: 3px;
}
.el-alert {
  margin-top: 15px;
}
</style>
