"""AC2 纯函数层：ROUND_HALF_UP 语义（4.25->4.3、4.24->4.2）。"""

from decimal import Decimal

from app.rounding import round_half_up_1dp


def test_rounding_half_up_boundary():
    # 20 条 4 分 + 1 条 5 分 = 85/21？这里直接用可整除场景验证 HALF_UP 与银行家舍入分道扬镳
    assert round_half_up_1dp(Decimal("17"), 4) == Decimal("4.3")   # 4.25 -> 4.3 (half up)
    assert round_half_up_1dp(Decimal("16.96"), 4) == Decimal("4.2")  # 4.24 -> 4.2
    assert round_half_up_1dp(Decimal("9"), 2) == Decimal("4.5")
    assert round_half_up_1dp(Decimal("0"), 0) is None


def test_builtin_round_would_be_wrong():
    # 证明为什么不能用内建 round()：银行家舍入把 4.25 变成 4.2
    assert round(4.25, 1) == 4.2
    assert float(round_half_up_1dp(Decimal("17"), 4)) == 4.3
