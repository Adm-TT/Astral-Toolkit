"""数量：整数加单位。件数按「件」，矿和材料按 uSCU（1 SCU = 1,000,000 uSCU，和旧库一样）。

不用浮点：0.1 + 0.2 这种误差会让「够不够」判断错一点点。玩家填的 SCU 文字用 Decimal 换成 uSCU，
小数超过 6 位就报错，不偷偷四舍五入。
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from .errors import BadQuantity

USCU_PER_SCU = 1_000_000
MAX_AMOUNT = 10**18  # 远超游戏里会有的量；挡住填错的天文数字


class Unit(StrEnum):
    COUNT = "count"  # 件
    USCU = "uSCU"  # 百万分之一 SCU


@dataclass(frozen=True)
class Qty:
    amount: int
    unit: Unit

    def __post_init__(self):
        if isinstance(self.amount, bool) or not isinstance(self.amount, int):
            raise BadQuantity("数量要是整数")
        if self.amount < 0:
            raise BadQuantity("数量不能是负数")
        if self.amount > MAX_AMOUNT:
            raise BadQuantity("数量太大了")
        if not isinstance(self.unit, Unit):
            raise BadQuantity("没有这种单位")

    def _same(self, other: "Qty") -> None:
        if not isinstance(other, Qty) or other.unit != self.unit:
            raise BadQuantity("单位不一样的数量不能放在一起算")

    def __add__(self, other: "Qty") -> "Qty":
        self._same(other)
        return Qty(self.amount + other.amount, self.unit)

    def __sub__(self, other: "Qty") -> "Qty":
        """减成负数报错：库存不会少于零"""
        self._same(other)
        return Qty(self.amount - other.amount, self.unit)

    def minus_floor(self, other: "Qty") -> "Qty":
        """减，不够减就是零"""
        self._same(other)
        return Qty(max(0, self.amount - other.amount), self.unit)

    def less_than(self, other: "Qty") -> bool:
        self._same(other)
        return self.amount < other.amount

    def min(self, other: "Qty") -> "Qty":
        self._same(other)
        return self if self.amount <= other.amount else other

    @property
    def is_zero(self) -> bool:
        return self.amount == 0

    def text(self) -> str:
        """给人看：件数写整数，SCU 写到需要的小数位（0.495 SCU），不出科学计数法"""
        if self.unit == Unit.COUNT:
            return f"{self.amount} 件"
        whole, frac = divmod(self.amount, USCU_PER_SCU)
        tail = f"{frac:06d}".rstrip("0")
        return f"{whole}.{tail} SCU" if tail else f"{whole} SCU"


def zero(unit: Unit) -> Qty:
    return Qty(0, unit)


def count(n: int) -> Qty:
    return Qty(n, Unit.COUNT)


def uscu(n: int) -> Qty:
    return Qty(n, Unit.USCU)


def scu(text: str | int | Decimal) -> Qty:
    """玩家填的 SCU（「2.5」「0.495」「3」）→ uSCU。超过 6 位小数、不是数、负数都报错"""
    if isinstance(text, float):
        raise BadQuantity("SCU 请给文字或整数，不要给浮点数")
    try:
        d = Decimal(str(text).strip())
    except InvalidOperation:
        raise BadQuantity("SCU 数量看不懂") from None
    if not d.is_finite():
        raise BadQuantity("SCU 数量看不懂")
    n = d * USCU_PER_SCU
    if n != n.to_integral_value():
        raise BadQuantity("SCU 最多 6 位小数（1 uSCU）")
    return Qty(int(n), Unit.USCU)


def total(items: "list[Qty]", unit: Unit) -> Qty:
    out = zero(unit)
    for q in items:
        out = out + q
    return out
