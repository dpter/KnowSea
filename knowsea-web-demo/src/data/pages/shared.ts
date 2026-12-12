import type { Column, PageConfig, Section, TagTone } from '../pageTypes'

/** 用竖线分隔的紧凑数据构造表格行 */
export function rows(cols: string[], lines: string[]): Record<string, any>[] {
  return lines.map(line => {
    const cells = line.split('|')
    const row: Record<string, any> = {}
    cols.forEach((c, i) => { row[c] = (cells[i] ?? '').trim() })
    return row
  })
}

export function col(prop: string, label: string, extra: Partial<Column> = {}): Column {
  return { prop, label, ...extra }
}

export const statusMap: Record<string, TagTone> = {
  '生效': 'success', '成功': 'success', '已回流': 'success', '正常': 'success',
  '运行中': 'primary', '处理中': 'primary', '已解决': 'primary', '启用': 'success',
  '排队中': 'info', '草稿': 'info', '待处理': 'warning', '待复核': 'warning',
  '运行中·正常': 'primary', '过期': 'danger', '失败': 'danger', '停用': 'danger',
  '已忽略': 'info', '已归档': 'info', '低置信': 'warning', '未命中': 'danger',
}

export function toneOf(value: string): TagTone {
  return statusMap[value] ?? 'info'
}

export function page(title: string, subtitle: string, sections: Section[], badge?: string): PageConfig {
  return { title, subtitle, badge, sections }
}
