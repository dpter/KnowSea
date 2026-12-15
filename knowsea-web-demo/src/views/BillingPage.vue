<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { billingApi } from '@/api'
import type { BillingReport, Rate } from '@/api/types'

const days = ref(7)
const tab = ref<'trend' | 'models' | 'users' | 'departments'>('trend')
const groups = { trend: '日期', models: '模型', users: '用户', departments: '主部门' }
const report = ref<BillingReport>()
const busy = ref(false)
const edit = ref(false)
const draft = ref<Partial<Rate>>({})
const rows = computed(() => report.value?.[tab.value] || [])
const peak = computed(() => rows.value.reduce((max, item) => Math.max(max, item.cost || 0), 0))
function money(value: number | null) {
  if (value === null) return '—'
  return value > 0 && value < 0.000001 ? '< ¥0.000001' : `¥${value.toFixed(6)}`
}
async function load() {
  busy.value = true
  try { report.value = await billingApi.report(days.value) }
  catch (e: any) { report.value = undefined; ElMessage.error(e.message) }
  finally { busy.value = false }
}
function choose(model = '') {
  draft.value = { model, ...report.value?.rates.find(r => r.model === model) }
  edit.value = true
}
async function save() {
  const { model, input_price, output_price } = draft.value
  if (!model?.trim() || typeof input_price !== 'number' || typeof output_price !== 'number') return ElMessage.warning('请完整填写单价')
  busy.value = true
  try {
    await billingApi.rate({ model: model.trim(), input_price, output_price })
    edit.value = false
    ElMessage.success('已保存，仅对新回答生效')
    await load()
  } catch (e: any) { ElMessage.error(e.message) }
  finally { busy.value = false }
}
onMounted(load)
</script>

<template>
  <div class="page" v-loading="busy">
    <div class="page-heading">
      <div><h1>成本统计</h1><p>统计已保存的问答生成用量，按 UTC+8 自然日汇总。不含评测、向量化、重排及其他模型调用。</p></div>
      <el-radio-group v-model="days" @change="load"><el-radio-button v-for="d in [1, 7, 30]" :key="d" :value="d">{{ d === 1 ? '今天' : `近 ${d} 天` }}</el-radio-button></el-radio-group>
    </div>
    <template v-if="report">
      <div class="summary">
        <el-card shadow="never">已计价小计<strong>{{ money(report.summary.cost) }}</strong></el-card>
        <el-card shadow="never">已上报 Token<strong>{{ report.summary.tokens.toLocaleString() }}</strong></el-card>
        <el-card shadow="never">模型回答数<strong>{{ report.summary.calls }}</strong></el-card>
        <el-card shadow="never">未计价回答<strong>{{ report.summary.unpriced }}</strong></el-card>
      </div>
      <el-alert v-if="report.summary.unpriced" :closable="false" type="warning" title="部分回答缺少历史单价或可计费用量，费用仅为已计价小计。横线表示没有计价数据。" />
      <el-card class="section-card" shadow="never">
        <el-tabs v-model="tab"><el-tab-pane v-for="(name, key) in groups" :key="key" :name="key" :label="key === 'trend' ? '每日趋势' : `按${name}`" /></el-tabs>
        <el-table :data="rows" max-height="460" empty-text="此时间段暂无模型回答">
          <el-table-column prop="name" :label="groups[tab]" min-width="155" />
          <el-table-column prop="calls" label="回答数" width="90" />
          <el-table-column prop="tokens" label="Token" min-width="105" />
          <el-table-column prop="unpriced" label="未计价" width="90" />
          <el-table-column label="已计价小计（元）" min-width="235"><template #default="{row}">
            <div class="amount"><span>{{ money(row.cost) }}</span><i v-if="peak && row.cost" :style="{width: `${row.cost / peak * 50}%`}" /></div>
          </template></el-table-column>
        </el-table>
      </el-card>
      <el-card class="section-card" shadow="never">
        <template #header><div class="heading"><b>模型单价 · 元 / 百万 Token</b><el-button type="primary" plain @click="choose()">设置单价</el-button></div></template>
        <el-table :data="report.rates" empty-text="未设置单价，不会估算费用">
          <el-table-column prop="model" label="模型标识" /><el-table-column prop="input_price" label="输入" /><el-table-column prop="output_price" label="输出" />
          <el-table-column width="90"><template #default="{row}"><el-button link type="primary" @click="choose(row.model)">调整</el-button></template></el-table-column>
        </el-table>
      </el-card>
    </template>
    <el-dialog v-model="edit" title="设置单价 · 仅适用于后续回答" width="min(460px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="模型标识（不同服务使用相同标识时共用单价）"><el-select v-model="draft.model" filterable allow-create default-first-option @change="choose"><el-option v-for="name in report?.options" :key="name" :value="name" /></el-select></el-form-item>
        <el-form-item label="输入（元 / 百万 Token）"><el-input-number v-model="draft.input_price" :precision="6" :min="0" :max="10000000" /></el-form-item>
        <el-form-item label="输出（元 / 百万 Token）"><el-input-number v-model="draft.output_price" :precision="6" :min="0" :max="10000000" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="edit=false">取消</el-button><el-button type="primary" :loading="busy" @click="save">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.summary { display: grid; grid-template-columns: repeat(auto-fit,minmax(180px,1fr)); gap: 14px; margin: 18px 0; color: var(--el-text-color-secondary); }
strong { display: block; font-size: 22px; margin-top: 8px; font-variant-numeric: tabular-nums; }
.section-card { margin-top: 18px; }
.heading,.amount { display: flex; align-items: center; gap: 12px; }
.heading { justify-content: space-between; }
.amount span { min-width: 105px; font-variant-numeric: tabular-nums; }
.amount i { height: 8px; border-radius: 4px; background: var(--el-color-primary-light-3); }
</style>
