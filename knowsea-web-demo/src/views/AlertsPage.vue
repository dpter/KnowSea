<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { monitoringApi } from '@/api'
import type { AlertMetric, MonitoringSnapshot } from '@/api/types'

const snapshot = ref<MonitoringSnapshot>()
const loading = ref(false)
const error = ref('')
const draft = ref<AlertMetric>()
const editing = ref(false)
const page = ref(1)
const size = 10
const now = ref(Date.now())
const checked = computed(() => snapshot.value?.metrics[0]?.checked_at)
const stale = computed(() => !checked.value || now.value - Date.parse(checked.value) > 90000)
const reasons: Record<string, string> = { no_data: '无新样本', disabled: '规则停用', recovered: '已低于阈值' }
const fmt = (v?: string | null) => v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '—'
const label = (key: string) => snapshot.value?.metrics.find(m => m.metric === key)?.label || key
let timer: ReturnType<typeof setInterval> | undefined
let sequence = 0

async function load(quiet = false) {
  const id = ++sequence
  if (!quiet) loading.value = true
  try {
    const data = await monitoringApi.snapshot(page.value, size)
    if (sequence !== id) return
    snapshot.value = data
    error.value = ''
  } catch (e: any) {
    if (sequence === id) error.value = `读取失败，当前数据可能已过期：${e.message}`
  } finally {
    if (sequence === id) loading.value = false
  }
}
async function perform(action: () => Promise<unknown>) {
  if (loading.value) return
  sequence++
  loading.value = true
  try {
    await action()
    editing.value = false
  } catch (e: any) { ElMessage.error(e.message) }
  finally { await load() }
}
function save() {
  const row = draft.value
  if (!row || !Number.isInteger(row.threshold) || row.threshold < 1) return ElMessage.warning('请输入正整数阈值')
  return perform(() => monitoringApi.configure(row.metric, { enabled: row.enabled, threshold: row.threshold }))
}
async function testWebhook() {
  await perform(async () => {
    const result = await monitoringApi.test()
    if (result.ok) ElMessage.success('接收端已确认测试通知')
    else ElMessage.error('通知发送失败，请检查接收端和服务端配置')
  })
}
onMounted(() => {
  load()
  timer = setInterval(() => {
    now.value = Date.now()
    if (!loading.value && !document.hidden) load(true)
  }, 30000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-heading">
      <div><h1>观测告警</h1><p>后台每 30 秒采集一次。指标达到或超过阈值时触发站内告警，确认后仍会持续跟踪。最近采集：{{ fmt(checked) }}</p></div>
      <el-button type="primary" plain @click="perform(monitoringApi.sample)">立即采集</el-button>
    </div>
    <el-alert v-if="error || stale" type="warning" :closable="false" :title="error || (checked ? '采集已超过 90 秒未更新，请检查后台任务' : '尚无采集结果')" />
    <template v-if="snapshot">
      <div class="notice">
        <template v-if="snapshot.webhook">Webhook 通知 · 已送达 {{ snapshot.deliveries.sent || 0 }} · 待送达 {{ (snapshot.deliveries.pending || 0) + (snapshot.deliveries.sending || 0) }} · 最终失败 {{ snapshot.deliveries.failed || 0 }}
          <el-button link type="primary" @click="testWebhook">发送测试通知</el-button>
        </template>
        <span v-else>外部通知未开启，告警仅保存在站内。可在服务端配置 ALERT_WEBHOOK_URL。</span>
      </div>
      <div class="metrics">
        <div class="metric" v-for="m in snapshot.metrics" :key="m.metric">
          <div>{{ m.label }}</div>
          <strong :class="{ breached: m.enabled && m.value !== null && m.value >= m.threshold }">{{ m.value === null ? '暂无样本' : m.unit === '次' ? (m.value ? '连接异常' : '连接正常') : `${m.value} ${m.unit}` }}</strong>
          <div class="rule"><span>{{ m.enabled ? `阈值 ≥ ${m.threshold}` : '告警已停用' }}</span>
            <el-button link type="primary" @click="draft = { ...m }; editing = true">设置</el-button>
          </div>
        </div>
      </div>
      <el-card v-for="active in [true, false]" :key="String(active)" class="section-card" shadow="never">
        <template #header><span class="section-title">{{ active ? `当前告警（${snapshot.active.length}）` : '历史告警' }}</span></template>
        <el-table :data="active ? snapshot.active : snapshot.history" :empty-text="active ? '没有活动告警' : '暂无历史记录'" size="small">
          <el-table-column label="指标" min-width="190"><template #default="{ row }">{{ label(row.metric) }}</template></el-table-column>
          <el-table-column prop="threshold" label="触发时阈值" width="100" />
          <el-table-column prop="peak" label="峰值" width="100" />
          <el-table-column label="首次触发" min-width="155"><template #default="{ row }">{{ fmt(row.opened_at) }}</template></el-table-column>
          <el-table-column label="确认人 / 时间" min-width="165">
            <template #default="{ row }"><template v-if="row.acknowledged_by">{{ row.acknowledged_by }} · {{ fmt(row.acknowledged_at) }}</template><span v-else>未确认</span></template>
          </el-table-column>
          <el-table-column v-if="active" label="处理" width="100" fixed="right">
            <template #default="{ row }">
              <el-tag v-if="row.acknowledged_at" type="warning">已确认</el-tag>
              <el-button v-else link type="primary" @click="perform(() => monitoringApi.acknowledge(row.id))">确认告警</el-button>
            </template>
          </el-table-column>
          <el-table-column v-else label="关闭原因 / 时间" min-width="200">
            <template #default="{ row }">{{ reasons[row.close_reason] }} · {{ fmt(row.closed_at) }}</template>
          </el-table-column>
        </el-table>
        <el-pagination v-if="!active && snapshot.total > size" layout="total, prev, pager, next" :page-size="size" :total="snapshot.total"
          v-model:current-page="page" @current-change="load()" />
      </el-card>
    </template>
    <el-dialog v-model="editing" title="告警规则" width="min(440px, 95vw)">
      <el-form v-if="draft" label-position="top">
        <el-form-item :label="draft.label"><el-switch v-model="draft.enabled" active-text="启用告警" /></el-form-item>
        <el-form-item :label="`触发阈值（${draft.unit}）`"><el-input-number v-model="draft.threshold" :min="1" :max="draft.unit === '%' ? 100 : draft.unit === '次' ? 1 : 10000000" :precision="0" /></el-form-item>
        保存后立即重新判定，停用会关闭该指标的当前告警。
      </el-form>
      <template #footer>
        <el-button @click="editing = false">取消</el-button><el-button type="primary" :loading="loading" @click="save">保存规则</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.notice { margin: 16px 0; color: var(--el-text-color-secondary); font-size: 14px; }
.metrics { display: grid; grid-template-columns: repeat(auto-fit,minmax(170px,1fr)); gap: 12px; margin: 16px 0; }
.metric { padding: 15px; border: 1px solid var(--el-border-color-light); border-radius: 10px; background: var(--el-bg-color); font-size: 13px; }
.metric strong { display: block; margin: 14px 0; font-size: 22px; }
.breached { color: var(--el-color-danger); }
.rule { display: flex; align-items: center; justify-content: space-between; color: var(--el-text-color-secondary); }
.section-card + .section-card, .el-pagination { margin-top: 16px; }
</style>
