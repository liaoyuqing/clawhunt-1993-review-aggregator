"""每日 03:00 全量校正入口：run_daily_recalc() 可被测试/调度器直接调用。"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from app.db import session_scope
from app.recalc import run_full_recalc

DIFF_LOG_DIR = os.environ.get("ACAD_DIFF_LOG_DIR", "docs/checks")


def run_daily_recalc(run_id: uuid.UUID | None = None, write_log: bool = True) -> dict:
    """执行一次全量校正并写差异日志 JSON；返回可序列化报告。"""
    with session_scope() as session:
        report = run_full_recalc(session, run_id=run_id)
        summary = report.as_dict()
    if write_log:
        out_dir = Path(DIFF_LOG_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"daily-recalc-{summary['run_id']}.json"
        target.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        summary["log_path"] = str(target)
    return summary


def main() -> None:
    result = run_daily_recalc()
    print(json.dumps({"run_id": result["run_id"], "checked": result["checked"],
                      "drifted_rows": result["drifted_rows"], "diffs": len(result["diffs"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
