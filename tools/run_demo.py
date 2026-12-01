"""跑端到端演示脚本并把输出写进 docs/checks/demo-run.log。

单独一个 wrapper 是因为 scripts/demo.py 需要把仓库根目录放进 PYTHONPATH
（不像 pytest 有 pythonpath = . 配置项）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

LOG = Path("docs/checks/demo-run.log")


def main() -> int:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path.cwd())
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    cmd = [sys.executable, "scripts/demo.py"]
    proc = subprocess.run(cmd, capture_output=True, env=env)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(out + "[stderr tail]\n" + err, encoding="utf-8")
    print(out)
    if err.strip():
        print("[stderr tail]")
        print(err)
    print(f"EXIT={proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
