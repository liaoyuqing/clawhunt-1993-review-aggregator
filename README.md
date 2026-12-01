# clawhunt-1993-review-aggregator

学院 v1 · 会员空间平台 · 课程评价汇总计算与每日全量校正（后端服务）。

## 功能概览

- 监听 `academy.review.changed` 事件，增量重算 **课程级 / 课期级 / 讲师级** 汇总。
- 汇总写入 `acad_review_summary`（`object_type` ∈ {course, session, instructor}，唯一键 `(object_type, object_id)`，重算走 UPSERT）。
- 只统计 `status=visible` 的评价；均分保留 1 位小数、**四舍五入（ROUND_HALF_UP）**。
- 讲师级汇总按该讲师担任 `lead` 或 `co` 的**课期并集**计算，同一评价在集合去重后不重复计入。
- 内部查询接口：`GET /api/internal/academy/review-summary/{object_type}/{object_id}`。
- 每日 03:00 全量校正 `run_daily_recalc()`：全量重算 → 与现有汇总逐字段比对 → 不一致以全量为准覆盖并写差异日志 `acad_review_recalc_diff`。

## 依赖与运行环境

- Python 3.11+
- PostgreSQL 16（用到 `gen_random_uuid()`、JSONB、`ON CONFLICT` UPSERT）
- 依赖见 `requirements.txt`：fastapi / SQLAlchemy 2 / psycopg 3 / alembic / pytest / httpx

```
python -m pip install -r requirements.txt
```

连接串只从环境变量读取，不写进仓库：

```
# Windows PowerShell
$env:ACAD_DATABASE_URL = "<你的 PostgreSQL 16 连接串>"
# Linux/macOS
# 设置 ACAD_DATABASE_URL 环境变量指向本地 PostgreSQL 16 实例
```

## 建表（Alembic 迁移）

```
python -m alembic upgrade head      # 建表，预期末行: Running upgrade  -> 0001_initial
python -m alembic downgrade -1      # 回滚，预期末行: Running downgrade 0001_initial ->
python -m alembic upgrade head      # 再升级，预期末行: Running upgrade  -> 0001_initial
```

原始输出见 `docs/checks/alembic-upgrade.log` / `alembic-downgrade.log` / `alembic-upgrade-again.log`。

## 运行测试

```
python -m pytest -rs
```

预期末行（真实运行）：

```
22 passed, 1 warning in 62.48s
```

注意 `pytest.ini` 已带 `addopts = -q`，命令行不要再重复加 `-q`（会叠成 `-qq` 吞掉汇总行）；请带 `-rs`，以便区分「真跑过」与「被跳过」。JUnit 计数可在 `docs/checks/junit.xml` 看到（`tests=22 failures=0 errors=0 skipped=0`）。

测试在隔离 schema 内建表、用完即删，不会污染 `public`。若未设置 `ACAD_DATABASE_URL`，会得到 `6 passed, 16 skipped`（日志 `docs/checks/pytest-no-db-url.log`），不假装通过。

## 端到端演示（AC1/AC2/AC3 机器可读证据）

```
python -m scripts.demo
```

会把三条 AC 的实测值写入 `docs/checks/ac-evidence.json`，并生成差异日志 `docs/checks/daily-recalc-*.json`。

## 目录结构

```
app/
  models.py        # 源表 + acad_review_summary + acad_review_recalc_diff
  constants.py     # 预设短语 / 对象类型 / 评分字段映射
  rounding.py      # ROUND_HALF_UP 保留 1 位小数
  aggregator.py    # 三级汇总计算 + UPSERT
  events.py        # academy.review.changed 处理与进程内事件总线
  recalc.py        # 全量校正 + 差异日志
  api.py           # 内部查询接口
  jobs/daily_recalc.py  # 每日 03:00 入口 run_daily_recalc()
tools/             # run_tests.py：跑全量用例并写 pytest-full.log / junit.xml
alembic/           # 迁移（0001_initial）
tests/             # 22 个用例（含反向对照与 top_tags 白名单）
scripts/demo.py    # 端到端演示
docs/checks/       # 实跑日志与 AC 证据
```

## mock / 对接点

- **事件来源**：本单不依赖任何外部消息中间件。`app/events.py` 提供 `InProcessBus` 与 `handle_review_changed()`，集成方把真实 `academy.review.changed` 事件（字段：course_id、session_id、review_id、change）投递给它即可；生产可用任意 MQ / 事务外盒（outbox）替换进程内总线。
- **定时触发**：`app/jobs/daily_recalc.py::run_daily_recalc()` 是纯函数入口，可被 APScheduler / cron / K8s CronJob 直接调用；本仓库不内嵌调度器。
- **课程/课期/讲师数据**：`acad_course` / `acad_session` 在本单作为上游（学院课期管理）的本地表提供，字段按统一七字段；上游如需替换为接口读取，替换 `aggregator._visible_reviews_for()` 与 `recalc._target_keys()` 的取数即可。

## 口径与边界

- 均分 0 条可见评价时为 `NULL`（而非 0），由 `round_half_up_1dp(total, 0) -> None` 保证。
- `distribution` 恒含 1–5 五个键，某档为 0 也保留。
- `top_tags` 只取预设短语，按「出现次数降序、同频按预设下标升序」取前 5；`summarize()` 内 `if tag in PRESET_TAGS` 白名单过滤，自由文本（含 `<script>` 一类载荷）一律丢弃、不进库，见 `tests/test_tag_whitelist.py`。
