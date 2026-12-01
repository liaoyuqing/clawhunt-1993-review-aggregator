"""每日全量校正入口：给 cron / APScheduler / 常驻进程调用。

调度器本身不在本仓库内（需求允许外部 cron）；这里只提供「一行就能挂上」的入口脚本：

    python scripts/daily_recalc.py            # 跑一轮，打印报告，正常 exit 0

行为：
  * 并发保护由 run_daily_recalc() 内的 pg_try_advisory_lock(1993001) 负责：
    拿不到锁时本轮直接跳过，打印 skipped=true 并 exit 0（不排队、不重复写 diff）；
  * 失败（连不上库、迁移没跑、SQL 报错等）打印错误并 exit 1，方便 cron 告警；
  * 成功时打印 run_id / tenant_count / checked / drifted_rows / diffs 与写出的 diff 日志路径。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 允许 `python scripts/daily_recalc.py` 直接跑（把仓库根放进 sys.path），
# 与 `python -m scripts.daily_recalc` 等价。
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.jobs.daily_recalc import run_daily_recalc  # noqa: E402


def main() -> int:
    try:
        result = run_daily_recalc()
    except Exception as exc:  # noqa: BLE001 - 入口脚本要把任何失败变成非 0 退出
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    payload = {
        "ok": True,
        "run_id": result["run_id"],
        "skipped": bool(result.get("skipped", False)),
        "tenant_count": result["tenant_count"],
        "checked": result["checked"],
        "drifted_rows": result["drifted_rows"],
        "diffs": len(result["diffs"]),
        "log_path": result.get("log_path"),
    }
    if payload["skipped"]:
        payload["reason"] = result.get("reason")
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())