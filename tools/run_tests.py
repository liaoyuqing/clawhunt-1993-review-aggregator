"""跑全量用例：终端原文写 docs/checks/pytest-full.log，JUnit XML 写 docs/checks/junit.xml。

末行固定给出 passed/skipped 计数，便于区分「真跑过」与「被 conftest 跳过」。
"""

from __future__ import annotations

import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

LOG = Path("docs/checks/pytest-full.log")
JUNIT = Path("docs/checks/junit.xml")


def main() -> int:
    cmd = [sys.executable, "-m", "pytest", "-rs", f"--junitxml={JUNIT}"]
    proc = subprocess.run(cmd, capture_output=True)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    summary = [line for line in out.strip().splitlines() if "passed" in line or "skipped" in line]
    tail_summary = summary[-1] if summary else "(no summary line)"
    suites = ET.parse(JUNIT).getroot()
    suite = suites.find("testsuite") if suites.tag == "testsuites" else suites
    attrs = suite.attrib
    counts = (f"tests={attrs.get(chr(116) + chr(101) + chr(115) + chr(116) + chr(115))} "
              f"failures={attrs.get(chr(102) + chr(97) + chr(105) + chr(108) + chr(117) + chr(114) + chr(101) + chr(115))} "
              f"errors={attrs.get(chr(101) + chr(114) + chr(114) + chr(111) + chr(114) + chr(115))} "
              f"skipped={attrs.get(chr(115) + chr(107) + chr(105) + chr(112) + chr(112) + chr(101) + chr(100))}")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(out + "[stderr tail]\n" + err, encoding="utf-8")
    print(tail_summary)
    print("JUNIT " + counts)
    print(f"EXIT={proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
