"""FastAPI 内部查询接口：按对象 + 租户读汇总。"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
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


# 签名时间戳允许的时钟偏移（秒）：超出即拒绝，压缩重放窗口
SIGNATURE_TOLERANCE_SECONDS = 300


def _internal_secrets() -> list[str]:
    """当前密钥 + 上一把轮换密钥；每次请求现读，便于不停机轮换与测试注入。"""
    current = os.environ.get("ACAD_INTERNAL_SECRET", "").strip()
    previous = os.environ.get("ACAD_INTERNAL_SECRET_PREVIOUS", "").strip()
    return [secret for secret in (current, previous) if secret]


def expected_signature(secret: str, org_id: str, site_id: str, ts: int) -> str:
    """HMAC-SHA256(secret, "org|site|ts")：绑定租户与时间戳，换租户或改 ts 都失效。"""
    message = f"{org_id}|{site_id}|{ts}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_signature(org_id: str, site_id: str, ts: str | None, provided: str | None) -> bool:
    """校验签名：要求 ts 可解析且在容忍窗口内，并允许「上一把」密钥参与比对。"""
    if not ts or not provided:
        return False
    try:
        ts_value = int(ts)
    except (TypeError, ValueError):
        return False
    if abs(int(time.time()) - ts_value) > SIGNATURE_TOLERANCE_SECONDS:
        return False
    return any(
        hmac.compare_digest(expected_signature(secret, org_id, site_id, ts_value), provided)
        for secret in _internal_secrets()
    )


def get_tenant_scope(
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_internal_signature: str | None = Header(default=None, alias="X-Internal-Signature"),
    x_internal_ts: str | None = Header(default=None, alias="X-Internal-Ts"),
) -> TenantScope:
    """租户来自上游网关注入的 X-Org-Id / X-Site-Id（鉴权后注入并剥离外部同名头）。

    这是服务间内部接口，不接受把租户当作普通查询参数由调用方自由填写；
    头缺失或不是 UUID 一律 422，绝不回退到「全部租户」或数据库默认值。

    配置 ACAD_INTERNAL_SECRET 后，必须再带 X-Internal-Signature=HMAC(secret, "org|site|ts")
    与 X-Internal-Ts（unix 秒）：
    头是明文可伪造的，只靠网关剥离不够，故由签名把租户绑定到持有密钥的调用方；
    ts 限制在 ±SIGNATURE_TOLERANCE_SECONDS 内以压缩重放窗口，ACAD_INTERNAL_SECRET_PREVIOUS
    允许轮换期两把密钥并行；校验用 compare_digest，缺失/过期/不等一律 401（fail-closed）。
    """
    try:
        scope = scope_from_headers(x_org_id, x_site_id)
    except TenantScopeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if _internal_secrets() and not verify_signature(
        str(scope.org_id), str(scope.site_id), x_internal_ts, x_internal_signature
    ):
        raise HTTPException(status_code=401, detail="X-Internal-Signature 校验失败")
    return scope


def _decimal_to_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.1")), "f")


def resolve_object_id(object_id: str) -> uuid.UUID:
    """把路径参数解析成 UUID 后才允许进查询：自由文本不进 SQL，连会话都不必打开。

    HMAC 只证明调用方持有密钥，不证明它传的 id 是 UUID；这里做类型收敛（type
    confusion / 注入面收口），非法值直接 422。org_id / site_id 走同一条路：
    scope_from_headers() 里已对两个头做 uuid.UUID 解析，非法同样 422。
    """
    try:
        return uuid.UUID(object_id)
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="object_id 不是合法 UUID") from exc


@app.get("/api/internal/academy/review-summary/{object_type}/{object_id}")
def get_review_summary(
    object_type: str,
    object_id: uuid.UUID = Depends(resolve_object_id),
    scope: TenantScope = Depends(get_tenant_scope),
    session: OrmSession = Depends(get_session),
) -> dict[str, object]:
    if object_type not in OBJECT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"object_type 必须是 {list(OBJECT_TYPES)} 之一",
        )
    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == object_type,
            ReviewSummary.object_id == object_id,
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
