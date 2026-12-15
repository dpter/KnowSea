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
  id: string
  title: string
  icon?: string
  /** 特殊交互页面：chat / upload / retrieval */
  view?: string
}

export interface MenuSub {
  id: string
  title: string
  icon: string
  pages: PageItem[]
}

export interface MenuGroup {
  id: string
  letter: string
  title: string
  children: MenuSub[]
}

export const menuGroups: MenuGroup[] = [
  {
    id: 'overview', letter: 'A', title: '概览',
    children: [
      { id: 'workbench', title: '工作台', icon: 'DataBoard', pages: [
        { id: 'overview', title: '核心看板', icon: 'DataBoard' },
        { id: 'tasks', title: '任务监控', icon: 'Monitor' },
        { id: 'todos', title: '待办中心', icon: 'ListChecks' },
        { id: 'activity', title: '实时动态', icon: 'Clock' },
      ] },
    ],
  },
  {
    id: 'data', letter: 'B', title: '数据与知识',
    children: [
      { id: 'sources', title: '数据源接入', icon: 'UploadFilled', pages: [
        { id: 'upload', title: '文件上传', icon: 'UploadFilled', view: 'upload' },
        { id: 'connectors', title: '业务连接器', icon: 'Link', view: 'connectors' },
        { id: 'sync', title: '同步任务', icon: 'Refresh', view: 'sync' },
      ] },
      { id: 'knowledge', title: '知识库', icon: 'FolderOpened', pages: [
        { id: 'list', title: '知识库列表', icon: 'FolderOpened', view: 'knowledgeBaseList' },
        { id: 'documents', title: '文档管理', icon: 'Document', view: 'documentManage' },
        { id: 'chunks', title: '切片管理', icon: 'Files', view: 'chunkManage' },
        { id: 'retrieval-config', title: '检索配置', icon: 'Setting', view: 'retrieval' },
      ] },
      { id: 'jobs', title: '处理任务', icon: 'Operation', pages: [
        { id: 'scheduler', title: '任务调度中心', icon: 'Calendar', view: 'scheduler' },
        { id: 'pipeline', title: '管线监控', icon: 'Operation', view: 'pipelineMonitor' },
        { id: 'retry', title: '失败重试', icon: 'RefreshRight', view: 'jobRetry' },
        { id: 'quality', title: '质量校验', icon: 'DataAnalysis', view: 'quality' },
      ] },
    ],
  },
  {
    id: 'model', letter: 'C', title: '模型与安全',
    children: [
      { id: 'models', title: '模型管理', icon: 'Cpu', pages: [
        { id: 'llm', title: '大模型接入', icon: 'Cpu', view: 'modelLlm' },
        { id: 'embedding', title: 'Embedding', icon: 'Aim', view: 'embedding' },
        { id: 'rerank', title: '重排模型', icon: 'Sort', view: 'rerank' },
        { id: 'vectorstore', title: '向量库管理', icon: 'Coin', view: 'vectors' },
        { id: 'billing', title: '成本统计', icon: 'DataLine', view: 'billing' },
      ] },
      { id: 'guard', title: '安全护栏', icon: 'Lock', pages: [
        { id: 'response', title: '应答策略', icon: 'InfoFilled' },
        { id: 'content', title: '内容防护', icon: 'Lock' },
        { id: 'deploy', title: '部署模式', icon: 'Server' },
      ] },
    ],
  },
  {
    id: 'scene', letter: 'D', title: '场景接入',
    children: [
      { id: 'chat', title: '智能问答', icon: 'ChatDotRound', pages: [
        { id: 'workbench', title: '对话工作台', icon: 'ChatDotRound', view: 'chat' },
        { id: 'library', title: '我的知识库', icon: 'Reading', view: 'library' },
        { id: 'history', title: '会话记录', icon: 'Clock', view: 'chatHistory' },
      ] },
      { id: 'integration', title: '业务集成', icon: 'Connection', pages: [
        { id: 'scenarios', title: '接入场景', icon: 'Grid' },
        { id: 'api', title: '开放 API', icon: 'Code' },
        { id: 'routing', title: '检索路由', icon: 'Compass' },
      ] },
    ],
  },
  {
    id: 'evaluation', letter: 'E', title: '评测与沉淀',
    children: [
      { id: 'center', title: '评测中心', icon: 'DocumentChecked', pages: [
        { id: 'sets', title: '评测集', icon: 'Collection', view: 'evalSets' },
        { id: 'retrieval', title: '检索评测', icon: 'Search', view: 'evalRetrieval' },
        { id: 'generation', title: '生成评测', icon: 'MagicStick', view: 'evalGeneration' },
        { id: 'reports', title: '评测报告', icon: 'PieChart', view: 'evalReports' },
      ] },
      { id: 'feedback', title: '复核回流', icon: 'RefreshRight', pages: [
        { id: 'queue', title: '待复核队列', icon: 'ListChecks', view: 'fbQueue' },
        { id: 'calibrate', title: '校准动作', icon: 'EditPen', view: 'fbCalibrate' },
        { id: 'backflow', title: '回流入库', icon: 'Promotion', view: 'fbBackflow' },
      ] },
    ],
  },
  {
    id: 'system', letter: 'F', title: '权限与系统',
    children: [
      { id: 'access', title: '组织与用户', icon: 'User', pages: [
        { id: 'orgs', title: '组织架构', icon: 'OfficeBuilding', view: 'directory' },
        { id: 'users', title: '用户管理', icon: 'User', view: 'directory' },
        { id: 'groups', title: '用户组管理', icon: 'Connection', view: 'directory' },
      ] },
      { id: 'permissions', title: '角色与权限', icon: 'Key', pages: [
        { id: 'roles', title: '角色管理', icon: 'Key', view: 'directory' },
        { id: 'grants', title: '知识授权', icon: 'Lock', view: 'grants' },
        { id: 'explain', title: '权限查询', icon: 'Search', view: 'grants' },
      ] },
      { id: 'audit', title: '审计日志', icon: 'View', pages: [
        { id: 'events', title: '访问与变更记录', icon: 'Document', view: 'events' },
      ] },
      { id: 'settings', title: '系统设置', icon: 'Setting', pages: [
        { id: 'storage', title: '存储配置', icon: 'Coin' },
        { id: 'credentials', title: '凭证与调度', icon: 'Key' },
        { id: 'dictionary', title: '基础字典', icon: 'MenuIcon' },
        { id: 'alerts', title: '观测告警', icon: 'Bell', view: 'alerts' },
      ] },
    ],
  },
]

export interface FlatRoute {
  path: string
  title: string
  groupTitle: string
  subTitle: string
  letter: string
  icon?: string
  view?: string
  groupPath: string
  subPath: string
}

export const flatRoutes: FlatRoute[] = menuGroups.flatMap(group =>
  group.children.flatMap(sub =>
    sub.pages.map(page => ({
      path: `/${group.id}/${sub.id}/${page.id}`,
      groupPath: `/${group.id}/${sub.id}`,
      subPath: `/${group.id}`,
      title: page.title,
      groupTitle: group.title,
      subTitle: sub.title,
      letter: group.letter,
      icon: page.icon,
      view: page.view,
    }))
  )
)

export const homePath = '/overview/workbench/overview'
