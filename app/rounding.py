"""四舍五入到 1 位小数：用 Decimal + ROUND_HALF_UP，绝不用内建 round()。"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

ONE_DECIMAL = Decimal("0.1")


def round_half_up_1dp(total: Decimal | int | float, count: int) -> Decimal | None:
    """把 total/count 的均值按「四舍五入」保留 1 位小数。

    Python 的内建 round() 与 Decimal 默认上下文都是 ROUND_HALF_EVEN（银行家舍入），
    4.25 会被舍成 4.2；这里强制 ROUND_HALF_UP，4.25 -> 4.3、4.24 -> 4.2。
    count 为 0 时返回 None（没有可见评价就没有均分）。
    """
    if count <= 0:
        return None
    value = Decimal(total) / Decimal(count)
    return value.quantize(ONE_DECIMAL, rounding=ROUND_HALF_UP)
