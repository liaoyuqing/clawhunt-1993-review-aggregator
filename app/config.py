"""运行期配置：连接串只从环境变量读，绝不落盘。"""

from __future__ import annotations

import os

DATABASE_URL_ENV = "ACAD_DATABASE_URL"


class ConfigError(RuntimeError):
    """配置缺失时抛出，避免用隐式默认值连到错误实例。"""


def database_url() -> str:
    raw = os.environ.get(DATABASE_URL_ENV, "").strip()
    if not raw:
        raise ConfigError(
            f"{DATABASE_URL_ENV} 未设置：请把 PostgreSQL 16 实例的连接串放进该环境变量"
        )
    return raw


DEFAULT_DAILY_HOUR = 3
DEFAULT_DAILY_MINUTE = 0
