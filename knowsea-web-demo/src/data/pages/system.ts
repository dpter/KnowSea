import { col, page, rows, statusMap } from './shared'

export const systemPages = {
  '/system/access/users': page('用户与角色', '用户、部门与角色管理，预留 SSO / LDAP / OAuth2 对接', [
    {
      type: 'cards', title: '角色一览',
      items: [
        { title: '管理员', desc: '全部功能：知识库、模型、系统设置、审计与评测', icon: 'Key', tag: '2 人', tone: 'danger' },
        { title: '业务管理员', desc: '配置本库知识、模型与场景，查看本部门审计', icon: 'Operation', tag: '6 人', tone: 'primary' },
        { title: '复核员', desc: '复核反馈、校准切片、维护评测集', icon: 'EditPen', tag: '4 人', tone: 'warning' },
        { title: '普通员工', desc: '智能问答与提交反馈', icon: 'User', tag: '186 人', tone: 'info' },
        { title: '只读访客', desc: '仅查看问答与评测报告', icon: 'View', tag: '12 人', tone: 'success' },
      ],
    },
    {
      type: 'table', title: '用户列表',
      columns: [
        col('name', '姓名', { width: 100 }),
        col('account', '账号', { width: 130, valueType: 'mono' }),
        col('dept', '部门', { width: 130 }),
        col('role', '角色', { width: 130, valueType: 'tag', tagMap: { '管理员': 'danger', '业务管理员': 'primary', '复核员': 'warning', '普通员工': 'info', '只读访客': 'success' } as any }),
        col('auth', '认证方式', { width: 120 }),
        col('last', '最后登录', { width: 160 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'account', 'dept', 'role', 'auth', 'last', 'status'],
        [
          '系统管理员|admin|信息技术部|管理员|本地账号|2026-12-11 14:02|生效',
          '张伟|zhangwei|生产部|业务管理员|LDAP|2026-12-11 13:58|生效',
          '李娜|lina|客服部|业务管理员|LDAP|2026-12-11 13:52|生效',
          '王强|wangqiang|产品中心|业务管理员|SSO|2026-12-11 13:20|生效',
          '陈静|chenjing|人力资源部|复核员|LDAP|2026-12-11 11:40|生效',
          '赵敏|zhaomin|质量部|复核员|SSO|2026-12-10 17:22|生效',
          '刘洋|liuyang|客服部|普通员工|LDAP|2026-12-11 13:47|生效',
          '访客账号|guest|—|只读访客|本地账号|2026-12-08 09:15|生效',
        ]
      ),
      searchPlaceholder: '搜索姓名、账号或部门',
      actions: ['新建用户', '同步组织', '配置 SSO'],
    },
    {
      type: 'alert', alertType: 'info', title: '权限预留',
      message: 'V1 单管理员试点可暂不启用细粒度 ACL，但已预留 tenant_id / owner_id 字段与授权接口。接入真实业务系统前需完成 ACL 阶段。',
    },
  ]),

  '/system/access/policies': page('权限策略', '库级 / 文档级 / 切片级 ACL 与源系统权限继承', [
    {
      type: 'table', title: '权限策略列表',
      columns: [
        col('id', '策略 ID', { width: 100, valueType: 'mono' }),
        col('subject', '主体', { width: 130 }),
        col('object', '对象', { minWidth: 200 }),
        col('level', '层级', { width: 100, valueType: 'tag', tagMap: { '库级': 'primary', '文档级': 'warning', '切片级': 'info' } as any }),
        col('permission', '权限', { width: 130 }),
        col('source', '来源', { width: 120 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['id', 'subject', 'object', 'level', 'permission', 'source', 'status'],
        [
          'P-001|角色:管理员|全部知识库|库级|读写 / 管理|系统内置|生效',
          'P-002|部门:生产部|工装设备库, 安全操作规程|库级|读写|手工配置|生效',
          'P-003|部门:客服部|客服 FAQ 库|库级|读写|手工配置|生效',
          'P-004|角色:只读访客|全部知识库|库级|只读|手工配置|生效',
          'P-005|用户:陈静|设备维护记录.xlsx|文档级|读写|源 ACL 继承|生效',
          'P-006|密级:机密|安全操作规程 第 5 章|切片级|拒绝普通员工|源 ACL 继承|生效',
          'P-007|部门:财务部|差旅管理制度 V1.9|文档级|拒绝（已过期）|有效期规则|生效',
          'P-008|用户:guest|制度规范库|库级|只读|手工配置|生效',
        ]
      ),
      searchPlaceholder: '搜索主体、对象或策略 ID',
      actions: ['新建策略', '权限变更留痕', '可见性查询'],
    },
    {
      type: 'alert', alertType: 'warning', title: '检索期安全裁剪',
      message: '权限必须在检索查询前生效，不能等答案生成后再过滤。召回后按用户身份二次裁剪，答案与溯源都不泄露无权切片。',
    },
  ]),

  '/system/audit/documents': page('文档操作审计', '上传、版本变更、标签修改、下线、删除记录', [
    {
      type: 'table', title: '操作日志',
      columns: [
        col('id', '日志 ID', { width: 120, valueType: 'mono' }),
        col('action', '操作', { width: 120, valueType: 'tag', tagMap: { '上传': 'success', '版本变更': 'primary', '标签修改': 'warning', '下线': 'danger', '删除': 'danger', '预览': 'info' } as any }),
        col('target', '操作对象', { minWidth: 240 }),
        col('detail', '变更详情', { minWidth: 260 }),
        col('operator', '操作人', { width: 90 }),
        col('ip', 'IP 地址', { width: 130, valueType: 'mono' }),
        col('time', '时间', { width: 160 }),
      ],
      data: rows(
        ['id', 'action', 'target', 'detail', 'operator', 'ip', 'time'],
        [
          'AL-88201|版本变更|差旅管理制度 V2.1.docx|V1.9 生效 → 过期，V2.1 生效|李娜|10.0.12.34|2026-12-11 13:41',
          'AL-88200|上传|设备点检表 V3.2.pdf|上传至工装设备库，大小 4.2MB|张伟|10.0.8.17|2026-12-11 13:56',
          'AL-88199|标签修改|工单处理 SOP.md|新增标签「升级」，移除「时效」|李娜|10.0.12.34|2026-12-11 13:49',
          'AL-88198|下线|旧版产品库|知识库状态 生效 → 停用|王强|10.0.9.22|2026-12-11 11:20',
          'AL-88197|删除|临时测试文档.pdf|删除草稿版本，关联任务一并归档|系统|—|2026-12-11 10:05',
          'AL-88196|预览|员工手册 2026.pdf|预览第 3-8 页|陈静|10.0.15.60|2026-12-11 09:32',
        ]
      ),
      searchPlaceholder: '搜索操作对象、操作人或 IP',
      actions: ['按人/时间筛选', '导出日志'],
    },
  ]),

  '/system/audit/queries': page('问答检索审计', '谁提问、命中哪些切片、调用哪个模型、token 消耗', [
    {
      type: 'table', title: '问答审计日志',
      columns: [
        col('id', '请求 ID', { width: 140, valueType: 'mono' }),
        col('user', '提问人', { width: 100 }),
        col('question', '问题', { minWidth: 240 }),
        col('chunks', '命中切片', { minWidth: 200 }),
        col('model', '模型', { width: 140 }),
        col('token', 'Token', { width: 80 }),
        col('latency', '时延', { width: 80 }),
        col('answer', '答案摘要', { minWidth: 240 }),
        col('time', '时间', { width: 150 }),
      ],
      data: rows(
        ['id', 'user', 'question', 'chunks', 'model', 'token', 'latency', 'answer', 'time'],
        [
          'REQ-0881|张伟|设备点检表在哪里下载？|C-88321, C-88320, C-88318|qwen-plus|726|1.2s|在设备管理系统「资料下载」栏目可获取 V3.2 版|13:58',
          'REQ-0880|李娜|差旅报销标准是多少？|C-87940, C-87939|deepseek-v3|812|1.6s|一线城市住宿 500 元/晚，其他 350 元/晚|13:52',
          'REQ-0879|API 用户|工单超时如何升级处理？|C-86210, C-86212|qwen-plus|690|1.9s|30 分钟升级组长，60 分钟升级主管|13:47',
          'REQ-0878|王强|产线 A 设备报警代码 E027|—|qwen2.5-14b|128|0.8s|无依据拒答，提示补充资料|13:41',
          'REQ-0877|陈静|新员工试用期多久？|C-86112, C-86115|deepseek-v3|758|2.1s|试用期 3 个月，表现优异可提前转正|13:35',
        ]
      ),
      searchPlaceholder: '搜索请求 ID、提问人或问题',
      actions: ['按模型筛选', '导出审计日志'],
    },
    {
      type: 'alert', alertType: 'info', title: '可还原性',
      message: '每条记录包含请求 ID、模型版本、检索配置快照、引用切片与 token 消耗，可完整还原当次问答过程。敏感记录脱敏存储。',
    },
  ]),

  '/system/audit/exports': page('访问导出', '登录、下载与 API 调用记录', [
    {
      type: 'table', title: '访问与导出日志',
      columns: [
        col('id', '日志 ID', { width: 120, valueType: 'mono' }),
        col('type', '事件类型', { width: 110, valueType: 'tag', tagMap: { '登录': 'success', '下载': 'warning', 'API 调用': 'primary', '导出': 'info', '登录失败': 'danger' } as any }),
        col('user', '用户 / 系统', { width: 130 }),
        col('target', '对象', { minWidth: 220 }),
        col('detail', '详情', { minWidth: 220 }),
        col('ip', 'IP 地址', { width: 130, valueType: 'mono' }),
        col('time', '时间', { width: 160 }),
      ],
      data: rows(
        ['id', 'type', 'user', 'target', 'detail', 'ip', 'time'],
        [
          'AC-21041|登录|admin|管理控制台|本地账号登录成功|10.0.8.5|2026-12-11 14:02',
          'AC-21040|下载|张伟|设备点检表 V3.2.pdf|下载原始文件，大小 4.2MB|10.0.8.17|2026-12-11 13:58',
          'AC-21039|API 调用|客服系统|/chat/completions|请求 ID REQ-0879，200 OK|10.0.4.12|2026-12-11 13:47',
          'AC-21038|导出|李娜|客服问答记录|导出 CSV，1,286 条|10.0.12.34|2026-12-11 13:10',
          'AC-21037|登录失败|unknown|管理控制台|密码错误 5 次，账号临时锁定|112.65.3.18|2026-12-11 12:44',
          'AC-21036|API 调用|MES 系统|/retrieval/search|429 限流，配额剩余 12%|10.0.6.30|2026-12-11 11:32',
        ]
      ),
      searchPlaceholder: '搜索用户、事件类型或 IP',
      actions: ['按人/时间/模块筛选', '导出日志'],
    },
  ]),

  '/system/settings/storage': page('存储配置', '对象存储、向量库容量与原始件留存策略', [
    {
      type: 'stats', items: [
        { label: '对象存储已用', value: '428', unit: 'GB', icon: 'Coin', tone: 'primary' },
        { label: '配额', value: '1', unit: 'TB', icon: 'Server', tone: 'info' },
        { label: '向量库容量', value: '62%', icon: 'Aim', tone: 'warning' },
        { label: '原始件留存', value: '180', unit: '天', icon: 'Clock', tone: 'success' },
      ],
    },
    {
      type: 'form', title: '存储参数',
      fields: [
        { label: '存储后端', prop: 'backend', value: '本地持久化目录', type: 'select', options: ['本地持久化目录', 'S3 兼容对象存储', 'MinIO'], span: 8 },
        { label: '存储路径', prop: 'path', value: '/data/knowsea/files', span: 12 },
        { label: '原始件留存天数', prop: 'retain', value: 180, type: 'number', span: 8 },
        { label: '解析产物留存', prop: 'artifact', value: 90, type: 'number', span: 8 },
        { label: '过期版本归档', prop: 'archive', value: true, type: 'switch', span: 8 },
        { label: '启用容量预警', prop: 'alert', value: true, type: 'switch', span: 8 },
        { label: '预警阈值', prop: 'threshold', value: 80, type: 'slider', span: 8, min: 50, max: 95 },
      ],
      submitText: '保存存储配置',
    },
    {
      type: 'alert', alertType: 'info', title: '备份策略',
      message: '每日 02:30 备份 PostgreSQL 与原始文件；Milvus 可从事实数据重建。实际恢复演练每月一次，最近一次通过时间 2026-12-01。',
    },
  ]),

  '/system/settings/credentials': page('凭证与调度', '模型密钥、连接器凭证与异步任务队列策略', [
    {
      type: 'table', title: '凭证清单',
      columns: [
        col('name', '凭证名称', { minWidth: 180 }),
        col('type', '类型', { width: 130 }),
        col('env', '环境变量名', { width: 230, valueType: 'mono' }),
        col('scope', '用途', { minWidth: 180 }),
        col('expire', '到期时间', { width: 130 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['name', 'type', 'env', 'scope', 'expire', 'status'],
        [
          '阿里云百炼 API Key|模型密钥|KNOWSEA_DASHSCOPE_KEY|qwen-plus / qwen-max|2027-01-31|生效',
          'DeepSeek API Key|模型密钥|KNOWSEA_DEEPSEEK_KEY|deepseek-v3|长期|生效',
          '共享盘访问凭证|连接器凭证|KNOWSEA_NAS_PASSWORD|制度文件共享盘|2027-03-31|生效',
          '帮助中心站点 Token|连接器凭证|KNOWSEA_WEB_TOKEN|网页抓取|2026-12-20|生效',
          '旧版 OpenAI Key|模型密钥|KNOWSEA_OPENAI_KEY|已停用|2026-10-01|停用',
        ]
      ),
      searchPlaceholder: '搜索凭证名称或环境变量',
      actions: ['新增凭证', '轮换凭证'],
    },
    {
      type: 'form', title: '任务调度策略',
      fields: [
        { label: '任务队列', prop: 'queue', value: 'Redis + RQ', type: 'select', options: ['Redis + RQ', 'Celery', '数据库轮询'], span: 8 },
        { label: '最大并发 Worker', prop: 'workers', value: 8, type: 'number', span: 8 },
        { label: '失败重试次数', prop: 'retry', value: 3, type: 'number', span: 8 },
        { label: '重试间隔（秒）', prop: 'interval', value: 30, type: 'number', span: 8 },
        { label: '任务超时（分钟）', prop: 'timeout', value: 30, type: 'number', span: 8 },
        { label: '指数退避', prop: 'backoff', value: true, type: 'switch', span: 8 },
      ],
      submitText: '保存调度配置',
    },
    {
      type: 'alert', alertType: 'warning', title: '密钥安全',
      message: '密钥只从环境变量读取，数据库仅保存变量名；日志自动脱敏，禁止打印完整密钥。帮助中心站点 Token 将在 9 天后到期，请及时轮换。',
    },
  ]),

  '/system/settings/dictionary': page('基础字典', '有效期规则、标签、部门与全局召回默认参数', [
    {
      type: 'table', title: '字典项',
      columns: [
        col('type', '字典类型', { width: 130, valueType: 'tag', tagMap: { '标签字典': 'primary', '部门字典': 'info', '有效期规则': 'warning', '召回默认': 'success', '拒答话术': 'danger' } as any }),
        col('key', '键', { width: 150, valueType: 'mono' }),
        col('value', '值', { minWidth: 260 }),
        col('desc', '说明', { minWidth: 220 }),
        col('status', '状态', { width: 90, valueType: 'tag', tagMap: statusMap }),
      ],
      data: rows(
        ['type', 'key', 'value', 'desc', 'status'],
        [
          '有效期规则|default_valid_days|730|文档默认有效期 2 年|生效',
          '有效期规则|expire_warning_days|30|到期前 30 天预警|生效',
          '有效期规则|expire_decay_days|7|到期后 7 天停止召回|生效',
          '标签字典|tags|点检, 设备, 报销, 制度, 工单, 质保|全局强制标签候选|生效',
          '部门字典|departments|生产部, 客服部, 产品中心, 财务部|与 LDAP 组织同步|生效',
          '召回默认|top_k|8|默认召回切片数|生效',
          '召回默认|similarity_threshold|0.62|低于阈值触发拒答|生效',
          '召回默认|vector_weight|0.60|混合检索向量权重|生效',
          '拒答话术|refuse_template|抱歉，当前知识库中没有找到可以支持回答该问题的资料……|全局默认拒答话术|生效',
        ]
      ),
      searchPlaceholder: '搜索字典类型、键或值',
      actions: ['新增字典项', '批量导入'],
    },
  ]),

  '/system/settings/alerts': page('观测告警', '时延、成本、命中率与失败率阈值告警', [
    {
      type: 'stats', items: [
        { label: '活跃告警规则', value: 12, icon: 'Bell', tone: 'primary' },
        { label: '今日触发', value: 4, icon: 'WarningFilled', tone: 'warning' },
        { label: '未恢复', value: 1, icon: 'CircleCheck', tone: 'danger' },
        { label: '通知渠道', value: 3, icon: 'Link', tone: 'info' },
      ],
    },
    {
      type: 'chart', title: 'P95 时延与失败率趋势', chartType: 'line', height: 280,
      xAxis: ['08:00', '10:00', '12:00', '14:00', '16:00', '18:00'],
      series: [
        { name: 'P95 时延 (s)', data: [2.1, 2.4, 2.8, 3.4, 2.6, 2.2] },
        { name: '失败率 (%)', data: [0.6, 0.8, 1.1, 2.4, 0.9, 0.7] },
      ],
    },
    {
      type: 'table', title: '告警规则',
      columns: [
        col('name', '规则名称', { minWidth: 180 }),
        col('metric', '监控指标', { width: 140 }),
        col('condition', '触发条件', { width: 160 }),
        col('duration', '持续时间', { width: 100 }),
        col('channel', '通知渠道', { width: 140 }),
        col('status', '状态', { width: 100, valueType: 'tag', tagMap: { '触发中': 'danger', '生效': 'success', '静默': 'info' } as any }),
      ],
      data: rows(
        ['name', 'metric', 'condition', 'duration', 'channel', 'status'],
        [
          'P95 时延过高|响应时延|> 3s|连续 5 分钟|企业微信, 短信|触发中',
          '问答失败率上升|失败率|> 2%|连续 10 分钟|企业微信|生效',
          '检索命中率下降|命中率|< 85%|连续 1 小时|企业微信, 邮件|生效',
          '模型成本异常|日成本|> ¥500|即时|邮件|生效',
          '解析任务积压|排队任务|> 50|连续 15 分钟|企业微信|生效',
          'Milvus 连接异常|健康检查|连续 3 次失败|即时|短信|生效',
        ]
      ),
      searchPlaceholder: '搜索规则名称或指标',
      actions: ['新建告警规则', '通知渠道配置'],
    },
  ]),
}
