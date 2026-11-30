"""库存的规则：纯函数，只看传进来的数据，不读库、不改东西，结果原样返回给用例层去写。

几条规矩（设计稿里定的）：
- 可用 = 现有 − 占着的；归云端管的占用（ATA 在售）本机任何命令都动不了
- 出库先扣没被占的，再按先进先出（编号是 UUIDv7，按编号排就是按时间排）；不够就报错，不扣一半
- 上了云的批次不许合并；别人的货（上过云、货主不是本机）本机只读
- 盘点、实际数量照实记，比占着的还少时不拒绝，标成冲突让玩家处理
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .errors import (
    BadQuantity,
    CloudManaged,
    ForeignLot,
    MergeRefused,
    NotEnough,
    WrongState,
)
from .model import Lot, LotState, ManagedBy, Move, Reservation, ResState
from .qty import Qty, zero

SPEC_MAX_BYTES = 4096  # 和 ATA 约定：spec 不超过 4 KB


def spec_hash(spec: Mapping[str, Any] | None) -> str | None:
    """制造槽品质细节的指纹：键排序、紧凑 JSON、UTF-8 以后 SHA-256（小写十六进制）。
    和 ATA 约定的算法一样；规格完全一样的两批指纹相同。没有细节返回 None"""
    if not spec:
        return None
    text = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    data = text.encode("utf-8")
    if len(data) > SPEC_MAX_BYTES:
        raise BadQuantity("制造细节太长了（超过 4 KB）")
    return hashlib.sha256(data).hexdigest()


def variant_key(lot: Lot) -> tuple[str, int | None, str | None, str]:
    """「同一种版本」：物品、品质、制造细节、单位都一样"""
    return (lot.item_key, lot.quality, lot.spec_hash, lot.unit.value)


def held(lot: Lot, reservations: Iterable[Reservation]) -> Qty:
    """这批货占着多少（只算占着的）"""
    out = zero(lot.unit)
    for r in reservations:
        if r.lot_id == lot.id and r.state == ResState.HELD:
            out = out + r.qty
    return out


def held_by_cloud(lot: Lot, reservations: Iterable[Reservation]) -> Qty:
    return held(lot, (r for r in reservations if r.managed_by == ManagedBy.CLOUD))


def available(lot: Lot, reservations: Iterable[Reservation]) -> Qty:
    """可用 = 现有 − 占着的；占的比有的还多时是零"""
    if lot.state != LotState.ACTIVE:
        return zero(lot.unit)
    return lot.qty.minus_floor(held(lot, reservations))


def overcommitted(lot: Lot, reservations: Iterable[Reservation]) -> Qty:
    """占的比有的多出多少（冲突）；没冲突是零"""
    return held(lot, reservations).minus_floor(lot.qty)


def assert_active(lot: Lot) -> None:
    if lot.state == LotState.VOID:
        raise WrongState("这批货已经作废了")
    if lot.state != LotState.ACTIVE:
        raise WrongState("这批货已经没了")


def assert_writable(lot: Lot, local_owners: Iterable[str]) -> None:
    """本机能不能改这批货：上过云、货主又不是本机的主体 → 别人的货，只读"""
    if lot.uploaded and lot.owner_id not in set(local_owners):
        raise ForeignLot("这批货是别人的（以云端为准），本机不能改")


def assert_reservation_local(res: Reservation) -> None:
    if res.managed_by == ManagedBy.CLOUD:
        raise CloudManaged("这条占用归 ATA 管（在售），要先在 ATA 下架")


def pick_lots(
    lots: Iterable[Lot], reservations: Iterable[Reservation], need: Qty
) -> list[tuple[Lot, Qty]]:
    """出库从哪几批拿多少：先拿没被占的部分（先进先出），不够再拿本机占用的部分（先进先出）；
    归云端管的那部分一定不拿。合起来还不够就报 NotEnough，什么都不拿"""
    if need.is_zero:
        raise BadQuantity("数量要大于 0")
    res = list(reservations)
    pool = sorted(
        (lot for lot in lots if lot.state == LotState.ACTIVE and lot.unit == need.unit),
        key=lambda lot: lot.id,
    )
    taken: dict[str, Qty] = {}
    left = need
    for stage in ("free", "local"):
        for lot in pool:
            if left.is_zero:
                break
            already = taken.get(lot.id, zero(lot.unit))
            # 这一轮最多能拿到多少（含上一轮已经拿的）：先只到可用为止，第二轮到「除了云端占的」为止
            if stage == "free":
                cap = available(lot, res)
            else:
                cap = lot.qty.minus_floor(held_by_cloud(lot, res))
            got = cap.minus_floor(already).min(left)
            if got.is_zero:
                continue
            taken[lot.id] = already + got
            left = left - got
    if not left.is_zero:
        raise NotEnough(f"不够：还差 {left.text()}")
    by_id = {lot.id: lot for lot in pool}
    return [(by_id[i], q) for i, q in taken.items()]


def balance(moves: Iterable[Move]) -> dict[str, int]:
    """按流水算每批该有多少（从 0 加起）。批次上的数量只是缓存，坏了能照这个重算"""
    out: dict[str, int] = {}
    for m in moves:
        out[m.lot_id] = out.get(m.lot_id, 0) + m.delta
    return out


def check_reserve(lot: Lot, reservations: Iterable[Reservation], qty: Qty) -> None:
    """新占一笔：只能占可用的部分"""
    assert_active(lot)
    if qty.is_zero:
        raise BadQuantity("数量要大于 0")
    free = available(lot, reservations)
    if free.less_than(qty):
        raise NotEnough(f"可用只有 {free.text()}，占不了 {qty.text()}")


@dataclass(frozen=True)
class SplitPlan:
    keep: Qty  # 原来那批剩多少
    new: Qty  # 拆出来的新批多少


def plan_split(lot: Lot, reservations: Iterable[Reservation], qty: Qty) -> SplitPlan:
    """拆一部分出来：拆的量要大于 0、小于这批的量；剩下的要够原来那批的占用（占用留在原批上）"""
    assert_active(lot)
    if qty.is_zero or not qty.less_than(lot.qty):
        raise BadQuantity("拆出来的要大于 0、小于这批的数量")
    if available(lot, reservations).less_than(qty):
        raise NotEnough("这批货有一部分被占着，拆出来的不能超过可用的量")
    return SplitPlan(keep=lot.qty - qty, new=qty)


def check_merge(a: Lot, b: Lot, reservations: Iterable[Reservation]) -> None:
    """两批能不能并成一批：同一种版本、同一地点、同一货主和保管人，都没上过云、都没有占着的占用"""
    assert_active(a)
    assert_active(b)
    if a.id == b.id:
        raise MergeRefused("是同一批")
    if variant_key(a) != variant_key(b):
        raise MergeRefused("物品、品质或制造细节不一样，不能并")
    if (a.place_id, a.owner_id, a.holder_id) != (b.place_id, b.owner_id, b.holder_id):
        raise MergeRefused("地点、货主或保管人不一样，不能并")
    if a.uploaded or b.uploaded:
        raise MergeRefused("上过云的批次不能并（来源会说不清）")
    res = list(reservations)
    if not held(a, res).is_zero or not held(b, res).is_zero:
        raise MergeRefused("有占用的批次先放开占用再并")
