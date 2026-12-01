"""跑一条命令、把合并输出写进 docs/checks/<log>，并打印末行与退出码（供证据采集）。

用法：
    python tools/run_cmd.py <log-relative-path> <命令> [参数...]

跑 python 模块时命令写成 -m <模块>，例如：
    python tools/run_cmd.py docs/checks/alembic-upgrade.log -m alembic upgrade head
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    log = Path(sys.argv[1])
    cmd = [sys.executable] + sys.argv[2:]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = str(Path.cwd())
    proc = subprocess.run(cmd, capture_output=True, env=env)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    combined = out + err
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(combined, encoding="utf-8")
    lines = [line for line in combined.strip().splitlines() if line.strip()]
    print(lines[-1] if lines else "(no output)")
    print(f"EXIT={proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
