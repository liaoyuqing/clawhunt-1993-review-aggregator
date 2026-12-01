"""离线断言 UPSERT 语句的冲突键与更新列：不需要数据库，也不执行任何 SQL。

评审要求「增量重算的 UPSERT 冲突处理」能在无库环境复现；语句构造被抽成
build_upsert_stmt()，因此可以只编译成 SQL 文本就断言语义。
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy.dialects import postgresql

from app.aggregator import SummaryData, build_upsert_stmt
from app.constants import OBJECT_COURSE
from app.tenant import TenantScope


def _data() -> SummaryData:
    data = SummaryData()
    data.visible_count = 3
    data.avg_overall = Decimal("4.7")
    data.distribution = {"1": 0, "2": 0, "3": 0, "4": 1, "5": 2}
    data.top_tags = ["内容实用"]
    return data


def _sql(scope: TenantScope, object_id: uuid.UUID) -> str:
    stmt = build_upsert_stmt(scope, OBJECT_COURSE, object_id, _data())
    return str(stmt.compile(dialect=postgresql.dialect()))


def test_conflict_target_is_the_tenant_quadruple():
    scope = TenantScope(org_id=uuid.uuid4(), site_id=uuid.uuid4())
    sql = _sql(scope, uuid.uuid4())
    assert "ON CONFLICT (org_id, site_id, object_type, object_id)" in sql
    assert "DO UPDATE SET" in sql


def test_conflict_update_only_overwrites_metric_columns():
    scope = TenantScope(org_id=uuid.uuid4(), site_id=uuid.uuid4())
    sql = _sql(scope, uuid.uuid4())
    set_part = sql.split("DO UPDATE SET", 1)[1]
    for metric in ("visible_count", "avg_overall", "distribution", "top_tags"):
        assert metric in set_part
    # 租户列与对象列不进 SET：覆盖不会把行搬到别的租户，也不会改对象身份
    for identity in ("org_id", "site_id", "object_type", "object_id"):
        assert f"{identity} = excluded.{identity}" not in set_part


def test_insert_payload_carries_explicit_tenant():
    scope = TenantScope(org_id=uuid.uuid4(), site_id=uuid.uuid4())
    sql = _sql(scope, uuid.uuid4())
    head = sql.split("ON CONFLICT", 1)[0]
    # 租户是显式写入的参数，而不是依赖 server_default 的 gen_random_uuid()
    assert "org_id" in head and "site_id" in head
    assert "gen_random_uuid" not in sql
