"""核心数据模型（练手版）。

对应规划文档第 6 章「关键数据对象」：
  - 表级、字段级均带中文注释，MySQL 下会写成表/列 COMMENT
  - 排序规则统一 utf8mb4_general_ci（见 base.py 建库逻辑）
  - 业务库是事实来源；向量库（Milvus/Qdrant）可由这里的文档/切片重建
"""

from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

# 所有 MySQL 表统一字符集与排序规则；其他方言会忽略这两个参数
TABLE_OPTIONS = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_general_ci",
}


class TimestampMixin:
    """通用时间戳字段（各表继承）。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), comment="创建时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), comment="更新时间"
    )


class User(TimestampMixin, Base):
    """用户：登录身份与可见范围。

    可见范围在检索阶段就下推到查询条件，越权切片不会进入候选集，
    更不会进入大模型上下文。
    """

    __tablename__ = "users"
    __table_args__ = {**TABLE_OPTIONS, "comment": "用户表：登录身份、角色与可见范围"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="用户ID")
    username: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True, comment="登录名"
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False, comment="口令散列")
    display_name: Mapped[Optional[str]] = mapped_column(String(64), comment="显示名")
    department: Mapped[Optional[str]] = mapped_column(String(64), comment="所属部门")
    role: Mapped[str] = mapped_column(String(20), default="user", comment="角色：admin管理员/user普通用户")
    kb_ids: Mapped[list] = mapped_column(JSON, default=list, comment="可见知识库ID列表；普通用户为空表示无权限")
    security_levels: Mapped[list] = mapped_column(JSON, default=list, comment="可见密级列表，如公开/内部")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否启用")


class KnowledgeBase(TimestampMixin, Base):
    """知识库：按业务域隔离的知识集合。"""
    __tablename__ = "knowledge_bases"
    __table_args__ = {**TABLE_OPTIONS, "comment": "知识库表：按业务域隔离，配置关联的检索与生成模型"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="知识库ID")
    name: Mapped[str] = mapped_column(String(128), nullable=False, comment="知识库名称")
    domain: Mapped[Optional[str]] = mapped_column(String(64), comment="业务域，如客户服务/生产制造")
    description: Mapped[Optional[str]] = mapped_column(Text, comment="知识库描述")
    status: Mapped[str] = mapped_column(String(20), default="active", comment="状态：active生效/archived归档")
    visibility: Mapped[str] = mapped_column(String(64), default="全公司", comment="可见范围")
    embedding_model: Mapped[Optional[str]] = mapped_column(String(64), comment="关联Embedding模型")
    rerank_model: Mapped[Optional[str]] = mapped_column(String(64), comment="关联重排模型")
    llm_model: Mapped[Optional[str]] = mapped_column(String(64), comment="关联大模型")
    owner: Mapped[Optional[str]] = mapped_column(String(64), comment="创建人/负责人")

    documents: Mapped[list["Document"]] = relationship(back_populates="knowledge_base")


class Document(TimestampMixin, Base):
    """文档：治理核心，含版本、有效期、状态、密级、标签。"""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("kb_id", "managed_hash", name="uq_documents_managed_hash"),
        {**TABLE_OPTIONS, "comment": "文档表：记录来源、版本、有效期、状态、密级与标签"},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="文档ID")
    kb_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id"), index=True, comment="所属知识库ID"
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="文档标题/文件名")
    source_type: Mapped[str] = mapped_column(String(32), default="upload", comment="来源类型：upload上传/connector连接器")
    source_uri: Mapped[Optional[str]] = mapped_column(String(512), comment="来源地址或原始文件路径")
    version: Mapped[str] = mapped_column(String(32), default="V1.0", comment="版本号，旧版保留可回溯")
    valid_to: Mapped[Optional[str]] = mapped_column(String(32), comment="有效期至，到期自动降权停止召回")
    status: Mapped[str] = mapped_column(String(32), default="uploaded", comment="状态：uploaded/parsed/ready/expired等")
    department: Mapped[Optional[str]] = mapped_column(String(64), comment="归属部门")
    security_level: Mapped[str] = mapped_column(String(20), default="内部", comment="密级：公开/内部/机密")
    tags: Mapped[list] = mapped_column(JSON, default=list, comment="标签列表（自动+人工），JSON数组")
    uploader: Mapped[Optional[str]] = mapped_column(String(64), comment="上传人")
    # 新上传的并发判重键；历史文档保留原 content_hash，不强行合并重复数据。
    managed_hash: Mapped[Optional[str]] = mapped_column(String(64))
    object_uri: Mapped[Optional[str]] = mapped_column(String(512))
    active_revision: Mapped[Optional[str]] = mapped_column(String(64))
    active_job_id: Mapped[Optional[str]] = mapped_column(String(64))
    origin_uri: Mapped[Optional[str]] = mapped_column(String(512), comment="连接器来源文件在源端的原始路径；上传文件为空")
    connector_id: Mapped[Optional[str]] = mapped_column(String(64), comment="同步进来的连接器ID；上传文件为空")
    content_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True, comment="文件SHA-256，用于去重")
    file_size: Mapped[int] = mapped_column(BigInteger, default=0, comment="原件字节数")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, comment="切片数量")

    knowledge_base: Mapped[KnowledgeBase] = relationship(back_populates="documents")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="document")


class Chunk(TimestampMixin, Base):
    """切片：正文存业务库；向量存向量库，通过 vector_id 关联。"""

    __tablename__ = "chunks"
    __table_args__ = {**TABLE_OPTIONS, "comment": "切片表：正文与页码/章节定位存业务库，向量存向量库"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="切片ID")
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id"), index=True, comment="所属文档ID"
    )
    kb_id: Mapped[str] = mapped_column(String(64), index=True, comment="所属知识库ID（冗余便于过滤）")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="切片正文")
    ingest_revision: Mapped[Optional[str]] = mapped_column(String(64))
    block_order: Mapped[Optional[int]] = mapped_column(Integer)
    block_type: Mapped[Optional[str]] = mapped_column(String(20))
    search_text: Mapped[Optional[str]] = mapped_column(Text)
    retrieval_note: Mapped[Optional[str]] = mapped_column(Text, comment="机器生成的检索辅助说明（如图文摘要），不改引用原文")
    image_refs: Mapped[list] = mapped_column(JSON, default=list, comment="本切片关联的图片引用，JSON数组")
    page_no: Mapped[Optional[int]] = mapped_column(Integer, comment="页码，用于溯源定位")
    section_path: Mapped[Optional[str]] = mapped_column(String(255), comment="章节路径，如 3.2 点检流程")
    tags: Mapped[list] = mapped_column(JSON, default=list, comment="切片标签，JSON数组")
    quality_score: Mapped[float] = mapped_column(Float, default=0.0, comment="质量分0-1，用于低质量筛选")
    hit_count: Mapped[int] = mapped_column(Integer, default=0, comment="历史命中次数")
    vector_status: Mapped[str] = mapped_column(String(20), default="ready", comment="向量状态：ready/pending/failed")
    vector_id: Mapped[Optional[str]] = mapped_column(String(64), comment="向量库中的实体ID")
    embedding_model: Mapped[Optional[str]] = mapped_column(String(64), comment="生成向量所用Embedding模型版本")
    edited_by: Mapped[Optional[str]] = mapped_column(String(64), comment="最近一次人工修改切片正文的人；为空表示仍是解析原文")
    edited_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="最近一次人工修改时间；文档重新入库后修改会被覆盖")

    document: Mapped[Document] = relationship(back_populates="chunks")


class IngestJob(TimestampMixin, Base):
    """处理任务：记录当前执行阶段及本次运行路径。"""

    __tablename__ = "ingest_jobs"
    execution_id: Mapped[Optional[str]] = mapped_column(String(64), comment="本次执行批次；入库时兼作切片版本")
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="执行租约到期时间 UTC")
    __table_args__ = {**TABLE_OPTIONS, "comment": "处理任务表：记录入库管线各阶段状态、耗时与失败原因"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="任务ID")
    document_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, comment="关联文档ID")
    source_type: Mapped[str] = mapped_column(
        String(32), default="upload", comment="任务来源：upload上传/connector业务系统")
    stage: Mapped[str] = mapped_column(String(32), default="queued", comment="当前阶段：queued/parsing/chunking/indexing等")
    status: Mapped[str] = mapped_column(String(20), default="queued", comment="状态：queued/running/success/failed")
    stage_history: Mapped[Optional[list[dict[str, str | int]]]] = mapped_column(JSON, comment="本次执行经过的阶段")
    run_logs: Mapped[Optional[list[dict[str, str | int]]]] = mapped_column(JSON, comment="本次运行的精简执行日志")
    attempt: Mapped[int] = mapped_column(Integer, default=0, comment="已重试次数")
    error_code: Mapped[Optional[str]] = mapped_column(String(64), comment="失败错误码")
    error_message: Mapped[Optional[str]] = mapped_column(Text, comment="可安全展示的失败原因")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, comment="耗时（毫秒）")
    operator: Mapped[Optional[str]] = mapped_column(String(64), comment="触发人/操作人")


class ChatSession(TimestampMixin, Base):
    """会话：一次问答对话的容器。"""

    __tablename__ = "chat_sessions"
    __table_args__ = {**TABLE_OPTIONS, "comment": "会话表：一次对话的容器，记录标题、用户与绑定知识库"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="会话ID")
    title: Mapped[str] = mapped_column(String(255), default="新会话", comment="会话标题，通常取首个问题")
    user: Mapped[str] = mapped_column(String(64), default="admin", comment="提问用户")
    kb_id: Mapped[Optional[str]] = mapped_column(String(64), comment="路由知识库ID，空表示自动路由")

    last_turn: Mapped[int] = mapped_column(Integer, default=0, comment="原子分配会话轮次")
    messages: Mapped[list["ChatMessage"]] = relationship(back_populates="session")


class DeletedSession(TimestampMixin, Base):
    """隐藏已删除会话，保留复核和统计依赖的原始消息。"""
    __tablename__ = "deleted_sessions"
    __table_args__ = TABLE_OPTIONS
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id"), primary_key=True)


class Favorite(TimestampMixin, Base):
    __tablename__ = "chat_favorites"
    __table_args__ = TABLE_OPTIONS
    username: Mapped[str] = mapped_column(String(64), primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("chat_messages.id"), primary_key=True)


class ChatMessage(TimestampMixin, Base):
    """消息：用户提问与助手回答，含溯源引用与性能记录。"""

    __tablename__ = "chat_messages"
    __table_args__ = {**TABLE_OPTIONS, "comment": "问答消息表：用户问题与助手回答，含引用、token、时延与反馈"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="消息ID")
    session_id: Mapped[str] = mapped_column(
        ForeignKey("chat_sessions.id"), index=True, comment="所属会话ID"
    )
    turn_no: Mapped[Optional[int]] = mapped_column(Integer, comment="同一轮问答共用序号；历史记录为空")
    kb_id: Mapped[Optional[str]] = mapped_column(String(64), comment="本轮问答选择的知识库")
    role: Mapped[str] = mapped_column(String(16), comment="角色：user用户/assistant助手")
    content: Mapped[str] = mapped_column(Text, comment="消息正文")
    citations: Mapped[list] = mapped_column(JSON, default=list, comment="溯源引用数组：文档名/页码/切片/分数")
    model: Mapped[Optional[str]] = mapped_column(String(128), comment="调用的大模型名称")
    token: Mapped[int] = mapped_column(Integer, default=0, comment="消耗token数")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, comment="响应时延（毫秒）")
    confidence: Mapped[float] = mapped_column(Float, default=0.0, comment="接地置信度，低于阈值触发拒答")
    trace: Mapped[list] = mapped_column(JSON, default=list, comment="本次问答的真实执行轨迹")
    refuse_reason: Mapped[Optional[str]] = mapped_column(String(64), comment="拒答原因")
    feedback: Mapped[Optional[str]] = mapped_column(String(20), comment="用户反馈：like赞/dislike踩等")

    session: Mapped[ChatSession] = relationship(back_populates="messages")


class Feedback(TimestampMixin, Base):
    """反馈：只记录线索，不直接修改正式知识或索引。"""

    __tablename__ = "feedbacks"
    __table_args__ = {**TABLE_OPTIONS, "comment": "反馈表：赞踩/纠错/未命中等线索，进入人工复核队列"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="反馈ID")
    source: Mapped[str] = mapped_column(String(32), default="chat", comment="来源：chat对话/workflow业务嵌入/api")
    question: Mapped[str] = mapped_column(Text, comment="原始问题")
    message_id: Mapped[Optional[str]] = mapped_column(String(64), comment="原始助手消息 ID")
    correction: Mapped[Optional[str]] = mapped_column(Text, comment="用户建议的纠正内容，非标准答案")
    answer: Mapped[Optional[str]] = mapped_column(Text, comment="原答案，便于复核对照")
    citations: Mapped[list] = mapped_column(JSON, default=list, comment="原答案的溯源引用，JSON数组")
    feedback_type: Mapped[str] = mapped_column(String(32), comment="反馈类型：like/dislike/correct/miss")
    issue_type: Mapped[Optional[str]] = mapped_column(String(64), comment="问题分类：缺资料/资料过期/切片差等")
    priority: Mapped[str] = mapped_column(String(16), default="中", comment="优先级：高/中/低")
    status: Mapped[str] = mapped_column(String(32), default="pending", comment="状态：pending/processing/backflowed/ignored")
    kb_id: Mapped[Optional[str]] = mapped_column(String(64), comment="关联知识库ID，便于定位")
    handler: Mapped[Optional[str]] = mapped_column(String(64), comment="处理人")
    resolution: Mapped[Optional[str]] = mapped_column(String(1000), comment="处理说明：人工判定结论与执行的动作")
    backflow_target: Mapped[Optional[str]] = mapped_column(String(32), comment="回流去向：evalset评测集/document重新入库/manual线下处理")
    eval_case_id: Mapped[Optional[str]] = mapped_column(String(64), comment="转为评测用例时生成的用例ID")
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="最近一次处理完成时间")


class EvaluationSet(TimestampMixin, Base):
    """评测集：黄金问答对的版本化集合。"""

    __tablename__ = "evaluation_sets"
    __table_args__ = {**TABLE_OPTIONS, "comment": "评测集表：黄金问答对集合，版本留存支持回归对比"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="评测集ID")
    name: Mapped[str] = mapped_column(String(128), comment="评测集名称")
    version: Mapped[str] = mapped_column(String(20), default="V1.0", comment="版本号")
    kb_ids: Mapped[list] = mapped_column(JSON, default=list, comment="覆盖的知识库ID列表，JSON数组")
    owner: Mapped[Optional[str]] = mapped_column(String(64), comment="维护人")
    status: Mapped[str] = mapped_column(String(20), default="active", comment="状态：active生效/draft草稿")


class EvaluationCase(TimestampMixin, Base):
    """评测用例：单条标准问答对。"""

    __tablename__ = "evaluation_cases"
    __table_args__ = {**TABLE_OPTIONS, "comment": "评测用例表：单条问题、期望答案与期望命中范围"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="用例ID")
    set_id: Mapped[str] = mapped_column(String(64), index=True, comment="所属评测集ID")
    question: Mapped[str] = mapped_column(Text, comment="测试问题")
    expected_answer: Mapped[Optional[str]] = mapped_column(Text, comment="期望答案摘要")
    expected_docs: Mapped[list] = mapped_column(JSON, default=list, comment="期望命中的文档/切片ID，JSON数组")
    tags: Mapped[list] = mapped_column(JSON, default=list, comment="问题标签，JSON数组")
    should_refuse: Mapped[int] = mapped_column(Integer, default=0, comment="是否应拒答：1是（无依据边界题）")


class EvaluationRun(TimestampMixin, Base):
    """评测运行：一次评测的配置快照与指标结果。"""

    __tablename__ = "evaluation_runs"
    __table_args__ = {**TABLE_OPTIONS, "comment": "评测运行表：记录配置快照与Recall/MRR/接地率等指标"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="运行ID")
    set_id: Mapped[str] = mapped_column(String(64), index=True, comment="使用的评测集ID")
    config_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, comment="检索/模型配置快照，JSON对象")
    recall_at_5: Mapped[float] = mapped_column(Float, default=0.0, comment="Recall@5 召回率")
    mrr: Mapped[float] = mapped_column(Float, default=0.0, comment="MRR 平均倒数排名")
    groundedness: Mapped[float] = mapped_column(Float, default=0.0, comment="答案接地率，防幻觉指标")
    hit_rate: Mapped[float] = mapped_column(Float, default=0.0, comment="命中率：至少召回一条期望文档的用例占比")
    answer_relevancy: Mapped[float] = mapped_column(Float, default=0.0, comment="答案相关性：是否切题")
    context_precision: Mapped[float] = mapped_column(Float, default=0.0, comment="上下文精确率：召回内容是否干净")
    context_recall: Mapped[float] = mapped_column(Float, default=0.0, comment="上下文召回率：证据是否覆盖期望答案")
    refusal_accuracy: Mapped[float] = mapped_column(Float, default=0.0, comment="边界题拒答准确率")
    case_count: Mapped[int] = mapped_column(Integer, default=0, comment="参与评测的用例数")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, comment="评测总耗时")
    details: Mapped[list] = mapped_column(JSON, default=list, comment="逐用例明细，JSON数组")
    status: Mapped[str] = mapped_column(String(20), default="completed", comment="状态：queued/running/completed/failed")
    requested_by: Mapped[Optional[str]] = mapped_column(String(64), comment="提交评测的用户ID")
    completed_cases: Mapped[Optional[int]] = mapped_column(Integer, comment="已评测的题目数")
    error_message: Mapped[Optional[str]] = mapped_column(String(255), comment="可向客户端展示的失败原因")
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="后台任务租约失效时间（UTC）")


class Connector(TimestampMixin, Base):
    """数据连接器：从一个外部来源把文件同步进知识库。"""

    __tablename__ = "connectors"
    __table_args__ = {**TABLE_OPTIONS, "comment": "连接器表：外部数据来源及其同步配置"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="连接器ID")
    name: Mapped[str] = mapped_column(String(128), comment="连接器名称")
    kind: Mapped[str] = mapped_column(String(32), default="local_dir", comment="类型：local_dir本地目录")
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id"), comment="同步到哪个知识库")
    path: Mapped[str] = mapped_column(String(512), comment="来源路径或地址")
    recursive: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否包含子目录")
    status: Mapped[str] = mapped_column(String(20), default="active", comment="状态：active启用/paused停用")
    security_level: Mapped[str] = mapped_column(String(20), default="内部", comment="同步进来的文档密级")
    department: Mapped[Optional[str]] = mapped_column(String(64), comment="同步进来的文档归属部门")
    tags: Mapped[list] = mapped_column(JSON, default=list, comment="同步进来的文档标签")
    cron: Mapped[Optional[str]] = mapped_column(String(128))
    interval_minutes: Mapped[Optional[int]] = mapped_column(Integer, default=0, comment="同步间隔，0 关闭")
    next_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="下次定时同步 UTC")
    scheduled_by: Mapped[Optional[str]] = mapped_column(String(64), comment="定时配置人的用户 ID")
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="上次同步开始时间")
    last_sync_status: Mapped[Optional[str]] = mapped_column(String(20), comment="上次同步结果：success/failed")
    created_by: Mapped[Optional[str]] = mapped_column(String(64), comment="创建人")


class UploadVersion(Base):
    """单独记录上传版本关系，旧库中的独立文档无需回填。"""
    __tablename__ = "upload_versions"
    __table_args__ = (UniqueConstraint("series_id", "label"), TABLE_OPTIONS)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    series_id: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(32))


class UploadHead(Base):
    __tablename__ = "upload_heads"
    __table_args__ = TABLE_OPTIONS
    series_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(64))


class ConnectorSource(Base):
    """每个库内来源路径，记录最近一次同步选中的版本；旧版可继续服务到发布成功。"""

    __tablename__ = "connector_sources"
    __table_args__ = TABLE_OPTIONS

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="知识库与来源路径的 SHA-256")
    target_id: Mapped[str] = mapped_column(String(64), comment="本次同步确认的文档 ID")


class SyncRun(TimestampMixin, Base):
    """一次同步的执行记录。"""

    __tablename__ = "sync_runs"
    trigger_type: Mapped[Optional[str]] = mapped_column(String(16), default="manual")
    execution_id: Mapped[Optional[str]] = mapped_column(String(64), comment="本次执行批次；入库时兼作切片版本")
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="执行租约到期时间 UTC")
    __table_args__ = {**TABLE_OPTIONS, "comment": "同步记录表：每次同步扫描到的文件及处理结果"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="同步ID")
    connector_id: Mapped[str] = mapped_column(ForeignKey("connectors.id"), index=True, comment="连接器ID")
    status: Mapped[str] = mapped_column(String(20), default="running", comment="状态：running/success/failed")
    scanned: Mapped[int] = mapped_column(Integer, default=0, comment="扫描到的文件数")
    created: Mapped[int] = mapped_column(Integer, default=0, comment="新增入库的文档数")
    updated: Mapped[int] = mapped_column(Integer, default=0, comment="内容变化后重新入库的文档数")
    unchanged: Mapped[int] = mapped_column(Integer, default=0, comment="内容未变的文档数")
    duplicates: Mapped[int] = mapped_column(Integer, default=0, comment="与库内已有文件内容相同的数量")
    rejected: Mapped[int] = mapped_column(Integer, default=0, comment="格式或大小不符合要求的文件数")
    message: Mapped[Optional[str]] = mapped_column(Text, comment="失败原因或摘要")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, comment="耗时（毫秒）")


class RetrievalConfig(TimestampMixin, Base):
    """按知识库保存的检索策略；未配置时用档位默认值。"""

    __tablename__ = "retrieval_configs"
    __table_args__ = (
        UniqueConstraint("kb_id", name="uq_retrieval_configs_kb"),
        {**TABLE_OPTIONS, "comment": "检索策略表：按知识库保存检索深度与参数"},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="配置ID")
    kb_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="知识库ID")
    depth: Mapped[str] = mapped_column(String(16), default="standard", comment="检索档位：fast/standard/deep")
    top_k: Mapped[int] = mapped_column(Integer, default=0, comment="覆盖返回条数，0 表示用档位默认")
    recall_depth: Mapped[int] = mapped_column(Integer, default=0, comment="覆盖召回深度，0 表示用档位默认")
    rerank_enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否启用重排")
    threshold: Mapped[float] = mapped_column(Float, default=0.0, comment="稠密分阈值")
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), comment="最近修改人")


class ModelProvider(TimestampMixin, Base):
    """模型提供方：一个可访问的端点（远程 API 或本地推理服务）。"""

    __tablename__ = "model_providers"
    __table_args__ = {**TABLE_OPTIONS, "comment": "模型提供方表：远程API或本地推理端点"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="提供方ID")
    name: Mapped[str] = mapped_column(String(64), nullable=False, comment="显示名称")
    kind: Mapped[str] = mapped_column(String(16), default="remote", comment="类型：remote远程/local本地")
    base_url: Mapped[str] = mapped_column(String(255), nullable=False, comment="OpenAI兼容接口根地址")
    api_key_env: Mapped[Optional[str]] = mapped_column(String(64), comment="密钥所在环境变量名")
    api_key_cipher: Mapped[Optional[str]] = mapped_column(Text, comment="加密后的密钥，仅在页面填写时使用")
    timeout: Mapped[int] = mapped_column(Integer, default=60, comment="请求超时秒数")
    status: Mapped[str] = mapped_column(String(20), default="active", comment="状态：active启用/disabled停用")
    remark: Mapped[Optional[str]] = mapped_column(String(255), comment="备注")


class ModelInstance(TimestampMixin, Base):
    """模型实例：某个提供方下的具体模型。"""

    __tablename__ = "model_instances"
    __table_args__ = {**TABLE_OPTIONS, "comment": "模型实例表：提供方下的具体模型"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="实例ID")
    provider_id: Mapped[str] = mapped_column(
        ForeignKey("model_providers.id"), index=True, comment="所属提供方ID"
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False, comment="显示名称")
    model_id: Mapped[str] = mapped_column(String(128), nullable=False, comment="接口使用的模型标识")
    capability: Mapped[str] = mapped_column(String(16), default="llm", comment="能力：llm/embedding/rerank")
    max_tokens: Mapped[int] = mapped_column(Integer, default=1200, comment="单次生成上限")
    temperature: Mapped[float] = mapped_column(Float, default=0.1, comment="采样温度")
    extra_params: Mapped[dict] = mapped_column(JSON, default=dict, comment="附加请求参数，如关闭思考模式")
    status: Mapped[str] = mapped_column(String(20), default="active", comment="状态：active启用/disabled停用")
    remark: Mapped[Optional[str]] = mapped_column(String(255), comment="备注")


class ModelRoute(TimestampMixin, Base):
    """场景路由：某个业务场景用哪个实例，失败时降级到哪个。"""

    __tablename__ = "model_routes"
    __table_args__ = (
        UniqueConstraint("scene", name="uq_model_routes_scene"),
        {**TABLE_OPTIONS, "comment": "场景路由表：场景与模型实例的对应关系及降级"},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="路由ID")
    scene: Mapped[str] = mapped_column(String(32), nullable=False, comment="场景标识")
    instance_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("model_instances.id"), comment="主用实例ID，为空表示回落全局配置"
    )
    fallback_instance_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("model_instances.id"), comment="降级实例ID"
    )
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), comment="最近修改人")


class ModelChangeLog(TimestampMixin, Base):
    """模型变更记录：谁在什么时候把哪个场景切到了哪个模型。"""

    __tablename__ = "model_change_logs"
    __table_args__ = {**TABLE_OPTIONS, "comment": "模型变更记录表：模型与路由的变更审计"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="记录ID")
    scene: Mapped[Optional[str]] = mapped_column(String(32), comment="场景标识，实例改动时为空")
    action: Mapped[str] = mapped_column(String(32), comment="动作：create/update/delete/route/test")
    target: Mapped[str] = mapped_column(String(64), comment="变更对象：provider/instance/route")
    detail: Mapped[dict] = mapped_column(JSON, default=dict, comment="变更前后摘要，JSON对象")
    operator: Mapped[Optional[str]] = mapped_column(String(64), comment="操作人")

# 权限表独立于原业务表，升级无需重写已有文档、向量或登录名。
class DirectoryNode(TimestampMixin, Base):
    __tablename__ = 'directory_nodes'
    __table_args__ = (UniqueConstraint('kind', 'code'), TABLE_OPTIONS)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # org / group
    name: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(64))
    parent_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    manager_id: Mapped[Optional[str]] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    valid_to: Mapped[Optional[str]] = mapped_column(String(10))


class MemberProfile(TimestampMixin, Base):
    __tablename__ = 'member_profiles'
    __table_args__ = TABLE_OPTIONS
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), default='default')
    position: Mapped[Optional[str]] = mapped_column(String(80))
    employee_no: Mapped[Optional[str]] = mapped_column(String(64))
    email: Mapped[Optional[str]] = mapped_column(String(160))
    valid_to: Mapped[Optional[str]] = mapped_column(String(10))
    revision: Mapped[int] = mapped_column(Integer, default=1)


class Membership(Base):
    __tablename__ = 'memberships'
    __table_args__ = TABLE_OPTIONS
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    node_id: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    main: Mapped[bool] = mapped_column(Boolean, default=False)


class AccessRole(TimestampMixin, Base):
    __tablename__ = 'access_roles'
    __table_args__ = TABLE_OPTIONS
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)


class RoleBinding(Base):
    __tablename__ = 'role_bindings'
    __table_args__ = TABLE_OPTIONS
    principal: Mapped[str] = mapped_column(String(90), primary_key=True)
    role_id: Mapped[str] = mapped_column(String(64), primary_key=True)


class ResourceGrant(TimestampMixin, Base):
    __tablename__ = 'resource_grants'
    __table_args__ = (UniqueConstraint('kb_id', 'principal'), TABLE_OPTIONS)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kb_id: Mapped[str] = mapped_column(String(64), index=True)
    principal: Mapped[str] = mapped_column(String(90), index=True)
    tier: Mapped[str] = mapped_column(String(12))
    valid_to: Mapped[Optional[str]] = mapped_column(String(10))


class DocumentPolicy(TimestampMixin, Base):
    __tablename__ = 'document_policies'
    __table_args__ = TABLE_OPTIONS
    document_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # 存在策略行即受限，即便名单为空也绝不能退回继承模式。
    principals: Mapped[list] = mapped_column(JSON)


class MessageOrigin(Base):
    __tablename__ = 'message_origins'
    __table_args__ = TABLE_OPTIONS
    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    document_ids: Mapped[list] = mapped_column(JSON)


class AccessEvent(TimestampMixin, Base):
    __tablename__ = 'access_events'
    __table_args__ = TABLE_OPTIONS
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str] = mapped_column(String(160))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)

class TaskAuthority(Base):
    """同步任务与入库任务共享的提交身份；重试替换旧身份，恢复任务保留原身份。"""
    __tablename__ = 'task_authorities'
    __table_args__ = TABLE_OPTIONS
    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))


class ModelTuning(TimestampMixin, Base):
    """在线调整推理批次和重排策略，不替换底层权重和已有索引。"""
    __tablename__ = "model_tuning"
    __table_args__ = TABLE_OPTIONS
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    batch_size: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str] = mapped_column(String(64))


class AlertRule(TimestampMixin, Base):
    __tablename__ = "alert_rules"
    __table_args__ = TABLE_OPTIONS
    metric: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    threshold: Mapped[int] = mapped_column(Integer)
    last_value: Mapped[Optional[float]] = mapped_column(Float)
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    incident_id: Mapped[Optional[str]] = mapped_column(String(64))


class AlertIncident(Base):
    __tablename__ = "alert_incidents"
    __table_args__ = TABLE_OPTIONS
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    metric: Mapped[str] = mapped_column(String(32), index=True)
    threshold: Mapped[int] = mapped_column(Integer)
    opened_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    peak: Mapped[float] = mapped_column(Float)
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    acknowledged_by: Mapped[Optional[str]] = mapped_column(String(64))
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    close_reason: Mapped[Optional[str]] = mapped_column(String(20))


class TokenRate(TimestampMixin, Base):
    __tablename__ = 'token_rates'
    __table_args__ = TABLE_OPTIONS
    model: Mapped[str] = mapped_column(String(128), primary_key=True)
    input_price: Mapped[Decimal] = mapped_column(Numeric(16, 6))
    output_price: Mapped[Decimal] = mapped_column(Numeric(16, 6))


class AnswerUsage(Base):
    """与助手消息同事务存储当时的组织归属与计价快照。"""
    __tablename__ = 'answer_usage'
    __table_args__ = TABLE_OPTIONS
    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    department: Mapped[Optional[str]] = mapped_column(String(128))
    input_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    output_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    input_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(16, 6))
    output_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(16, 6))
    cost: Mapped[Optional[Decimal]] = mapped_column(Numeric(26, 12))


class RetrievalProfile(TimestampMixin, Base):
    __tablename__ = 'retrieval_profiles'
    __table_args__ = TABLE_OPTIONS
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(80))
    folder: Mapped[str] = mapped_column(String(120))
    dimension: Mapped[Optional[int]] = mapped_column(Integer)


class RetrievalBinding(Base):
    """同一行同时绑定向量空间和物理集合；所有写入路径在提交前核对。"""
    __tablename__ = 'retrieval_bindings'
    __table_args__ = TABLE_OPTIONS
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    profile: Mapped[str] = mapped_column(String(64), default='default')
    collection: Mapped[Optional[str]] = mapped_column(String(255))
    revision: Mapped[int] = mapped_column(Integer, default=0)


class IndexRun(TimestampMixin, Base):
    __tablename__ = 'index_runs'
    __table_args__ = TABLE_OPTIONS
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    collection: Mapped[str] = mapped_column(String(255), unique=True)
    profile: Mapped[str] = mapped_column(String(64))
    requested_by: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    execution_id: Mapped[str] = mapped_column(String(64))
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    total: Mapped[int] = mapped_column(Integer, default=0)
    written: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[Optional[str]] = mapped_column(String(200))


class AlertDelivery(Base):
    __tablename__ = 'alert_deliveries'
    __table_args__ = TABLE_OPTIONS
    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    incident_id: Mapped[str] = mapped_column(String(64), index=True)
    phase: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default='pending')
    due_at: Mapped[datetime] = mapped_column(DateTime, index=True)
