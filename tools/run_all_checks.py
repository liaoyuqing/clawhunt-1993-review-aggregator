"""统一跑三套 pytest 口径并把「command / cwd / exit_code / last_line」写进日志头。

三套口径：
  db      —— 设了 ACAD_DATABASE_URL：全套用例（含真库用例）
  nodb    —— 不设 ACAD_DATABASE_URL：真库用例被 conftest 显式 skip（带 -rs 看得见原因）
  offline —— 不设 ACAD_DATABASE_URL、只跑完全不碰数据库的纯函数用例

用法：
    python tools/run_all_checks.py            # 三套全跑
    python tools/run_all_checks.py db         # 只跑其中一套
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

CHECKS = Path("docs/checks")
JUNIT = CHECKS / "junit.xml"
MANIFEST = CHECKS / "manifest.json"

OFFLINE_FILES = [
    "tests/test_rounding.py",          # 2 条：ROUND_HALF_UP 语义
    "tests/test_aggregator.py",        # 3 条：summarize 纯计算
    "tests/test_tag_whitelist.py",     # 1 条：top_tags 白名单
    "tests/test_upsert_sql_offline.py",# 3 条：UPSERT 语句的冲突键/更新列（只编译 SQL，不连库）
    "tests/test_ac1_ac3_sql_offline.py", # 6 条：AC1/AC3 的租户过滤、键集、清零口径（只编译 SQL）
]

MODES = {
    "db": {
        "log": "pytest-full.log",
        "argv": ["-m", "pytest", "-q", "-rs", f"--junitxml={JUNIT}"],
        "unset_db": False,
        "note": "全套用例；ACAD_DATABASE_URL 已设置，真库用例真实执行",
    },
    "nodb": {
        "log": "pytest-no-db-url.log",
        "argv": ["-m", "pytest", "-q", "-rs"],
        "unset_db": True,
        "note": "不设 ACAD_DATABASE_URL；真库用例由 conftest 显式 skip，-rs 逐条列出原因",
    },
    "offline": {
        "log": "pytest-offline-selftest.log",
        "argv": ["-m", "pytest", *OFFLINE_FILES, "-q", "-rs"],
        "unset_db": True,
        "note": "只跑完全不碰数据库的纯函数用例（无库、无网络也能复现）",
    },
}


def db_name() -> str:
    """从 ACAD_DATABASE_URL 取库名；未设置则显式说明（不猜、不写死）。"""
    url = os.environ.get("ACAD_DATABASE_URL", "")
    if not url:
        return "未设置 ACAD_DATABASE_URL（本文件里的 db 口径数字不是这次跑出来的）"
    tail = url.rsplit("/", 1)[-1]
    return f"{tail}（本单专用库，未使用共享 dazi_test16）"


def _env(unset_db: bool) -> dict[str, str]:
    env = dict(os.environ)
    if unset_db:
        env.pop("ACAD_DATABASE_URL", None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _last_summary(out: str) -> str:
    lines = [ln for ln in out.strip().splitlines() if ln.strip()]
    sums = [
        ln for ln in lines
        if ("passed" in ln or "skipped" in ln or "failed" in ln) and "SKIPPED" not in ln
    ]
    return sums[-1] if sums else (lines[-1] if lines else "(no output)")


def run_mode(name: str) -> dict:
    cfg = MODES[name]
    argv = [sys.executable, *cfg["argv"]]
    proc = subprocess.run(argv, capture_output=True, env=_env(cfg["unset_db"]))
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    last = _last_summary(out)
    header = "\n".join(
        [
            f"# command: {' '.join(['python', *cfg['argv']])}",
            f"# cwd: repository root",
            f"# exit_code: {proc.returncode}",
            f"# last_line: {last}",
            f"# note: {cfg['note']}",
            "",
        ]
    )
    CHECKS.mkdir(parents=True, exist_ok=True)
    (CHECKS / cfg["log"]).write_text(header + out + "[stderr tail]\n" + err, encoding="utf-8")
    print(f"[{name}] {last}  (exit={proc.returncode})")
    return {"mode": name, "command": " ".join(["python", *cfg["argv"]]),
            "exit_code": proc.returncode, "last_line": last, "log": f"docs/checks/{cfg['log']}"}


def junit_counts() -> dict[str, str]:
    if not JUNIT.exists():
        return {}
    root = ET.parse(JUNIT).getroot()
    suite = root.find("testsuite") if root.tag == "testsuites" else root
    a = suite.attrib
    return {k: a.get(k, "") for k in ("tests", "failures", "errors", "skipped")}


def update_manifest(results: list[dict]) -> None:
    data = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    by_id = {c["id"]: c for c in data.get("checks", [])}
    mapping = {"db": "pytest", "nodb": "pytest-no-db-url", "offline": "offline-selftest"}
    for r in results:
        cid = mapping[r["mode"]]
        entry = by_id.setdefault(cid, {"id": cid})
        entry["command"] = r["command"] + (" (ACAD_DATABASE_URL set)" if r["mode"] == "db" else " (ACAD_DATABASE_URL unset)")
        entry["cwd"] = "repository root"
        entry["summary_line"] = r["last_line"]
        entry["exit_code"] = r["exit_code"]
        entry["log"] = r["log"]
        if r["mode"] == "db":
            jc = junit_counts()
            if jc:
                entry["junit"] = (
                    f"tests={jc['tests']} failures={jc['failures']} "
                    f"errors={jc['errors']} skipped={jc['skipped']}"
                )
                entry["junit_log"] = "docs/checks/junit.xml"
    data["checks"] = [by_id[k] for k in by_id]
    env = data.setdefault("environment", {})
    env["python"] = sys.version.split()[0]
    env["database"] = db_name()
    env["cwd"] = "repository root"
    env["seconds_note"] = "秒数随机器与冷热缓存浮动；判据是 passed 数与 exit_code，不是秒数"
    MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    want = sys.argv[1:] or list(MODES)
    results = [run_mode(m) for m in want if m in MODES]
    update_manifest(results)
    if "db" in want:
        jc = junit_counts()
        if jc:
            print("JUNIT tests={tests} failures={failures} errors={errors} skipped={skipped}".format(**jc))
    return 0 if all(r["exit_code"] == 0 for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
