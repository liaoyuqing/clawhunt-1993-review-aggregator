"""事件驱动：投递 academy.review.changed 后，课程/课期/讲师三级汇总都刷新。"""

from sqlalchemy import select

from app.constants import OBJECT_COURSE, OBJECT_INSTRUCTOR, OBJECT_SESSION
from app.events import EVENT_NAME, InProcessBus, ReviewChangedEvent, handle_review_changed
from app.models import ReviewSummary


def _count(session, scope):
    return session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_COURSE,
        )
    )


def test_event_updates_all_three_levels(session, scope, seeded):
    course = seeded["course"]
    s1 = seeded["s1"]
    touched = handle_review_changed(
        session,
        ReviewChangedEvent(
            course_id=course.id,
            session_id=s1.id,
            org_id=scope.org_id,
            site_id=scope.site_id,
        ),
    )
    session.commit()
    assert str(s1.id) in touched[OBJECT_SESSION]
    assert str(course.id) in touched[OBJECT_COURSE]
    # 该课期涉及 lead + co 两位讲师
    assert len(touched[OBJECT_INSTRUCTOR]) == 2
    rows = session.scalars(select(ReviewSummary)).all()
    types = {r.object_type for r in rows}
    assert types == {OBJECT_COURSE, OBJECT_SESSION, OBJECT_INSTRUCTOR}


def test_bus_dispatch(session, scope, seeded):
    course = seeded["course"]
    s1 = seeded["s1"]
    bus = InProcessBus()
    bus.subscribe(EVENT_NAME, lambda ev: handle_review_changed(session, ev))
    results = bus.publish(
        EVENT_NAME,
        ReviewChangedEvent(
            course_id=course.id,
            session_id=s1.id,
            org_id=scope.org_id,
            site_id=scope.site_id,
        ),
    )
    session.commit()
    assert len(results) == 1
    row = _count(session, scope)
    assert row is not None and row.visible_count >= 1
