<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch, nextTick } from 'vue'
// 按需引入：项目实际只用到折线 / 柱状 / 饼图和 tooltip、legend、grid 组件
//（见 DynamicPage.chartOption 与 EvaluationCenterPage 的 trend），
// 全量 echarts 约 1MB，这里只注册用到的部分以缩小打包体积
import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { AxisPointerComponent, GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { ComposeOption } from 'echarts/core'
import type { BarSeriesOption, LineSeriesOption, PieSeriesOption } from 'echarts/charts'
import type {
  AxisPointerComponentOption, GridComponentOption, LegendComponentOption, TooltipComponentOption,
} from 'echarts/components'

echarts.use([
  BarChart, LineChart, PieChart,
  AxisPointerComponent, GridComponent, LegendComponent, TooltipComponent,
  CanvasRenderer,
])

/** option 类型由已注册的图表 / 组件拼出：调用方若传入未注册的配置会先在类型层暴露 */
type ChartOption = ComposeOption<
  | BarSeriesOption | LineSeriesOption | PieSeriesOption
  | AxisPointerComponentOption | GridComponentOption | LegendComponentOption | TooltipComponentOption
>

const props = withDefaults(defineProps<{
  option: ChartOption
  height?: string
}>(), { height: '280px' })

const el = ref<HTMLElement | null>(null)
let chart: echarts.ECharts | null = null
let observer: ResizeObserver | null = null

function render() {
  if (!el.value) return
  if (!chart) chart = echarts.init(el.value)
  chart.setOption(props.option, true)
}

onMounted(async () => {
  await nextTick()
  render()
  observer = new ResizeObserver(() => chart?.resize())
  if (el.value) observer.observe(el.value)
})

watch(() => props.option, () => render(), { deep: true })

onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div ref="el" :style="{ height, width: '100%' }"></div>
</template>
