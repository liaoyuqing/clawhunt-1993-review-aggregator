"""离线自检（不连数据库）：只跑核心计算语义的纯函数用例，把末行写进 docs/checks/pytest-offline-selftest.log。

这两条命令在没有任何数据库的环境里也能验证「舍入语义 + 聚合口径」：
    python -m pytest tests/test_rounding.py tests/test_aggregator.py -q
AC2 的落库口径（Numeric(3,1) + 真实 PG）仍需真库，见 docs/checks/pytest-full.log。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

LOG = Path("docs/checks/pytest-offline-selftest.log")


def main() -> int:
    env = dict(os.environ)
    env.pop("ACAD_DATABASE_URL", None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_rounding.py",
        "tests/test_aggregator.py",
        "-q",
        "-rs",
    ]
    proc = subprocess.run(cmd, capture_output=True, env=env)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(out + "[stderr tail]\n" + err, encoding="utf-8")
    lines = [line for line in out.strip().splitlines() if line.strip()]
    print(lines[-1] if lines else "(no output)")
    print(f"EXIT={proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
