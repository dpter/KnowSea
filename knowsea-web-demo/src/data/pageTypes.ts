export type TagTone = 'primary' | 'success' | 'warning' | 'danger' | 'info'

export interface Column {
  prop: string
  label: string
  width?: number
  minWidth?: number
  valueType?: 'text' | 'tag' | 'progress' | 'link' | 'mono'
  tagMap?: Record<string, TagTone>
  align?: 'left' | 'center' | 'right'
}

export interface TableSection {
  type: 'table'
  title?: string
  description?: string
  columns: Column[]
  data: Record<string, any>[]
  searchPlaceholder?: string
  actions?: string[]
  pageSize?: number
  emptyText?: string
}

export interface StatItem {
  label: string
  value: string | number
  unit?: string
  trend?: string
  icon?: string
  tone?: 'primary' | 'success' | 'warning' | 'danger' | 'info'
}

export interface StatsSection {
  type: 'stats'
  title?: string
  items: StatItem[]
}

export interface ChartSection {
  type: 'chart'
  title?: string
  description?: string
  chartType: 'line' | 'bar' | 'pie'
  xAxis?: string[]
  series: { name: string; data: number[] }[]
  height?: number
  unit?: string
}

export interface FormField {
  label: string
  prop: string
  value: any
  type?: 'text' | 'textarea' | 'select' | 'switch' | 'slider' | 'number' | 'password'
  options?: string[]
  span?: number
  tip?: string
  min?: number
  max?: number
}

export interface FormSection {
  type: 'form'
  title?: string
  description?: string
  fields: FormField[]
  submitText?: string
}

export interface StepItem {
  title: string
  desc?: string
  status?: 'finish' | 'process' | 'wait' | 'error'
}

export interface StepsSection {
  type: 'steps'
  title?: string
  steps: StepItem[]
}

export interface TimelineItem {
  time: string
  title: string
  desc: string
  tone?: TagTone
}

export interface TimelineSection {
  type: 'timeline'
  title?: string
  items: TimelineItem[]
}

export interface CardItem {
  title: string
  desc: string
  icon?: string
  tag?: string
  tone?: TagTone
  meta?: string
}

export interface CardsSection {
  type: 'cards'
  title?: string
  items: CardItem[]
}

export interface AlertSection {
  type: 'alert'
  title?: string
  message: string
  alertType?: 'info' | 'success' | 'warning' | 'danger'
}

export interface CodeSection {
  type: 'code'
  title?: string
  language?: string
  code: string
}

export interface DescriptionSection {
  type: 'description'
  title?: string
  items: { label: string; value: string }[]
}

export interface ProgressSection {
  type: 'progress'
  title?: string
  items: { label: string; percent: number; tone?: TagTone }[]
}

export type Section =
  | TableSection | StatsSection | ChartSection | FormSection | StepsSection
  | TimelineSection | CardsSection | AlertSection | CodeSection
  | DescriptionSection | ProgressSection

export interface PageConfig {
  title: string
  subtitle: string
  badge?: string
  sections: Section[]
}
