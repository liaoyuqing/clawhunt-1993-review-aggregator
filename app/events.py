"""academy.review.changed 事件处理：增量重算课程/课期/讲师三级汇总。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session as OrmSession

from app.aggregator import instructors_for_session, recompute_and_store
from app.constants import OBJECT_COURSE, OBJECT_INSTRUCTOR, OBJECT_SESSION

EVENT_NAME = "academy.review.changed"


@dataclass(frozen=True)
class ReviewChangedEvent:
    """评价新增/修改/隐藏后，事件只带受影响对象，聚合器据此定位重算范围。"""

    course_id: uuid.UUID
    session_id: uuid.UUID
    review_id: uuid.UUID | None = None
    change: str = "upsert"


def handle_review_changed(session: OrmSession, event: ReviewChangedEvent) -> dict[str, object]:
    """同步处理一条事件：重算该课期、所属课程、以及该课期全部讲师。"""
    touched: dict[str, object] = {}
    instructors = instructors_for_session(session, event.session_id)
    recompute_and_store(session, OBJECT_SESSION, event.session_id)
    touched[OBJECT_SESSION] = str(event.session_id)
    recompute_and_store(session, OBJECT_COURSE, event.course_id)
    touched[OBJECT_COURSE] = str(event.course_id)
    for instructor_id in instructors:
        recompute_and_store(session, OBJECT_INSTRUCTOR, instructor_id)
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
