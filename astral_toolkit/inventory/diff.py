"""看一眼和看一眼比、看一眼和账上比。

- diff_snapshots：活动开始、结束各看一眼，差出来的就是产出（多的）和用掉的（少的）
- reconcile：盘点看到的和账上的批次对账。只管这次真看到的地点（scope）：scope 外的批次一律不动；
  scope 里账上有、这次没看到的，单列成「没看到」，不当成没有（由玩家决定要不要清零）
"""

from collections.abc import Iterable
from dataclasses import dataclass

from .model import Lot, LotState, SnapshotLine
from .qty import Qty, zero

# 同一种东西在同一个地点：物品、品质、制造细节、单位、地点
LineKey = tuple[str, int | None, str | None, str, str]


def _line_key(line: SnapshotLine) -> LineKey | None:
    if line.item_key is None:
        return None
    return (
        line.item_key,
        line.quality,
        line.spec_hash,
        line.qty.unit.value,
        line.place_id,
    )


def _lot_key(lot: Lot) -> LineKey:
    return (lot.item_key, lot.quality, lot.spec_hash, lot.unit.value, lot.place_id)


def _sum_lines(
    lines: Iterable[SnapshotLine],
) -> tuple[dict[LineKey, Qty], list[SnapshotLine]]:
    known: dict[LineKey, Qty] = {}
    unknown: list[SnapshotLine] = []
    for line in lines:
        k = _line_key(line)
        if k is None:
            unknown.append(line)
            continue
        known[k] = known.get(k, zero(line.qty.unit)) + line.qty
    return known, unknown


@dataclass(frozen=True)
class Delta:
    key: LineKey
    before: Qty
    after: Qty

    @property
    def gained(self) -> bool:
        return self.before.less_than(self.after)


def diff_snapshots(
    before: Iterable[SnapshotLine], after: Iterable[SnapshotLine]
) -> list[Delta]:
    """两眼之差：数量变了的每一种东西一行（没变的不列）；认不出的格子不参与"""
    a, _ = _sum_lines(before)
    b, _ = _sum_lines(after)
    out = []
    for k in sorted(set(a) | set(b), key=repr):
        unit = (a.get(k) or b[k]).unit
        x, y = a.get(k, zero(unit)), b.get(k, zero(unit))
        if x != y:
            out.append(Delta(k, x, y))
    return out


@dataclass(frozen=True)
class Reconciliation:
    changes: tuple[Delta, ...]  # 看到了、数量和账上不一样（含账上没有的新东西）
    same: tuple[LineKey, ...]  # 看到了、和账上一样
    not_seen: tuple[
        Delta, ...
    ]  # 在这次范围里、账上有、这次没看到（after 是 0，不自动清零）
    unknown: tuple[SnapshotLine, ...]  # 认不出是什么的格子，单列给玩家定


def reconcile(
    lines: Iterable[SnapshotLine], lots: Iterable[Lot], scope: Iterable[str]
) -> Reconciliation:
    """盘点对账。lines 里不在 scope 的地点也不算（看到了也不改，防止范围外的被误改）"""
    places = set(scope)
    seen, unknown = _sum_lines(ln for ln in lines if ln.place_id in places)
    book: dict[LineKey, Qty] = {}
    for lot in lots:
        if lot.state != LotState.ACTIVE or lot.place_id not in places:
            continue
        k = _lot_key(lot)
        book[k] = book.get(k, zero(lot.unit)) + lot.qty
    changes, same, not_seen = [], [], []
    for k in sorted(set(seen) | set(book), key=repr):
        unit = (seen.get(k) or book[k]).unit
        got, have = seen.get(k), book.get(k, zero(unit))
        if got is None:
            if not have.is_zero:
                not_seen.append(Delta(k, have, zero(unit)))
        elif got == have:
            same.append(k)
        else:
            changes.append(Delta(k, have, got))
    return Reconciliation(tuple(changes), tuple(same), tuple(not_seen), tuple(unknown))
