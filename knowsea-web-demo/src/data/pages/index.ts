import type { PageConfig } from '../pageTypes'
import { overviewPages } from './overview'
import { dataPages } from './data'
import { modelPages } from './model'
import { scenePages } from './scene'
import { evaluationPages } from './evaluation'
import { systemPages } from './system'

export const pageConfigs: Record<string, PageConfig> = {
  ...overviewPages,
  ...dataPages,
  ...modelPages,
  ...scenePages,
  ...evaluationPages,
  ...systemPages,
}

export function getPageConfig(path: string): PageConfig {
  return pageConfigs[path] ?? {
    title: '页面演示',
    subtitle: '该页面的演示数据正在完善中',
    sections: [],
  }
}
