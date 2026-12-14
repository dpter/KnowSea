<script setup lang="ts">
import { computed, defineAsyncComponent, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { iconMap } from '@/data/menu'
import type {
  ChartSection, FormSection, PageConfig, StatsSection, StepsSection,
  TableSection, TimelineSection, CardsSection, ProgressSection,
  DescriptionSection, AlertSection, CodeSection
} from '@/data/pageTypes'

const EChart = defineAsyncComponent(() => import('./EChart.vue'))
const props = defineProps<{ config: PageConfig; live?: boolean }>()

const PALETTE = ['#2f6bff', '#00a8a8', '#7b61ff', '#ff9f43', '#ff5c7c', '#24b47e']

const searchMap = reactive<Record<number, string>>({})
const pageMap = reactive<Record<number, number>>({})
const sizeMap = reactive<Record<number, number>>({})
const formMap = reactive<Record<number, Record<string, any>>>({})

watch(() => props.config, (cfg) => {
  Object.keys(searchMap).forEach(k => delete searchMap[Number(k)])
  Object.keys(pageMap).forEach(k => delete pageMap[Number(k)])
  Object.keys(sizeMap).forEach(k => delete sizeMap[Number(k)])
  Object.keys(formMap).forEach(k => delete formMap[Number(k)])
  cfg.sections.forEach((s, i) => {
    if (s.type === 'table') {
      pageMap[i] = 1
      sizeMap[i] = (s as TableSection).pageSize || 10
    }
    if (s.type === 'form') {
      const f = s as FormSection
      formMap[i] = Object.fromEntries(f.fields.map(field => [field.prop, field.value]))
    }
  })
}, { immediate: true })

function sectionTitle(section: any, index: number): string {
  return section.title || `区块 ${index + 1}`
}

function filteredTotal(section: TableSection, idx: number): number {
  const kw = (searchMap[idx] || '').trim().toLowerCase()
  if (!kw) return section.data.length
  return section.data.filter(row => Object.values(row).some(v => String(v).toLowerCase().includes(kw))).length
}

function displayedRows(section: TableSection, idx: number) {
  const kw = (searchMap[idx] || '').trim().toLowerCase()
  const list = kw
    ? section.data.filter(row => Object.values(row).some(v => String(v).toLowerCase().includes(kw)))
    : section.data
  const size = sizeMap[idx] || section.pageSize || 10
  const start = ((pageMap[idx] || 1) - 1) * size
  return list.slice(start, start + size)
}

function chartOption(section: ChartSection): any {
  if (section.chartType === 'pie') {
    return {
      color: PALETTE,
      tooltip: { trigger: 'item' },
      legend: { bottom: 0, icon: 'circle', itemWidth: 8, itemHeight: 8 },
      series: [{
        type: 'pie', radius: ['42%', '68%'], center: ['50%', '45%'],
        avoidLabelOverlap: true,
        itemStyle: { borderColor: '#fff', borderWidth: 2, borderRadius: 4 },
        label: { formatter: '{b} {d}%', fontSize: 12 },
        data: (section.xAxis || []).map((name, i) => ({ name, value: section.series[0]?.data[i] ?? 0 })),
      }],
    }
  }
  return {
    color: PALETTE,
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { top: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 8, textStyle: { fontSize: 12 } },
    grid: { left: 48, right: 24, bottom: 28, top: 42 },
    xAxis: { type: 'category', data: section.xAxis || [], axisTick: { show: false }, axisLabel: { fontSize: 11 } },
    yAxis: { type: 'value', name: section.unit || '', nameTextStyle: { fontSize: 11 }, splitLine: { lineStyle: { type: 'dashed' } } },
    series: section.series.map(s => ({
      name: s.name, type: section.chartType, data: s.data,
      smooth: section.chartType === 'line',
      symbolSize: 7,
      barMaxWidth: 36,
      lineStyle: { width: 3 },
      areaStyle: section.chartType === 'line' ? { opacity: 0.06 } : undefined,
    })),
  }
}

function onAction(action: string) {
  ElMessage.info(`${action}：演示环境仅展示交互，未连接后端服务。`)
}

function onSubmit(section: FormSection, idx: number) {
  ElMessage.success(`${section.submitText || '保存'}成功（演示数据已模拟提交）`)
  console.log('form values', idx, formMap[idx])
}

const stepStatus = (s?: string) => s === 'finish' ? 'finish' : s === 'process' ? 'process' : s === 'error' ? 'error' : 'wait'
const toneClass = (tone?: string) => `tone-${tone || 'info'}`
</script>

<template>
  <div class="dynamic-page">
    <div class="page-heading">
      <div>
        <h1>{{ config.title }}</h1>
        <p>{{ config.subtitle }}</p>
      </div>
      <div class="heading-tags">
        <el-tag v-if="live !== undefined" :type="live ? 'success' : 'info'" effect="light" size="large">
          {{ live ? '实时数据' : '演示数据' }}
        </el-tag>
        <el-tag v-if="config.badge" type="primary" effect="light" size="large">{{ config.badge }}</el-tag>
      </div>
    </div>

    <template v-for="(section, idx) in config.sections" :key="idx">
      <!-- 指标卡 -->
      <el-card v-if="section.type === 'stats'" class="section-card" shadow="never">
        <template #header><span class="section-title">{{ sectionTitle(section, idx) }}</span></template>
        <div class="stat-grid">
          <div v-for="item in (section as StatsSection).items" :key="item.label" class="stat-item" :class="toneClass(item.tone)">
            <div class="stat-icon"><el-icon><component :is="iconMap[item.icon || 'DataBoard']" /></el-icon></div>
            <div class="stat-body">
              <div class="stat-label">{{ item.label }}</div>
              <div class="stat-value">{{ item.value }}<small v-if="item.unit && item.value !== '—'">{{ item.unit }}</small></div>
              <div v-if="item.trend" class="stat-trend">{{ item.trend }}</div>
            </div>
          </div>
        </div>
      </el-card>

      <!-- 表格 -->
      <el-card v-else-if="section.type === 'table'" class="section-card" shadow="never">
        <template #header>
          <div class="section-header">
            <div>
              <span class="section-title">{{ sectionTitle(section, idx) }}</span>
              <span v-if="(section as TableSection).description" class="section-desc">{{ (section as TableSection).description }}</span>
            </div>
            <div class="header-actions">
              <el-input v-if="(section as TableSection).searchPlaceholder" v-model="searchMap[idx]" clearable
                :placeholder="(section as TableSection).searchPlaceholder" style="width:230px" size="default">
                <template #prefix><el-icon><component :is="iconMap.Search" /></el-icon></template>
              </el-input>
              <el-button v-for="a in (section as TableSection).actions || []" :key="a" @click="onAction(a)">{{ a }}</el-button>
            </div>
          </div>
        </template>
        <el-table :data="displayedRows(section as TableSection, idx)" stripe border style="width:100%" table-layout="auto" size="default">
          <el-table-column type="index" label="#" width="52" align="center" />
          <el-table-column v-for="c in (section as TableSection).columns" :key="c.prop"
            :prop="c.prop" :label="c.label" :width="c.width" :min-width="c.minWidth" :align="c.align || 'left'" show-overflow-tooltip>
            <template #default="{ row }">
              <span v-if="c.valueType === 'tag'" class="cell-tag">
                <el-tag :type="(c.tagMap || {})[String(row[c.prop])] || 'info'" effect="light" size="small">{{ row[c.prop] || '—' }}</el-tag>
              </span>
              <span v-else-if="c.valueType === 'progress'" class="cell-progress">
                <el-progress :percentage="parseInt(row[c.prop]) || 0" :stroke-width="8" :show-text="false" style="width:70px" />
                <span>{{ row[c.prop] }}</span>
              </span>
              <span v-else-if="c.valueType === 'mono'" class="mono">{{ row[c.prop] || '—' }}</span>
              <el-link v-else-if="c.valueType === 'link'" type="primary" @click="onAction(`查看 ${row[c.prop]}`)">{{ row[c.prop] }}</el-link>
              <span v-else>{{ row[c.prop] ?? '—' }}</span>
            </template>
          </el-table-column>
        </el-table>
        <div class="pagination-row">
          <el-pagination background layout="total, sizes, prev, pager, next" :total="filteredTotal(section as TableSection, idx)"
            v-model:current-page="pageMap[idx]" v-model:page-size="sizeMap[idx]" :page-sizes="[5, 10, 20, 50]" />
        </div>
      </el-card>

      <!-- 图表 -->
      <el-card v-else-if="section.type === 'chart'" class="section-card" shadow="never">
        <template #header>
          <div class="section-header">
            <div>
              <span class="section-title">{{ sectionTitle(section, idx) }}</span>
              <span v-if="(section as ChartSection).description" class="section-desc">{{ (section as ChartSection).description }}</span>
            </div>
          </div>
        </template>
        <EChart :option="chartOption(section as ChartSection)" :height="`${(section as ChartSection).height || 280}px`" />
      </el-card>

      <!-- 表单 -->
      <el-card v-else-if="section.type === 'form'" class="section-card" shadow="never">
        <template #header>
          <div class="section-header">
            <div>
              <span class="section-title">{{ sectionTitle(section, idx) }}</span>
              <span v-if="(section as FormSection).description" class="section-desc">{{ (section as FormSection).description }}</span>
            </div>
          </div>
        </template>
        <el-form label-position="top" class="demo-form">
          <el-row :gutter="20">
            <el-col v-for="f in (section as FormSection).fields" :key="f.prop" :span="f.span || 8">
              <el-form-item :label="f.label">
                <el-switch v-if="f.type === 'switch'" v-model="formMap[idx][f.prop]" />
                <el-slider v-else-if="f.type === 'slider'" v-model="formMap[idx][f.prop]" :min="f.min || 0" :max="f.max || 100" show-input />
                <el-select v-else-if="f.type === 'select'" v-model="formMap[idx][f.prop]" style="width:100%">
                  <el-option v-for="o in f.options || []" :key="o" :label="o" :value="o" />
                </el-select>
                <el-input-number v-else-if="f.type === 'number'" v-model="formMap[idx][f.prop]" style="width:100%" :min="0" controls-position="right" />
                <el-input v-else-if="f.type === 'textarea'" v-model="formMap[idx][f.prop]" type="textarea" :rows="3" />
                <el-input v-else v-model="formMap[idx][f.prop]" :type="f.type === 'password' ? 'password' : 'text'" />
                <div v-if="f.tip" class="field-tip">{{ f.tip }}</div>
              </el-form-item>
            </el-col>
          </el-row>
          <div class="form-footer">
            <el-button type="primary" @click="onSubmit(section as FormSection, idx)">{{ (section as FormSection).submitText || '保存' }}</el-button>
            <el-button @click="onAction('重置')">重置</el-button>
          </div>
        </el-form>
      </el-card>

      <!-- 步骤 -->
      <el-card v-else-if="section.type === 'steps'" class="section-card" shadow="never">
        <template #header><span class="section-title">{{ sectionTitle(section, idx) }}</span></template>
        <el-steps :active="(section as StepsSection).steps.findIndex(s => s.status === 'process' || s.status === 'wait')" align-center finish-status="success" class="demo-steps">
          <el-step v-for="s in (section as StepsSection).steps" :key="s.title" :title="s.title" :description="s.desc" :status="stepStatus(s.status)" />
        </el-steps>
      </el-card>

      <!-- 时间线 -->
      <el-card v-else-if="section.type === 'timeline'" class="section-card" shadow="never">
        <template #header><span class="section-title">{{ sectionTitle(section, idx) }}</span></template>
        <el-timeline>
          <el-timeline-item v-for="item in (section as TimelineSection).items" :key="item.time + item.title"
            :timestamp="item.time" placement="top" :type="item.tone || 'primary'">
            <div class="timeline-title">{{ item.title }}</div>
            <div class="timeline-desc">{{ item.desc }}</div>
          </el-timeline-item>
        </el-timeline>
      </el-card>

      <!-- 卡片 -->
      <el-card v-else-if="section.type === 'cards'" class="section-card" shadow="never">
        <template #header><span class="section-title">{{ sectionTitle(section, idx) }}</span></template>
        <div class="info-card-grid">
          <div v-for="item in (section as CardsSection).items" :key="item.title" class="info-card">
            <div class="info-card-top">
              <div class="info-card-icon" :class="toneClass(item.tone)"><el-icon><component :is="iconMap[item.icon || 'InfoFilled']" /></el-icon></div>
              <el-tag v-if="item.tag" :type="item.tone || 'info'" effect="light" size="small">{{ item.tag }}</el-tag>
            </div>
            <div class="info-card-title">{{ item.title }}</div>
            <div class="info-card-desc">{{ item.desc }}</div>
            <div v-if="item.meta" class="info-card-meta">{{ item.meta }}</div>
          </div>
        </div>
      </el-card>

      <!-- 提示 -->
      <el-alert v-else-if="section.type === 'alert'" :title="(section as AlertSection).title || '提示'"
        :type="(section as AlertSection).alertType || 'info'" :description="(section as AlertSection).message"
        show-icon :closable="false" class="section-alert" />

      <!-- 代码 -->
      <el-card v-else-if="section.type === 'code'" class="section-card" shadow="never">
        <template #header>
          <div class="section-header"><span class="section-title">{{ sectionTitle(section, idx) }}</span>
            <el-button size="small" @click="onAction('复制代码')">复制</el-button></div>
        </template>
        <pre class="code-block"><code>{{ (section as CodeSection).code }}</code></pre>
      </el-card>

      <!-- 描述列表 -->
      <el-card v-else-if="section.type === 'description'" class="section-card" shadow="never">
        <template #header><span class="section-title">{{ sectionTitle(section, idx) }}</span></template>
        <el-descriptions :column="2" border>
          <el-descriptions-item v-for="item in (section as DescriptionSection).items" :key="item.label" :label="item.label">
            {{ item.value }}
          </el-descriptions-item>
        </el-descriptions>
      </el-card>

      <!-- 进度 -->
      <el-card v-else-if="section.type === 'progress'" class="section-card" shadow="never">
        <template #header><span class="section-title">{{ sectionTitle(section, idx) }}</span></template>
        <div class="progress-grid">
          <div v-for="item in (section as ProgressSection).items" :key="item.label" class="progress-item">
            <div class="progress-label">{{ item.label }}<span>{{ item.percent }}%</span></div>
            <el-progress :percentage="item.percent" :status="item.tone === 'success' ? 'success' : item.tone === 'danger' ? 'exception' : undefined" :stroke-width="10" />
          </div>
        </div>
      </el-card>
    </template>

    <div v-if="!config.sections.length" class="empty-page">
      <el-empty description="该页面演示内容正在完善中" />
    </div>
  </div>
</template>
