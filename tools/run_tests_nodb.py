"""跑「无 ACAD_DATABASE_URL」口径的用例：离线自检子集全过、真库用例全跳过。

末行固定给出 passed/skipped 计数，便于区分「真跑过」与「被 conftest 跳过」。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

LOG = Path("docs/checks/pytest-no-db-url.log")


def main() -> int:
    env = dict(os.environ)
    env.pop("ACAD_DATABASE_URL", None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # 只叠一个 -q：再叠第二个会变成 -qq，pytest 会吞掉末行汇总
    cmd = [sys.executable, "-m", "pytest", "-q", "-rs"]
    proc = subprocess.run(cmd, capture_output=True, env=env)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    summary = [line for line in out.strip().splitlines() if "passed" in line or "skipped" in line]
    tail_summary = summary[-1] if summary else "(no summary line)"
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(out + "[stderr tail]\n" + err, encoding="utf-8")
    print(tail_summary)
    print(f"EXIT={proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
