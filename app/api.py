"""FastAPI 内部查询接口：按对象 + 租户读汇总。"""

from __future__ import annotations

import hashlib
import hmac
import os
import uuid
from decimal import Decimal

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.constants import AVG_COLUMNS, OBJECT_TYPES
from app.db import get_session_factory
from app.models import ReviewSummary
from app.tenant import TenantScope, TenantScopeError, scope_from_headers

app = FastAPI(title="Academy Review Summary", version="1.1.0")


def get_session():
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def _internal_secret() -> str:
    """服务间共享密钥；每次请求现读，便于部署时轮换与测试注入。"""
    return os.environ.get("ACAD_INTERNAL_SECRET", "").strip()


def expected_signature(secret: str, org_id: str, site_id: str) -> str:
    """对「租户对」做 HMAC-SHA256，绑定本次请求的租户，防止头被替换后跨租户读。"""
    return hmac.new(
        secret.encode("utf-8"), f"{org_id}|{site_id}".encode("utf-8"), hashlib.sha256
    ).hexdigest()


def get_tenant_scope(
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_internal_signature: str | None = Header(default=None, alias="X-Internal-Signature"),
) -> TenantScope:
    """租户来自上游网关注入的 X-Org-Id / X-Site-Id（鉴权后注入并剥离外部同名头）。

    这是服务间内部接口，不接受把租户当作普通查询参数由调用方自由填写；
    头缺失或不是 UUID 一律 422，绝不回退到「全部租户」或数据库默认值。

    配置 ACAD_INTERNAL_SECRET 后，必须再带 X-Internal-Signature=HMAC(secret, org|site)：
    头是明文可伪造的，只靠网关剥离不够，故由签名把租户绑定到持有密钥的调用方；
    校验用 compare_digest，缺失或不等一律 401（fail-closed，不降级成匿名放行）。
    """
    try:
        scope = scope_from_headers(x_org_id, x_site_id)
    except TenantScopeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    secret = _internal_secret()
    if secret:
        want = expected_signature(secret, str(scope.org_id), str(scope.site_id))
        if not x_internal_signature or not hmac.compare_digest(want, x_internal_signature):
            raise HTTPException(status_code=401, detail="X-Internal-Signature 校验失败")
    return scope


def _decimal_to_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.1")), "f")


@app.get("/api/internal/academy/review-summary/{object_type}/{object_id}")
def get_review_summary(
    object_type: str,
    object_id: str,
    scope: TenantScope = Depends(get_tenant_scope),
    session: OrmSession = Depends(get_session),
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
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == object_type,
            ReviewSummary.object_id == parsed_id,
        )
    )
    if row is None:
        # 别的租户持有同一个 object_id 时这里同样是 404：跨租户不可见，不泄露存在性
        raise HTTPException(status_code=404, detail="该对象在本租户下暂无汇总记录")
    payload: dict[str, object] = {
        "object_type": row.object_type,
        "object_id": str(row.object_id),
        "org_id": str(row.org_id),
        "site_id": str(row.site_id),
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
