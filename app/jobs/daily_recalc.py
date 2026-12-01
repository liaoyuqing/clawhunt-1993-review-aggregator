"""每日 03:00 全量校正入口：按租户枚举后逐租户调用 run_full_recalc()。"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session as OrmSession

from app.db import session_scope
from app.models import Course, CourseSession, ReviewSummary
from app.recalc import run_full_recalc
from app.tenant import TenantScope

DIFF_LOG_DIR = os.environ.get("ACAD_DIFF_LOG_DIR", "docs/checks")

# 固定 advisory lock 键：同一数据库上同时只允许一个每日校正进程，
# 两个进程同时跑会各自写 diff 并互相覆盖汇总行，故第二个直接跳过而不是排队。
DAILY_RECALC_LOCK_KEY = 1993001


def list_tenants(session: OrmSession) -> list[TenantScope]:
    """枚举需校正的租户对：(org_id, site_id) 去重排序。

    取三张业务表并集的理由：只从 acad_course / acad_session 枚举会漏掉「源数据已删、
    但汇总行还在」的租户——那种租户的残留汇总永远等不到校正。把 acad_review_summary
    也并进来，这类租户照样会被访问，run_full_recalc() 里「现有汇总有、源表已无对应
    对象则重算成空值」的分支负责把它们清零。

    租户清单来自业务表而不是请求输入，因此每日任务不需要、也不可能被外部指定租户。
    """
    pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for org_id, site_id in session.execute(select(Course.org_id, Course.site_id)).all():
        pairs.add((org_id, site_id))
    for org_id, site_id in session.execute(
        select(CourseSession.org_id, CourseSession.site_id)
    ).all():
        pairs.add((org_id, site_id))
    # 只有汇总行、源表已空的租户也要进来，否则残留汇总永远不会被清零
    for org_id, site_id in session.execute(
        select(ReviewSummary.org_id, ReviewSummary.site_id)
    ).all():
        pairs.add((org_id, site_id))
    return [TenantScope(org_id=org, site_id=site) for org, site in sorted(pairs, key=str)]


def run_daily_recalc(run_id: uuid.UUID | None = None, write_log: bool = True) -> dict:
    """逐租户执行一次全量校正并写差异日志 JSON；返回可序列化报告。"""
    batch_id = run_id or uuid.uuid4()
    with session_scope() as session:
        # 幂等保护：拿不到锁说明已有进程在跑，本轮直接跳过（不排队、不重复写 diff）
        acquired = session.execute(
            text("select pg_try_advisory_lock(:k)"), {"k": DAILY_RECALC_LOCK_KEY}
        ).scalar()
        if not acquired:
            return {
                "run_id": str(batch_id),
                "skipped": True,
                "reason": "another_run_in_progress",
                "tenant_count": 0,
                "checked": 0,
                "drifted_rows": 0,
                "diffs": [],
                "tenants": [],
            }
        try:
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
        finally:
            session.execute(
                text("select pg_advisory_unlock(:k)"), {"k": DAILY_RECALC_LOCK_KEY}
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
