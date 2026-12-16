# KnowSea 制造业质检试点 · 运行和接入手册

2026-12-16 · [开发清单](development-plan.md) · [基线和验收门槛](pilot-baseline.md) · [OpenAPI 1.0.0](contracts/open-v1.yaml)

**当前决策：暂停生产放量，允许本地验证。** 首域 `quality`，应用 `qms`。虚构的 AX10 来料规程是首个开发样例，不是生产数据。质检员可以找条款、查当前数值、回看证据、申请人工复核。平台不判断实际批次是否合格，不改变订单、不审批、不查历史时点，未接入真实 MES、QMS、PLM 或身份平台。

> **正常使用平台不需要运行本脚本。** 日常部署使用现有业务数据库，按[平台管理与升级](../knowsea-backend/OPERATIONS.md#平台管理与升级)操作。下文只说明如何单独演示制造业质检。

## 1. 先跑一次验证

在仓库根目录打开 PowerShell。要求后端自有 Python 环境、测试依赖（含 httpx）及前端 npm 依赖已安装。无需模型、向量服务或真实凭据。

```powershell
.\knowsea-backend\knowsea\Scripts\python.exe .\knowsea-backend\scripts\quality_pilot.py --check
```

[脚本](../knowsea-backend/scripts/quality_pilot.py) 在临时目录初始化 SQLite 与上传目录，经 FastAPI TestClient 请求真实路由，核对两端 8 件 → 12 件 → 无依据、三类员工、反馈、旧引用和停用。它不会改动原有业务库，退出即丢弃本次数据。脚本不运行生产压力测试。

## 2. 打开两个界面

```powershell
# 窗口一：首次输入自定临时演示口令，12–128 位，不要复用真实密码
.\knowsea-backend\knowsea\Scripts\python.exe .\knowsea-backend\scripts\quality_pilot.py
```

```powershell
# 窗口二
cd knowsea-web-demo
npm.cmd run dev -- --host 127.0.0.1 --strictPort
```

后端只监听 127.0.0.1:8000，Vite 在 5173 代理 `/api` 与 `/open`。若端口已占用，先确认原有服务归属，不要把演示连到其他数据库。使用独立浏览器配置或隐私窗口，以免复用另一个环境的工作台登录态。退出用 Ctrl+C；这不是长期存储或备份方案。

| 入口 | 账号 | 演示操作 |
| --- | --- | --- |
| [平台概览](http://127.0.0.1:5173/#/overview/workbench/platform) | `admin` | 平台总览 → 平台概览：通过常用操作进入知识域管理、应用与授权、修订审核和调用台账。管理员为演示库负责人，默认不在 qms 成员列表。 |
| [对话工作台](http://127.0.0.1:5173/#/scene/chat/workbench) | `reader` | 选择“来料检验规程”，输入 `AX10来料抽检数量是多少？`。应得到 8 件及引用。 |
| [独立质检端](http://127.0.0.1:5173/quality.html) | `reader` | 保持 `qms` / `quality`，查依据、提问、回看、申请复核。记录调用号，在管理页查询；反馈进入已有人工队列。 |
| 同一质检端 | `asker` / `visitor` | 前者只能得到数值结论，不能读取片段、引用和详情；后者虽是应用成员，但没有域内知识权限，两种操作均被拒绝。 |

普通启动默认提供内部平台管理，不加载示范应用或临时资料。管理员可以从“平台总览 → 平台概览”查看对外 API 和问答开关；若处于助手模式，请先点右上角“管理工作台”。知识域与应用管理、调用台账仅向管理员显示；绑定域和授予域权限还需要对应库管理权。“知识治理中心 → 修订审核”按知识库管理权和文档阅读范围过滤。旧的试点概览及业务集成书签会重定向。

四个本地账号共享本次自定的临时演示口令，不能用作真实身份方案。独立客户端为 [HTML](../knowsea-web-demo/public/quality.html) 和 [JavaScript](../knowsea-web-demo/public/quality.js)，没有 Vue、内部请求封装和工作台存储依赖。演示委托只留在页面内存，有效期 600 秒。退出页面清除本地状态；应用与授权变化会使旧委托失效。

### 换版与撤回

1. 预置 [V1](../knowsea-backend/examples/quality-V1.txt) 已经通过发布流程。管理员在文档管理中打开版本，选择 [V2 样例](../knowsea-backend/examples/quality-V2.txt)，版本填 `V2`。验收时通过版本操作更新，不能作为独立文档上传，否则属于两个系列，矛盾时应返回冲突。
2. 索引完成后进入“修订审核”，比较候选与前版、来源、指纹、时间、事件与原因。待审期间两端仍为 8 件；批准后为 12 件。旧引用回看被拒，旧消息不再显示不可核验的回答。修改正文、重新入库同样需要审批。驳回或索引失败不切换当前版。
3. 暂停 `qms`，工作台仍可查询，业务端拒绝。恢复应用并重新委托。撤回 V2 后两端均无有效依据，V1 不自动复活。撤回优先关闭正文读取，历史批次仅供授权治理，不执行不可逆清理。
4. `抽检数量是多少？` 应要求补充型号；`ZX来料抽检数量是多少？` 返回依据不足。将不同数值条款作为另一份独立有效规程发布，问答应提示冲突，不能替质检员选择。搜索可列出有权查看的候选，不代表它们都被结论引用。

## 3. 接入协议

同一业务应用必须绑定员工、操作、有效知识域；与员工实时库权限、密级、名单、有效期和发布版本求交集，拒绝优先。平台管理员只有另具库管理权才可绑定空库。应用保存、授权更新、员工权限变化后应重新验证身份。域停用只暂停对外调用，不解除审核。每个请求只查一个域，不支持空范围回退全库。

本地身份替身：用 `POST /api/v1/auth/login` 获取工作台令牌后，用它请求 `POST /api/v1/platform/delegations/qms`，正文 `{}`。服务端从已登录员工和应用成员表确定身份。只有返回的短时 `token` 可用于下面四个操作；**不能把工作台令牌发给开放接口**。这不是应用独立认证或企业 OIDC，正式上线前须由接入方另行联调可信委托链。

```http
POST /open/v1/search
Authorization: Bearer <短时委托>
Idempotency-Key: lot_001_lookup
Content-Type: application/json

{"domain":"quality","query":"AX10来料抽检数量"}

POST /open/v1/answers
Authorization: Bearer <短时委托>
Content-Type: application/json

{"domain":"quality","query":"AX10来料抽检数量是多少？"}

GET /open/v1/evidence/<上一步返回的ref>
Authorization: Bearer <短时委托>

POST /open/v1/feedback
Authorization: Bearer <短时委托>
Content-Type: application/json

{"request_id":"<成功的检索或问答调用号>","event_id":"lot_001_review","kind":"correct"}
```

- `200` 检索最多 5 条，空数组表示有权但未命中。非流式问答区分 `answered / clarify / insufficient / conflict`；仅问答没有引用。回看必须有独立 evidence 授权、当前阅读权、原操作权限、同应用同员工和同一有效修订。反馈类别 `like/dislike/correct/miss`，不接收员工自报身份、回答、原文或任意建议文本，不自动训练或修改知识。
- `401` 重新获取委托；`403` 权限、原请求归属或修订不可用；`422` 参数不合法或相同键换了请求内容；`429` 每应用每日成功调用额度已满（UTC+8 零点重置）；`503` 入口关闭、问答暂停或处理故障，不等同于未命中。错误只给调用号与规范化错误，不回显输入。操作详情以 [契约](contracts/open-v1.yaml) 为准。
- 检索、问答、回看可带 `Idempotency-Key`，按应用、员工、操作隔离；反馈按原调用号和事件号去重。相同请求重放重新判权，策略或来源变化后应重新发起。成功重放沿用原请求号，不重复计量。成功、拒绝与服务失败按请求号复核。请求体无法解析、入口关闭或数据库本身不可用时，不保证落业务台账。
- `v1` 内只做兼容变化，破坏性调整走新主版本。拟议并行迁移窗口 90 天，需接入方确认后采用。临时演示不留存；持久环境中台账只记身份、域、策略、摘要、结果与耗时等元数据，修订快照另表受控。正式保留期限、加密、脱敏、清理和审查要求待企业确认。停止接入先暂停应用，再清空授权；不删除知识与审计记录。

## 4. 工程边界与恢复

- 新表由 `init_db()` → [upgrade_platform](../knowsea-backend/app/db/platform_schema.py) 统一管理；旧表仍走原有建表、增量补列流程。新表共 10 张：域、应用、授权、委托、修订、发布事件、调用、证据、工作台消息修订、反馈去重。SQLite 增量在事务中执行，核验字段、主键和唯一约束；不接管已有非空库，不自动迁入历史文档。
- 普通服务默认 `PLATFORM_ENABLED=true`、`PLATFORM_OPEN=false`、`PLATFORM_ANSWERS=false`、`PLATFORM_QUALITY_DEMO=false`。必须启用鉴权；已有受控知识域时禁止关闭平台或鉴权绕过审核。关闭对外问答用 `PLATFORM_ANSWERS=false`，关闭全部开放操作用 `PLATFORM_OPEN=false`，重启服务使配置生效。单应用可立即停用。**启动脚本固定开启临时试点，不用于恢复持久库**。
- 恢复持久试点：停止写入并保留当前副本，使用 SQLite 备份接口和配套原件目录的同一检查点；恢复到隔离路径，不覆盖原库。保持网关与工作台隔离、关闭开放入口，核对最新员工授权、停用、撤回事件、修订指针、原件和索引，作废旧委托，再复测两端。不可证实时不放行；不能仅恢复旧数据库就重新开放。自动演练只覆盖临时 SQLite 的业务记录和索引，不等于原件灾备、异地恢复或企业 RTO/RPO。
- 实际复用 `RetrievalService.search` 和库权限过滤。本示例显式选择关键词召回及[确定性条款核验](../knowsea-backend/app/services/clauses.py)，不是训练好的制造业小模型。支持明确的“对象 + 字段 + 为 + 数字和单位/日期”格式，未支持的复杂条款保守拒答。跨库混查时需单独选择试点库。通用 RAG 域继续使用工作台检索生成，受控版本在保存答案前再次核对；普通库保留现有生成与续问。试点问答会检查当前可见资料中的同级冲突，SQLite 写事务及全域核验只适合小规模开发；没有生产吞吐承诺。
- 调用台账展示最近 24 小时、最多 200 条明细与全窗口指标，P95 使用最近秩。积压为域内排队与运行中的入库任务，降级率只对有通道测量的请求计算；本地规则的付费模型费用是 0，未计价为 null，不等于算力和人工成本为零。外部调用不创建工作台会话。

## 5. 受控盲测与决策工具

[验收工具](../knowsea-backend/scripts/pilot_gate.py) 只处理脱敏判分，不是自动判定事实正确性的模型。基线、结果与报告存放在仓库外。冻结后由质量负责人在独立受控系统保存 SHA-256 及审批记录，实际报告需核对这一外部记录，工具本身不代替签字。

```powershell
# 在 knowsea-backend 目录内运行，第一个命令打印冻结摘要；第二个按基线核对结果
.\knowsea\Scripts\python.exe scripts\pilot_gate.py D:\controlled\baseline.json
.\knowsea\Scripts\python.exe scripts\pilot_gate.py D:\controlled\baseline.json D:\controlled\run.json
# 获取两个输入的 JSON Schema
.\knowsea\Scripts\python.exe -c "from scripts.pilot_gate import Baseline,Run;import json;print(json.dumps([x.model_json_schema() for x in (Baseline,Run)],ensure_ascii=False,indent=2))"
```

基线含 `version/owner/approval/baseline_record/budget/timeout/development_series/cases`。`budget` 为单端费用上限，`timeout` 为失败计时秒数。每个场景只保存 `id/series/category`，类别 `fact/boundary/access/publication` 数量严格为 100/40/40/20，按资料系列隔离开发集。运行记录含基线摘要、运行号、修订、模型、索引、联调与恢复记录、复测日期。两个入口分别提供判分、性能、费用、通道与平衡交叉计时。事实题必须提供按期望文档去重的 Recall@5 与无依据金额标记，`passed` 由专家按条件完整且结论有依据判定。

报告输出逐端通过数、缺测、失败题号和差异。基线不匹配、重复或未知 ID 拒收；缺测、权限或发布失败、费用不明、对照不足均不得扩大试点。只有检索侧满足前置条件且问答质量或性能未通过时才建议仅检索。即使工具建议扩大，仍须业务、平台与质量负责人复核。单元测试中的合成判分只验证逻辑，不能作为真实验收结果。
