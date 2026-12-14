"""演示种子数据：让 API 一启动就有东西可查，方便前端联调和学习。"""

from sqlalchemy.orm import Session

from app.db.models import (
    ChatMessage,
    ChatSession,
    Chunk,
    Document,
    EvaluationCase,
    EvaluationRun,
    EvaluationSet,
    Feedback,
    IngestJob,
    KnowledgeBase,
)


def seed_all(db: Session) -> None:
    if db.query(KnowledgeBase).count() > 0:
        return  # 幂等：已有数据就不重复插入

    kbs = [
        KnowledgeBase(
            id="kb-customer-faq", name="客服 FAQ 库", domain="客户服务",
            description="客服高频问题、工单处理 SOP 与售后政策", status="active",
            visibility="全公司", embedding_model="bge-m3",
            rerank_model="bge-reranker-v2-m3", llm_model="qwen-plus", owner="李娜",
        ),
        KnowledgeBase(
            id="kb-equipment", name="工装设备库", domain="生产制造",
            description="设备点检、维护记录与故障排查指南", status="active",
            visibility="生产部", embedding_model="bge-m3",
            rerank_model="bge-reranker-v2-m3", llm_model="qwen2.5-14b", owner="张伟",
        ),
        KnowledgeBase(
            id="kb-policy", name="制度规范库", domain="行政合规",
            description="差旅、报销、质量与安全制度", status="active",
            visibility="全公司", embedding_model="text-embedding-v3",
            rerank_model="bge-reranker-v2-m3", llm_model="deepseek-v3", owner="李娜",
        ),
    ]
    db.add_all(kbs)

    docs = [
        Document(id="doc-sop", kb_id="kb-customer-faq", title="工单处理 SOP.md",
                 version="V1.8", status="ready", department="客服部", tags=["工单", "升级"],
                 uploader="系统", content_hash="a1b2c3d4", chunk_count=2),
        Document(id="doc-sales", kb_id="kb-customer-faq", title="售后服务政策.md",
                 version="V2.1", status="ready", department="客服部", tags=["退款", "质保"],
                 uploader="李娜", content_hash="e5f6a7b8", chunk_count=1),
        Document(id="doc-checklist", kb_id="kb-equipment", title="设备点检表 V3.2.pdf",
                 version="V3.2", valid_to="2027-12-31", status="ready", department="生产部",
                 tags=["点检", "设备"], uploader="张伟", content_hash="c21d9f3a", chunk_count=2),
        Document(id="doc-fault", kb_id="kb-equipment", title="设备故障排查指南.pdf",
                 version="V1.4", status="ready", department="生产部", tags=["设备", "报警"],
                 uploader="张伟", content_hash="f02ab77e", chunk_count=1),
        Document(id="doc-travel", kb_id="kb-policy", title="差旅管理制度 V2.1.docx",
                 version="V2.1", valid_to="2027-06-30", status="ready", department="财务部",
                 tags=["差旅", "报销"], uploader="李娜", content_hash="c21aa10d", chunk_count=2),
    ]
    db.add_all(docs)

    chunks = [
        Chunk(id="chunk-sop-1", document_id="doc-sop", kb_id="kb-customer-faq",
              content="工单超时 30 分钟未响应自动升级至组长，60 分钟升级至主管；紧急工单立即通知值班经理。",
              section_path="第 4 章 升级规则", quality_score=0.94, hit_count=302, vector_id="v-sop-1"),
        Chunk(id="chunk-sop-2", document_id="doc-sop", kb_id="kb-customer-faq",
              content="客服应在响应前先查看历史工单，避免重复询问用户已提供的信息。",
              section_path="第 3 章 响应规范", quality_score=0.81, hit_count=118, vector_id="v-sop-2"),
        Chunk(id="chunk-sales-1", document_id="doc-sales", kb_id="kb-customer-faq",
              content="主机质保 24 个月，配件质保 12 个月；退款原路退回，3-7 个工作日到账。",
              section_path="第 2 章 质保与退款", quality_score=0.90, hit_count=96, vector_id="v-sales-1"),
        Chunk(id="chunk-check-1", document_id="doc-checklist", kb_id="kb-equipment",
              content="设备点检按日检、周检、月检三级执行，日检由操作工在班前完成，记录须在系统中留痕。",
              page_no=12, section_path="3.2 点检流程", quality_score=0.92, hit_count=186, vector_id="v-check-1"),
        Chunk(id="chunk-check-2", document_id="doc-checklist", kb_id="kb-equipment",
              content="发现异常立即上报班组长并挂起设备，禁止带故障运行。",
              page_no=13, section_path="3.3 异常处理", quality_score=0.88, hit_count=142, vector_id="v-check-2"),
        Chunk(id="chunk-fault-1", document_id="doc-fault", kb_id="kb-equipment",
              content="E027 报警通常与安全门限位开关有关，需检查门磁与接线端子。",
              page_no=28, section_path="报警代码", quality_score=0.86, hit_count=4, vector_id="v-fault-1"),
        Chunk(id="chunk-travel-1", document_id="doc-travel", kb_id="kb-policy",
              content="差旅住宿标准：一线城市每晚不超过 500 元，其他城市 350 元。",
              page_no=5, section_path="4.1 住宿", quality_score=0.95, hit_count=231, vector_id="v-travel-1"),
        Chunk(id="chunk-travel-2", document_id="doc-travel", kb_id="kb-policy",
              content="超过标准部分需提供书面说明并经部门负责人审批后方可报销。",
              page_no=5, section_path="4.2 超标处理", quality_score=0.90, hit_count=118, vector_id="v-travel-2"),
    ]
    db.add_all(chunks)

    db.add_all([
        IngestJob(id="job-1", document_id="doc-checklist", stage="indexing", status="success",
                  attempt=0, duration_ms=125000, operator="系统"),
        IngestJob(id="job-2", document_id="doc-travel", stage="chunking", status="failed",
                  attempt=2, error_code="PARSER_SECTION_EMPTY",
                  error_message="章节标题层级异常，第 7 章解析为空", operator="李娜"),
    ])

    session = ChatSession(id="sess-demo", title="工单升级规则咨询", kb_id="kb-customer-faq", user="admin")
    db.add(session)
    db.add_all([
        ChatMessage(id="msg-1", session_id="sess-demo", role="user", content="工单超时如何升级处理？"),
        ChatMessage(
            id="msg-2", session_id="sess-demo", role="assistant",
            content="工单超时 30 分钟未响应升级至组长，60 分钟升级至主管。",
            citations=[{"chunk_id": "chunk-sop-1", "doc": "工单处理 SOP.md", "loc": "第 4 章", "score": 0.91}],
            model="qwen-plus", token=726, latency_ms=1200, confidence=0.91, feedback="like",
        ),
    ])

    db.add_all([
        Feedback(id="fb-1", source="chat", question="产线 A 设备报警代码 E027",
                 feedback_type="miss", issue_type="缺资料", priority="高", status="pending",
                 kb_id="kb-equipment"),
        Feedback(id="fb-2", source="chat", question="差旅报销标准应该是 500 不是 300",
                 feedback_type="correct", issue_type="资料过期", priority="高", status="processing",
                 kb_id="kb-policy", handler="李娜"),
    ])

    eval_set = EvaluationSet(id="evalset-1", name="客服高频问题黄金集", version="V3.2",
                             kb_ids=["kb-customer-faq"], owner="李娜")
    db.add(eval_set)
    db.add_all([
        EvaluationCase(id="case-1", set_id="evalset-1", question="工单超时如何升级处理？",
                       expected_answer="30 分钟升级组长，60 分钟升级主管",
                       expected_docs=["doc-sop"], tags=["工单", "升级"]),
        EvaluationCase(id="case-2", set_id="evalset-1", question="今年年假天数是多少？",
                       expected_answer="知识库无依据，应拒答", expected_docs=[],
                       tags=["年假", "边界"], should_refuse=1),
    ])
    db.add(EvaluationRun(id="run-1", set_id="evalset-1",
                         config_snapshot={"embedding": "bge-m3", "retrieval": "hybrid", "rerank": True},
                         recall_at_5=0.924, mrr=0.846, groundedness=0.924))

    db.commit()


def seed_users(db: Session) -> None:
    """幂等创建演示账号。

    admin 迁移为超级管理员但无默认知识授权；operator 只可见客服 FAQ 库与公开/内部密级。
    口令仅用于本地演示，生产环境必须改掉。
    """
    from sqlalchemy import select

    from app.core.auth import hash_password
    from app.db.models import User

    accounts = [
        dict(username="admin", password="admin", display_name="系统管理员",
             department="信息技术部", role="admin", kb_ids=[], security_levels=[]),
        dict(username="operator", password="operator123", display_name="客服专员",
             department="客服部", role="user", kb_ids=["kb-customer-faq"],
             security_levels=["公开", "内部"]),
    ]
    for account in accounts:
        exists = db.scalar(select(User).where(User.username == account["username"]))
        if exists:
            continue
        db.add(User(
            id=f"usr-{account['username']}",
            username=account["username"],
            password_hash=hash_password(account["password"]),
            display_name=account["display_name"],
            department=account["department"],
            role=account["role"],
            kb_ids=account["kb_ids"],
            security_levels=account["security_levels"],
            is_active=True,
        ))
    db.commit()


def seed_models(db: Session) -> None:
    """把 .env 里现有的远程模型幂等写入注册表，保证升级后行为不变。

    只在注册表为空时写入；已存在任何提供方或路由时不改动，
    避免覆盖用户在模型管理页做过的配置。
    """
    from sqlalchemy import select

    from app.core.config import settings
    from app.db.models import ModelInstance, ModelProvider, ModelRoute
    from app.lm import registry

    if not settings.openai_base_url:
        return
    if db.scalar(select(ModelProvider)) or db.scalar(select(ModelRoute)):
        return

    provider = ModelProvider(
        id="mp-env", name="环境变量默认端点", kind="remote",
        base_url=settings.openai_base_url.rstrip("/"),
        api_key_env="OPENAI_API_KEY", timeout=settings.llm_timeout,
        status="active", remark="由 .env 自动导入",
    )
    db.add(provider)
    # 模型表之间没有定义 ORM 关系，单元工作区不知道插入顺序，必须手动落库父表
    db.flush()

    models = {
        "chat": settings.default_llm_model,
        "query_understanding": settings.query_understanding_model or settings.llm_default_model,
        "context_enrichment": settings.context_enrichment_model or settings.llm_default_model,
        "judge": settings.llm_default_model,
    }
    created: dict[str, ModelInstance] = {}
    for scene, model_id in models.items():
        if model_id in created:
            continue
        instance = ModelInstance(
            id=f"mi-env-{model_id}", provider_id=provider.id, name=f"{model_id}（环境变量）",
            model_id=model_id, capability="llm", max_tokens=settings.llm_max_tokens,
            temperature=settings.llm_default_temperature, status="active",
        )
        created[model_id] = instance
        db.add(instance)
    db.flush()

    for scene, model_id in models.items():
        db.add(ModelRoute(id=f"mroute-env-{scene}", scene=scene,
                          instance_id=created[model_id].id, updated_by="system"))
    db.commit()
    registry.invalidate()