"""纯检索接口：只召回切片，不调用大模型。"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.schemas.retrieval import SearchRequest, SearchResponse
from app.services.retrieval import retriever

router = APIRouter(prefix="/retrieval", tags=["retrieval"])


@router.post("/search", response_model=SearchResponse, summary="混合检索调试")
def search(payload: SearchRequest, db: Session = Depends(get_db)):
    return retriever.search(db, payload)
