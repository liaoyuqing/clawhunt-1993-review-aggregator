"""FastAPI 内部查询接口：按对象读汇总。"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.constants import AVG_COLUMNS, OBJECT_TYPES
from app.db import get_session_factory
from app.models import ReviewSummary

app = FastAPI(title="Academy Review Summary", version="1.0.0")


def get_session():
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def _decimal_to_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.1")), "f")


@app.get("/api/internal/academy/review-summary/{object_type}/{object_id}")
def get_review_summary(
    object_type: str, object_id: str, session: OrmSession = Depends(get_session)
) -> dict[str, object]:
    if object_type not in OBJECT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"object_type 必须是 {list(OBJECT_TYPES)} 之一",
        )
    try:
        parsed_id = uuid.UUID(object_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="object_id 不是合法 UUID") from exc
    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.object_type == object_type,
            ReviewSummary.object_id == parsed_id,
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="该对象暂无汇总记录")
    payload: dict[str, object] = {
        "object_type": row.object_type,
        "object_id": str(row.object_id),
        "visible_count": row.visible_count,
        "distribution": row.distribution,
        "top_tags": row.top_tags,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    for name in AVG_COLUMNS:
        payload[name] = _decimal_to_str(getattr(row, name))
    return payload


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
