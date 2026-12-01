# clawhunt-1993-review-aggregator

学院 v1 · 会员空间平台 · 课程评价汇总计算与每日全量校正（后端服务）。

## 功能概览

- 监听 `academy.review.changed` 事件，增量重算 **课程级 / 课期级 / 讲师级** 汇总。
- 汇总写入 `acad_review_summary`（`object_type` ∈ {course, session, instructor}，唯一键 `(org_id, site_id, object_type, object_id)`，重算走 UPSERT）。
- 只统计 `status=visible` 且 `deleted_at IS NULL` 的评价（软删不物理删）；均分保留 1 位小数、**四舍五入（ROUND_HALF_UP）**。
- 讲师级汇总按该讲师担任 `lead` 或 `co` 的**课期并集**计算，同一评价在集合去重后不重复计入。
- 内部查询接口：`GET /api/internal/academy/review-summary/{object_type}/{object_id}`（租户由 `X-Org-Id` / `X-Site-Id` 头给出，配密钥后另需 `X-Internal-Signature` + `X-Internal-Ts`）。
- 每日 03:00 全量校正 `run_daily_recalc()`：按租户枚举 → 逐租户全量重算（目标键 = 源表现有对象 ∪ 已存在的汇总行，故讲师不再带课期、源对象已软删的残留汇总也会被重算成空值）→ 与现有汇总逐字段比对 → 不一致以全量为准覆盖并写差异日志 `acad_review_recalc_diff`。

## 多租户隔离（重要）

- 所有源表与汇总表都带 `org_id` / `site_id`（统一七字段约定）。
- 任何一次读写都必须显式带上租户作用域 `TenantScope(org_id, site_id)`（见 `app/tenant.py`）；
  `run_full_recalc(session, scope)` / `compute_summary(session, scope, ...)` / `upsert_summary(session, scope, ...)` 的租户参数是**必填**，没有「默认租户」也没有「全库扫描」路径。
- 汇总行的 `org_id`/`site_id` **显式写入**，不再依赖数据库 `gen_random_uuid()` 默认值，因此汇总行租户字段与源对象一定一致。
- 内部接口的租户来自上游网关鉴权后注入的 `X-Org-Id` / `X-Site-Id` 头；缺失或不是合法 UUID 一律 **422**，
  绝不回退到「全部租户」。别的租户持有同一个 `object_id` 时，本租户查到的是 **404**（不泄露存在性）。
  设置 `ACAD_INTERNAL_SECRET` 后还必须带 `X-Internal-Signature=HMAC-SHA256(secret, "org|site|ts")` 与 `X-Internal-Ts`（unix 秒，容差 ±300s）：
  ts 过期即拒（压缩重放窗口）；`ACAD_INTERNAL_SECRET_PREVIOUS` 支持轮换期两把密钥并行，未配置时旧密钥立刻失效。
- 每日任务从 `acad_course` / `acad_session` / `acad_review_summary` 三张表的 `(org_id, site_id)` 去重并集枚举租户（含只剩残留汇总、源数据已删的租户），逐个调用单租户全量校正；同一时刻只允许一轮（`pg_try_advisory_lock`），拿不到锁直接跳过。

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
python -m pytest -q -rs            # 连真库跑全套
python -m pytest -q -rs            # 不设 ACAD_DATABASE_URL：真库用例被 skip
```

预期末行（真实运行）：

```
40 passed, 1 warning in 61.50s     # 连真库（ACAD_DATABASE_URL 已设置）
9 passed, 31 skipped, 1 warning in 0.50s   # 未设置 ACAD_DATABASE_URL
```

注意 `pytest.ini` **没有**写死 `addopts`：命令行叠两个 `-q` 会变成 `-qq`，pytest 会吞掉末行汇总行。
请带 `-rs`，以便区分「真跑过」与「被跳过」。JUnit 计数见 `docs/checks/junit.xml`（`tests=40 failures=0 errors=0 skipped=0`）。

测试在隔离 schema 内建表、用完即删，不会污染 `public`。若未设置 `ACAD_DATABASE_URL`，真库用例被 conftest 跳过（`9 passed, 31 skipped`），不假装通过。

### 无数据库时的离线自检

核心舍入语义与聚合口径是纯函数，在**没有任何数据库**的环境里也能验证：

```
python -m pytest tests/test_rounding.py tests/test_aggregator.py tests/test_upsert_sql_offline.py -q   # 8 passed in 0.05s
```

这三个文件不碰数据库（共 8 条，2+3+3）：`test_rounding.py` 验 `round_half_up_1dp`，`test_aggregator.py` 验 `summarize()`，`test_upsert_sql_offline.py` 把 UPSERT 编译成 SQL 后断言冲突键与 SET 列表，不执行 SQL）。
AC2 的**落库口径**（`Numeric(3,1)` + 真实 PG 读回）仍需真库，见 `tests/test_ac2_rounding_db.py` 与 `docs/checks/pytest-full.log`。
离线自检日志：`docs/checks/pytest-offline-selftest.log`。

## 端到端演示（AC1/AC2/AC3 机器可读证据）

```
python scripts/demo.py
```

会把三条 AC 的实测值写入 `docs/checks/ac-evidence.json`，并生成差异日志 `docs/checks/daily-recalc-*.json`。

## 目录结构

```
app/
  models.py        # 源表 + acad_review_summary + acad_review_recalc_diff
  constants.py     # 预设短语 / 对象类型 / 评分字段映射
  rounding.py      # ROUND_HALF_UP 保留 1 位小数
  tenant.py        # TenantScope：org_id / site_id 租户作用域与 422 解析
  aggregator.py    # 三级汇总计算 + UPSERT（全部带租户过滤）
  events.py        # academy.review.changed 处理与进程内事件总线
  recalc.py        # 单租户全量校正 + 差异日志
  api.py           # 内部查询接口（租户头）
  jobs/daily_recalc.py  # 每日 03:00 入口 run_daily_recalc()
tools/             # run_tests.py / run_tests_nodb.py / run_offline_selftest.py / run_demo.py / run_cmd.py
alembic/           # 迁移（0001_initial）
tests/             # 40 个用例（含反向对照、top_tags 白名单、租户隔离）
scripts/demo.py    # 端到端演示
docs/checks/       # 实跑日志与 AC 证据
```

## mock / 对接点

- **事件来源**：本单不依赖任何外部消息中间件。`app/events.py` 提供 `InProcessBus` 与 `handle_review_changed()`，
  集成方把真实 `academy.review.changed` 事件（字段：course_id、session_id、org_id、site_id、review_id、change）投递给它即可；
  生产可用任意 MQ / 事务外盒（outbox）替换进程内总线。事件的租户必须与课期/课程所属租户一致，否则处理器拒收。
- **定时触发**：`app/jobs/daily_recalc.py::run_daily_recalc()` 是纯函数入口，可被 APScheduler / cron / K8s CronJob 直接调用；本仓库不内嵌调度器。
- **课程/课期/讲师数据**：`acad_course` / `acad_session` 在本单作为上游（学院课期管理）的本地表提供，字段按统一七字段；
  上游如需替换为接口读取，替换 `aggregator._visible_reviews_for()` 与 `recalc._target_keys()` 的取数即可（租户过滤条件要一并保留）。

## 口径与边界

- 均分 0 条可见评价时为 `NULL`（而非 0），由 `round_half_up_1dp(total, 0) -> None` 保证。
- `distribution` 恒含 1–5 五个键，某档为 0 也保留。
- `top_tags` 只取预设短语，按「出现次数降序、同频按预设下标升序」取前 5；`summarize()` 内 `if tag in PRESET_TAGS` 白名单过滤，自由文本（含 `<script>` 一类载荷）一律丢弃、不进库，见 `tests/test_tag_whitelist.py`。
- 汇总唯一键含租户列：对象 UUID 理论上全局唯一，但不把正确性押在这一前提上。
