"""每日 03:00 全量校正入口：按租户枚举后逐租户调用 run_full_recalc()。"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.db import session_scope
from app.models import Course, CourseSession
from app.recalc import run_full_recalc
from app.tenant import TenantScope

DIFF_LOG_DIR = os.environ.get("ACAD_DIFF_LOG_DIR", "docs/checks")


def list_tenants(session: OrmSession) -> list[TenantScope]:
    """从源表枚举活跃租户对：acad_course 与 acad_session 的 (org_id, site_id) 并集，去重排序。

    租户清单来自业务表而不是请求输入，因此每日任务不需要、也不可能被外部指定租户；
    每轮只处理清单里的租户，逐个调用单租户全量校正。
    """
    pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for org_id, site_id in session.execute(select(Course.org_id, Course.site_id)).all():
        pairs.add((org_id, site_id))
    for org_id, site_id in session.execute(
        select(CourseSession.org_id, CourseSession.site_id)
    ).all():
        pairs.add((org_id, site_id))
    return [TenantScope(org_id=org, site_id=site) for org, site in sorted(pairs, key=str)]


def run_daily_recalc(run_id: uuid.UUID | None = None, write_log: bool = True) -> dict:
    """逐租户执行一次全量校正并写差异日志 JSON；返回可序列化报告。"""
    batch_id = run_id or uuid.uuid4()
    with session_scope() as session:
        tenants = list_tenants(session)
        per_tenant: list[dict] = []
        for scope in tenants:
            report = run_full_recalc(session, scope, run_id=batch_id)
            per_tenant.append(
                {
                    "org_id": str(scope.org_id),
                    "site_id": str(scope.site_id),
                    **report.as_dict(),
                }
            )
        summary = {
            "run_id": str(batch_id),
            "tenant_count": len(tenants),
            "checked": sum(t["checked"] for t in per_tenant),
            "drifted_rows": sum(t["drifted_rows"] for t in per_tenant),
            "diffs": [d for t in per_tenant for d in t["diffs"]],
            "tenants": per_tenant,
        }
    if write_log:
        out_dir = Path(DIFF_LOG_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"daily-recalc-{summary['run_id']}.json"
        target.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        summary["log_path"] = str(target)
    return summary


def main() -> None:
    result = run_daily_recalc()
    print(
        json.dumps(
            {
                "run_id": result["run_id"],
                "tenant_count": result["tenant_count"],
                "checked": result["checked"],
                "drifted_rows": result["drifted_rows"],
                "diffs": len(result["diffs"]),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
