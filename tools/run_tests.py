"""跑全量用例：终端原文写 docs/checks/pytest-full.log，JUnit XML 写 docs/checks/junit.xml。

末行固定给出 passed/skipped 计数，便于区分「真跑过」与「被 conftest 跳过」。
"""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

LOG = Path("docs/checks/pytest-full.log")
JUNIT = Path("docs/checks/junit.xml")


def main() -> int:
    # 只叠一个 -q：再叠第二个会变成 -qq，pytest 会吞掉末行汇总
    cmd = [sys.executable, "-m", "pytest", "-q", "-rs", f"--junitxml={JUNIT}"]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(cmd, capture_output=True, env=env)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    summary = [line for line in out.strip().splitlines() if "passed" in line or "skipped" in line]
    tail_summary = summary[-1] if summary else "(no summary line)"
    suites = ET.parse(JUNIT).getroot()
    suite = suites.find("testsuite") if suites.tag == "testsuites" else suites
    attrs = suite.attrib
    counts = (
        f"tests={attrs.get('tests')} failures={attrs.get('failures')} "
        f"errors={attrs.get('errors')} skipped={attrs.get('skipped')}"
    )
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(out + "[stderr tail]\n" + err, encoding="utf-8")
    print(tail_summary)
    print("JUNIT " + counts)
    print(f"EXIT={proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
