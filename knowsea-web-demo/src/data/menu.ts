import {
  DataBoard, Monitor, List as ListChecks, Clock, UploadFilled, Link, Refresh,
  FolderOpened, Document, Files, Setting, DataAnalysis, Tickets, Cpu,
  Lock, ChatDotRound, Connection, Grid, DocumentChecked, RefreshRight,
  User, Key, HomeFilled, Search, Operation, Aim, Collection, Reading,
  Bell, Folder, Promotion, InfoFilled, MagicStick, PieChart, Management as Server,
  Download, EditPen, View, Delete, Plus, CircleCheck, WarningFilled,
  Calendar, DataLine, Timer, Coin, Compass, Sort, Guide as Code, Menu as MenuIcon
} from '@element-plus/icons-vue'

export const iconMap: Record<string, any> = {
  DataBoard, Monitor, ListChecks, Clock, UploadFilled, Link, Refresh,
  FolderOpened, Document, Files, Setting, DataAnalysis, Tickets, Cpu,
  Lock, ChatDotRound, Connection, Grid, DocumentChecked, RefreshRight,
  User, Key, HomeFilled, Search, Operation, Aim, Collection, Reading,
  Bell, Folder, Promotion, InfoFilled, MagicStick, PieChart, Server,
  Download, EditPen, View, Delete, Plus, CircleCheck, WarningFilled,
  Calendar, DataLine, Timer, Coin, Compass, Sort, Code, MenuIcon
}

export interface PageItem {
  path: string
  title: string
  view: string
}

interface MenuGroup {
  id: string
  letter: string
  title: string
  icon: string
  pages: PageItem[]
}

export const homePath = '/overview/workbench/overview'
export const platformPath = '/overview/workbench/platform'

// 归属中心与 URL 独立：移动菜单不会破坏书签、深链接和页面级授权。
export const menuGroups: MenuGroup[] = [
  { id: 'overview', letter: 'A', title: '平台总览', icon: 'DataBoard', pages: [
    { path: platformPath, title: '平台概览', view: 'platformOverview' },
    { path: homePath, title: '核心看板', view: 'dashboard' },
  ] },
  { id: 'ingest', letter: 'B', title: '数据接入中心', icon: 'Connection', pages: [
    { path: '/data/sources/upload', title: '文件上传', view: 'upload' },
    { path: '/data/sources/connectors', title: '业务连接器', view: 'connectors' },
    { path: '/data/sources/sync', title: '同步任务', view: 'sync' },
    { path: '/data/jobs/scheduler', title: '任务调度', view: 'scheduler' },
    { path: '/data/jobs/pipeline', title: '管线监控', view: 'pipelineMonitor' },
    { path: '/data/jobs/retry', title: '失败重试', view: 'jobRetry' },
  ] },
  { id: 'assets', letter: 'C', title: '知识资产中心', icon: 'FolderOpened', pages: [
    { path: '/data/knowledge/list', title: '知识库列表', view: 'knowledgeBaseList' },
    { path: '/data/knowledge/domains', title: '知识域管理', view: 'platformDomains' },
    { path: '/data/knowledge/documents', title: '文档管理', view: 'documentManage' },
    { path: '/data/knowledge/chunks', title: '切片管理', view: 'chunkManage' },
  ] },
  { id: 'governance', letter: 'D', title: '知识治理中心', icon: 'DocumentChecked', pages: [
    { path: '/data/jobs/quality', title: '质量校验', view: 'quality' },
    { path: '/overview/workbench/review', title: '修订审核', view: 'platformReview' },
  ] },
  { id: 'ai', letter: 'E', title: 'AI 能力中心', icon: 'Cpu', pages: [
    { path: '/model/models/llm', title: '大模型接入', view: 'modelLlm' },
    { path: '/model/models/embedding', title: 'Embedding 模型', view: 'embedding' },
    { path: '/model/models/rerank', title: '重排模型', view: 'rerank' },
    { path: '/model/models/vectorstore', title: '向量库管理', view: 'vectors' },
    { path: '/data/knowledge/retrieval-config', title: '检索配置', view: 'retrieval' },
  ] },
  { id: 'services', letter: 'F', title: '应用服务中心', icon: 'Grid', pages: [
    { path: '/scene/chat/workbench', title: '对话工作台', view: 'chat' },
    { path: '/scene/chat/library', title: '我的知识库', view: 'library' },
    { path: '/scene/chat/history', title: '会话记录', view: 'chatHistory' },
    { path: '/overview/workbench/apps', title: '应用与授权', view: 'platformApps' },
  ] },
  { id: 'operations', letter: 'G', title: '评测运营中心', icon: 'DataLine', pages: [
    { path: '/evaluation/center/sets', title: '评测集', view: 'evalSets' },
    { path: '/evaluation/center/retrieval', title: '检索评测', view: 'evalRetrieval' },
    { path: '/evaluation/center/generation', title: '生成评测', view: 'evalGeneration' },
    { path: '/evaluation/center/reports', title: '评测报告', view: 'evalReports' },
    { path: '/evaluation/feedback/queue', title: '待复核队列', view: 'fbQueue' },
    { path: '/evaluation/feedback/calibrate', title: '校准动作', view: 'fbCalibrate' },
    { path: '/evaluation/feedback/backflow', title: '回流入库', view: 'fbBackflow' },
    { path: '/overview/workbench/usage', title: '调用台账', view: 'platformUsage' },
    { path: '/model/models/billing', title: '成本统计', view: 'billing' },
    { path: '/system/settings/alerts', title: '观测告警', view: 'alerts' },
  ] },
  { id: 'security', letter: 'H', title: '安全管理中心', icon: 'Lock', pages: [
    { path: '/system/access/orgs', title: '组织架构', view: 'directory' },
    { path: '/system/access/users', title: '用户管理', view: 'directory' },
    { path: '/system/access/groups', title: '用户组管理', view: 'directory' },
    { path: '/system/permissions/roles', title: '角色管理', view: 'directory' },
    { path: '/system/permissions/grants', title: '知识授权', view: 'grants' },
    { path: '/system/permissions/explain', title: '权限查询', view: 'grants' },
    { path: '/system/audit/events', title: '访问与变更记录', view: 'events' },
    { path: '/system/settings/platform', title: '平台环境', view: 'platformEnvironment' },
  ] },
]

export const flatRoutes = menuGroups.flatMap(group => group.pages.map(page => ({
  ...page, groupId: group.id, groupTitle: group.title, letter: group.letter,
})))
export type FlatRoute = typeof flatRoutes[number]
