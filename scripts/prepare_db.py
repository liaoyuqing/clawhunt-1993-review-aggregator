"""从零准备一个可跑测试的 PostgreSQL 16：库不存在则建库 -> alembic upgrade head -> 打印表清单。

用法（两条等价路径，任选其一）：
    # A. 有 docker：先 docker compose up -d，再把连接串指向容器端口
    # B. 已有 PG16 实例：直接把连接串指向它
    python scripts/prepare_db.py

连接串只从环境变量 ACAD_DATABASE_URL 读，不落盘、不打印。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ENV = "ACAD_DATABASE_URL"
EXPECTED_TABLES = (
    "acad_course",
    "acad_session",
    "acad_review",
    "acad_review_summary",
    "acad_review_recalc_diff",
)


def _url() -> str:
    raw = os.environ.get(ENV, "").strip()
    if not raw:
        raise SystemExit(
            f"{ENV} 未设置：请先指向一个 PostgreSQL 16（docker compose up -d 或已有实例）"
        )
    return raw


def ensure_database(url_str: str) -> bool:
    """目标库不存在就建；返回是否新建。连不上宿主时直接报错，不静默降级。"""
    url = make_url(url_str)
    target = url.database
    admin_url = url.set(database="postgres")
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        with engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": target}
            ).scalar()
            if exists:
                return False
            # 库名来自连接串，用标识符引号包裹，避免拼接注入
            conn.execute(text(f'CREATE DATABASE "{target}"'))
            return True
    finally:
        engine.dispose()


def upgrade(url_str: str) -> None:
    env = dict(os.environ)
    env[ENV] = url_str
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        capture_output=True,
        env=env,
        cwd=str(Path(__file__).resolve().parent.parent),
    )
    out = (proc.stdout + proc.stderr).decode("utf-8", "replace").strip()
    last = [line for line in out.splitlines() if line.strip()]
    print("alembic:", last[-1] if last else "(no output)")
    if proc.returncode != 0:
        raise SystemExit(f"alembic upgrade 失败，exit={proc.returncode}")


def list_tables(url_str: str) -> list[str]:
    engine = create_engine(url_str, future=True)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' ORDER BY table_name"
                )
            ).scalars().all()
            return list(rows)
    finally:
        engine.dispose()


def main() -> int:
    url_str = _url()
    created = ensure_database(url_str)
    print("database:", "created" if created else "already exists")
    upgrade(url_str)
    tables = list_tables(url_str)
    print("tables:", len(tables))
    for name in tables:
        mark = "ok" if name in EXPECTED_TABLES else "--"
        print(f"  [{mark}] {name}")
    missing = [t for t in EXPECTED_TABLES if t not in tables]
    if missing:
        print("MISSING:", missing)
        return 1
    print("READY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
