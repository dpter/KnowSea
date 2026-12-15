from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import permission
from app.core.config import settings
from app.core.errors import BadRequestError
from app.db.base import get_db
from app.db.models import ChatMessage, ModelInstance, TokenRate
from app.services.access import event, today
from app.services.billing import report

router = APIRouter(prefix='/billing', tags=['billing'])


class Price(BaseModel):
    model: str = Field(min_length=1, max_length=128, pattern=r'\S')
    input_price: Decimal = Field(ge=0, le=10000000, decimal_places=6)
    output_price: Decimal = Field(ge=0, le=10000000, decimal_places=6)


@router.get('')
def costs(days: int = Query(7, ge=1, le=31), db: Session = Depends(get_db), scope=Depends(permission('billing'))):
    end = datetime.fromisoformat(today()) + timedelta(hours=16)
    rates = db.scalars(select(TokenRate).order_by(TokenRate.model)).all()
    options = set(db.scalars(select(ModelInstance.model_id).filter_by(capability='llm')))
    options.update(db.scalars(select(ChatMessage.model).filter_by(role='assistant').distinct()))
    options.add(settings.default_llm_model)
    return {**report(db, end - timedelta(days=days), end),
            'options': sorted(options - {None, '', 'none', 'fallback-echo'}),
            'rates': [dict(model=r.model, input_price=float(r.input_price), output_price=float(r.output_price)) for r in rates]}


@router.put('/rate')
def price(body: Price, db: Session = Depends(get_db), scope=Depends(permission('billing'))):
    model = body.model.strip()
    old = db.get(TokenRate, model)
    if model in ('none', 'fallback-echo') or (old and old.model != model):
        raise BadRequestError('模型标识不可用或与其他模型大小写冲突')
    db.merge(TokenRate(model=model, input_price=body.input_price, output_price=body.output_price))
    event(db, scope.user_id, 'billing.price', model, **body.model_dump(mode='json', exclude={'model'}))
    db.commit()
    return {'model': model}
