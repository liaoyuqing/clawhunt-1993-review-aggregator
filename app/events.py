"""academy.review.changed 事件处理：增量重算课程/课期/讲师三级汇总。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session as OrmSession

from app.aggregator import instructors_for_session, recompute_and_store
from app.constants import OBJECT_COURSE, OBJECT_INSTRUCTOR, OBJECT_SESSION
from app.models import Course, CourseSession
from app.tenant import TenantScope, TenantScopeError, scope_of

EVENT_NAME = "academy.review.changed"


@dataclass(frozen=True)
class ReviewChangedEvent:
    """评价新增/修改/隐藏后，事件只带受影响对象 + 租户，聚合器据此定位重算范围。

    事件里的 org_id/site_id 只作对照：真正落库的租户以数据库中的课期/课程行为准。
    """

    course_id: uuid.UUID
    session_id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    review_id: uuid.UUID | None = None
    change: str = "upsert"

    def scope(self) -> TenantScope:
        return TenantScope(org_id=self.org_id, site_id=self.site_id)


def handle_review_changed(session: OrmSession, event: ReviewChangedEvent) -> dict[str, object]:
    """同步处理一条事件：重算该课期、所属课程、以及该课期全部讲师。

    租户以数据库为准（DB is the source of truth）：
    - 课期或课程不存在 -> TenantScopeError（拒收，不写任何汇总）；
    - 课期与课程所属租户互相不一致 -> TenantScopeError（源数据已损坏，拒收）；
    - 事件自带的租户与数据库不一致 -> **不拒收**，用数据库 scope 完成三级重算，
      并在返回值里标 scope_mismatch=True 供观测。若因此拒收，一次上游字段错误
      就会让该对象的三级汇总永久停更，而数据本身是好的。
    无论哪条分支都不跨租户：所有查询都带数据库 scope 的 org_id/site_id 过滤。
    """
    sess_row = session.get(CourseSession, event.session_id)
    course_row = session.get(Course, event.course_id)
    if sess_row is None or course_row is None:
        raise TenantScopeError("事件引用的课期或课程不存在")
    db_scope = scope_of(sess_row)
    if scope_of(course_row).as_tuple() != db_scope.as_tuple():
        raise TenantScopeError("课期与课程所属租户不一致（源数据损坏）")

    event_scope = event.scope()
    touched: dict[str, object] = {
        "scope_mismatch": event_scope.as_tuple() != db_scope.as_tuple(),
        "event_scope": f"{event_scope.org_id}/{event_scope.site_id}",
        "db_scope": f"{db_scope.org_id}/{db_scope.site_id}",
    }
    instructors = instructors_for_session(session, db_scope, event.session_id)
    recompute_and_store(session, db_scope, OBJECT_SESSION, event.session_id)
    touched[OBJECT_SESSION] = str(event.session_id)
    recompute_and_store(session, db_scope, OBJECT_COURSE, event.course_id)
    touched[OBJECT_COURSE] = str(event.course_id)
    for instructor_id in instructors:
        recompute_and_store(session, db_scope, OBJECT_INSTRUCTOR, instructor_id)
    touched[OBJECT_INSTRUCTOR] = sorted(str(i) for i in instructors)
    return touched


class InProcessBus:
    """极简进程内事件总线：subscribe 注册处理器，publish 派发；测试可直接 publish。"""

    def __init__(self) -> None:
        self._handlers: dict[str, list] = {}

    def subscribe(self, name: str, handler) -> None:
        self._handlers.setdefault(name, []).append(handler)

    def publish(self, name: str, event) -> list:
        results = []
        for handler in self._handlers.get(name, []):
            results.append(handler(event))
        return results


def register_default_handlers(bus: InProcessBus, session) -> None:
    """把 review.changed 处理器挂到总线，处理器共享同一个 Session。"""
    bus.subscribe(EVENT_NAME, lambda ev: handle_review_changed(session, ev))
