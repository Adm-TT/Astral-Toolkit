"""采矿一块石头的计算结果（不可变值）：品质排名 Rank、精炼选项、开采方案、成分表、整块结果 MiningResult。

mining/analysis 算出这些值，界面层（app/presenters/mining）只读它们排版。
原来在 mining/analysis.py，2026-11-29 拆领域互引时挪到公共底座，界面层不再引用采矿。
"""

from dataclasses import dataclass
from enum import Enum
from typing import Any


class Rank(Enum):
    """同一种矿有几种品质时，这一份排第几"""

    HIGH = "high"
    MID = "mid"
    LOW = "low"


@dataclass(frozen=True)
class RefineOption:
    method_zh: str
    station_zh: str
    value: float
    scu: float
    fee: float
    hours: float
    bonus: str
    yields: tuple  # ((矿中文名, 精炼后 SCU), …)，只有产出大于 0 的


@dataclass(frozen=True)
class PlanFacts:
    heads: str
    short: str
    summary: str
    ratio: float
    breakable: bool
    comfortable: bool
    throttle: float | None  # 破不开时 None
    gadget_label: str  # 不贴工具时空


@dataclass(frozen=True)
class HighLot:
    """同一种矿有几种品质时，品质最高的那份"""

    zh: str
    q: Any
    scu: float | None
    low_q: Any  # 同种矿最低品质那份的品质


@dataclass(frozen=True)
class CompSub:
    q: Any  # 没认出来 None
    pct: float
    high: bool


@dataclass(frozen=True)
class CompGroup:
    zh: str | None  # 惰性物质 None
    inert: bool
    pct: float
    subs: tuple  # (CompSub, …)，品质从高到低，没认出来的排最后


@dataclass(frozen=True)
class MiningResult:
    rock: str
    mass: Any
    resistance: Any
    instability: Any
    difficulty: str
    total_scu: Any
    cut: bool
    at: str
    minerals: tuple  # ((中文名, 英文名, SCU), …)
    refine: tuple  # (RefineOption, …)
    sell: tuple  # ((矿中文名, 收购城市或 None), …)
    lots: tuple  # 成分表每一份，见 lots()
    inert_pct: float | None  # 惰性物质占比；不到 0.5% 不值得提，为 None
    high_lots: tuple  # (HighLot, …)
    composition: (
        tuple  # (CompGroup, …)，同一种矿合在一起，惰性物质排最后、其余占比大的在前
    )
    lot_refined: tuple  # 和 lots 一一对应：这一份精炼后的 SCU（未取整），没算的 None
    craft: tuple
    craft_mats: tuple
    goals: tuple
    goal_lines: (
        tuple  # 悬浮窗要写的目标行；目标查询中途出错时为空（goals 里可能已有前几条）
    )
    plans: tuple  # (PlanFacts, …)
