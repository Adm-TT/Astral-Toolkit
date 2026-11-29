"""目标：玩家定下要换的维科洛兑换 / 要造的东西，对照库存算出还差什么、去哪弄、大概多少钱

- 目标存在 userdata/goals.json：[{id, kind: wikelo|craft, ref, times, title}]，按列表顺序就是优先级
- 库存来自交易模块的库存（和「库存」页同一份数据）
- 几个目标要同一种东西时，按优先级先满足排在前面的，同一份库存不重复算
- 制造的品质门槛：库存里品质够的才算；品质「未知」的单独提示，不算进已有
- 制造的某个部件有几种材料可选时，挑「还差得最少」的那种

2026-11-26 拆出去三块（只搬家，行为不变），名字照旧从这里拿：
- goal_list：目标清单存取（goals.json）
- goal_needs：每个目标要什么
- goal_market：市价（去哪弄 2026-11-26 挪到 tasks/goals）
2026-11-30（新库存 PR1）要读写库存的那几块（认物品、按优先级分库存、完成时扣料、入库）挪到业务层
tasks/inventory/goal_stock.py；这里只剩纯规则：品质下限、单位对不对得上、从一堆批次里挑哪几批、平均品质。
测试要换 goals.json 的位置，换 goal_list.FILE（换这里的没用）。
"""

# 业务层 tasks/inventory/goal_stock 经这里用这几个名字（G._LOCK 等），所以写成转出去的样子
from .goal_list import _LOCK as _LOCK, _load_strict as _load_strict
from .goal_list import _update as _update, load as load
from .goal_list import add as add, save as save, update as update  # 只是转出去
from .goal_market import PER_SCU as PER_SCU  # 只是转出去
from .goal_market import market_price as market_price
from .goal_needs import requirements as requirements

# 交易模块的品质档 → 这一档最低品质（qN 只知道在哪一档，按下限算才不会高估）
GROUP_FLOOR = {
    "q0": 0,
    "q1": 1,
    "q2": 500,
    "q3": 600,
    "q4": 700,
    "q5": 800,
    "q6": 900,
    "q7": 950,
}


# ---------------------------------------------------------------- 库存


def _quality_floor(q):
    """库存里的品质 → 至少多少；未知返回 None"""
    if q.startswith("exact:"):
        try:
            return int(q[6:])
        except ValueError:
            return None
    return GROUP_FLOOR.get(q)


CSCU = "cSCU"  # 1.6.36 以前：矿、材料按 0.01 SCU 记（启动时会换算成 uSCU，这里只为读没换算的旧记录）
USCU = "uSCU"  # 矿、材料按百万分之一 SCU 记（库存数量只能是整数，0.495 SCU 记成 495000 uSCU；游戏里显示到 0.001 SCU）


SCU_UNITS = (USCU, CSCU, "SCU")


def unit_fits(lot, unit):
    """库存这一行能不能算进需求：要 SCU 的只拿按 SCU 记的行，要「个」的只拿按个记的行（混着算会把 5 个当 5 SCU，扣料也扣错）"""
    return (lot[4] in SCU_UNITS) == (unit == "SCU")


def other_unit(lots, unit):
    """单位对不上、没算进来的库存（如需求按个、库存按 SCU 记）→「3 SCU」「5 个」；没有返回空串。别静默丢掉，让玩家知道为什么没算"""
    n = sum(l[3] for l in lots if l[3] > 0 and not unit_fits(l, unit))  # noqa: E741
    if n <= 0:
        return ""
    if unit == "SCU":  # 对不上的是按个记的
        return f"{round(n):d} 个"
    return (
        f"{n:.6f}".rstrip("0").rstrip(".") + " SCU"
    )  # 到 1 uSCU，不出「0 SCU」和科学计数法


def _take(lots, need, minq):
    """从库存里拿 need：先拿品质刚好够的（高品质留给更挑的目标）。返回 (拿到多少, [(位置, 品质, 数量)], 品质未知的有多少)"""
    got, used, unknown = 0.0, [], 0
    # 没有品质要求时，品质未知的也能用（而且先用它们，把知道品质的留给有门槛的目标）
    usable = sorted(
        (
            l
            for l in lots  # noqa: E741
            if l[3] > 0
            and (l[0] is not None and l[0] >= minq or (l[0] is None and not minq))
        ),  # noqa: E741
        key=lambda l: -1 if l[0] is None else l[0],  # noqa: E741
    )  # noqa: E741
    for lot in usable:
        if got >= need - 1e-9:
            break
        take = min(lot[3], need - got)
        lot[3] -= take
        got += take
        used.append(
            (
                lot[2],
                lot[1],
                take,
                lot[0],
                (lot[6], lot[5], lot[2], lot[4]) if len(lot) > 6 else None,
            )
        )
    if got < need - 1e-9 and minq:
        unknown = sum(l[3] for l in lots if l[0] is None and l[3] > 0)  # noqa: E741
    return got, used, unknown


def _slot_zh(slot):
    from .crafting import slot_zh

    return slot_zh(slot) if slot else ""


def _avg_quality(used):
    """分到这个目标的库存按数量加权的平均品质（混在一起做，成品就是这个品质）；没有已知品质的返回 None"""
    known = [(f, qty) for _loc, _q, qty, f, *_ in used if f is not None and qty > 0]
    tot = sum(qty for _f, qty in known)
    return round(sum(f * qty for f, qty in known) / tot) if tot else None
