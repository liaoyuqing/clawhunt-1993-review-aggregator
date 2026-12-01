"""租户作用域：org_id / site_id 是唯一的隔离维度，任何一次读写都必须显式带。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


class TenantScopeError(ValueError):
    """租户标识缺失或不是合法 UUID 时抛出；API 层把它转成 422。"""


@dataclass(frozen=True, slots=True)
class TenantScope:
    """一次读/写的租户边界；冻结后不可改，避免中途被换掉。"""

    org_id: uuid.UUID
    site_id: uuid.UUID

    def as_tuple(self) -> tuple[uuid.UUID, uuid.UUID]:
        return (self.org_id, self.site_id)


def _parse_uuid(raw: str | None, field: str) -> uuid.UUID:
    if raw is None or not str(raw).strip():
        raise TenantScopeError(f"缺少租户标识 {field}")
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError as exc:
        raise TenantScopeError(f"{field} 不是合法 UUID") from exc


def scope_from_headers(org_raw: str | None, site_raw: str | None) -> TenantScope:
    """内部接口从网关注入的 X-Org-Id / X-Site-Id 头解析租户；缺失或非法一律 422。

    说明：这是服务间内部接口，租户标识由上游网关在鉴权后注入并剥离外部同名头，
    本服务不把它当作用户可自由填写的普通参数。
    """
    return TenantScope(
        org_id=_parse_uuid(org_raw, "X-Org-Id"),
        site_id=_parse_uuid(site_raw, "X-Site-Id"),
    )


def scope_of(obj: object) -> TenantScope:
    """从任意带 org_id / site_id 的 ORM 对象取租户，用于事件/源表链路。"""
    return TenantScope(org_id=obj.org_id, site_id=obj.site_id)  # type: ignore[attr-defined]