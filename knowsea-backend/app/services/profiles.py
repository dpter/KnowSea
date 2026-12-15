"""本地检索模型档案。模型目录只来自部署方预置目录，不接受任意下载地址。"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.db.models import RetrievalBinding, RetrievalProfile


@dataclass(frozen=True)
class Profile:
    kind: str
    id: str
    name: str
    folder: str
    dimension: int | None
    collection: str = ''


def path_for(folder):
    if not settings.retrieval_models_root:
        raise BadRequestError('请先配置 RETRIEVAL_MODELS_ROOT 并放入本地模型')
    root = Path(settings.retrieval_models_root).resolve()
    path = (root / folder).resolve()
    if path.parent != root or not path.is_dir() or not (path / 'config.json').is_file():
        raise BadRequestError('模型须为预置根目录下包含 config.json 的子目录')
    return str(path)


def ensure_bindings(db):
    for kind in ('embedding', 'rerank'):
        if not db.get(RetrievalBinding, kind):
            try:
                with db.begin_nested():
                    db.add(RetrievalBinding(kind=kind))
            except IntegrityError:
                if not db.get(RetrievalBinding, kind, with_for_update=True):
                    raise


def lock_binding(db, kind='embedding'):
    if db.get_bind().dialect.name == 'sqlite':
        db.execute(update(RetrievalBinding).where(RetrievalBinding.kind == kind).values(revision=RetrievalBinding.revision))
    return db.get(RetrievalBinding, kind, populate_existing=True, with_for_update=True)


def active(db, kind='embedding', ident=None, *, locked=None):
    # 已加锁的切换流程使用当前读，避免在 MySQL REPEATABLE READ 下读回授权时的旧快照。
    row = locked if locked is not None else db.get(RetrievalBinding, kind, populate_existing=True)
    ident = ident or (row.profile if row else 'default')
    collection = (row.collection if row else None) or settings.milvus_collection
    if ident == 'default':
        name = (settings.bge_m3_path or settings.bge_m3 or 'BAAI/bge-m3') if kind == 'embedding' else (
            settings.bge_reranker_large or 'BAAI/bge-reranker-v2-m3')
        return Profile(kind, ident, name.replace('\\', '/').rstrip('/').split('/')[-1], '',
                       settings.embedding_dim if kind == 'embedding' else None, collection)
    item = (db.get(RetrievalProfile, ident, populate_existing=True, with_for_update=True)
            if locked is not None else db.get(RetrievalProfile, ident))
    if not item or item.kind != kind or item.id != ident:
        raise NotFoundError('profile', ident)
    return Profile(kind, item.id, item.name, item.folder, item.dimension, collection)


def note_write(db, profile=None):
    if settings.vector_store != 'milvus':
        return
    binding = lock_binding(db)
    if binding:
        if profile and (binding.profile != profile.id or (binding.collection or settings.milvus_collection) != profile.collection):
            raise ConflictError('索引在写入期间发生切换，请重试本次操作')
        binding.revision += 1


_lock = Lock()


@lru_cache(maxsize=2)
def _load(kind, path):
    if kind == 'embedding':
        from app.lm.embedding import _load_bge_m3
        model = _load_bge_m3(path)
    else:
        from app.services.rerank import _load_reranker
        model = _load_reranker(path)
    if model is None:
        raise ConflictError('本地模型加载失败，请检查模型格式和依赖')
    return model


def load(profile):
    with _lock:
        return _load(profile.kind, path_for(profile.folder))


def docs(profile, texts, default):
    if not profile.folder:
        return default(texts)
    from app.lm.embedding import _normalize_embeddings
    return _normalize_embeddings(load(profile).encode_documents(texts), len(texts))


def query(profile, text, default):
    if not profile or not profile.folder:
        return default(text)
    from app.lm.embedding import _normalize_embeddings
    result = _normalize_embeddings(load(profile).encode_queries([text]), 1)
    return {key: value[0] for key, value in result.items()}
