"""每日校正的并发保护：另一个进程持锁时本轮跳过，不重复写 diff。"""

from __future__ import annotations

from sqlalchemy import text

from app.jobs import daily_recalc as dr


def test_daily_recalc_skips_when_lock_is_held(engine):
    with engine.connect() as conn:
        conn.execute(text("select pg_advisory_lock(:k)"), {"k": dr.DAILY_RECALC_LOCK_KEY})
        conn.commit()
        try:
            out = dr.run_daily_recalc(write_log=False)
            assert out["skipped"] is True
            assert out["reason"] == "another_run_in_progress"
            assert out["checked"] == 0 and out["diffs"] == []
        finally:
            conn.execute(
                text("select pg_advisory_unlock(:k)"), {"k": dr.DAILY_RECALC_LOCK_KEY}
            )
            conn.commit()

    # 锁释放后同一函数能正常跑（证明上一轮的跳过不是永久卡死）
    out2 = dr.run_daily_recalc(write_log=False)
    assert out2.get("skipped") is not True
    assert "tenant_count" in out2
