"""新库存规则层（PR2）的状态机随机测试：随机来一串入库、出库、改数、挪、拆、并、占用、放开、撤销，
每一步之后查几条不能破的规矩：

1. 每批的数量 = 它所有流水加起来（批次上的数量只是缓存，永远能照流水重算）
2. 数量不为负
3. 本机命令从不拿走归云端管的那部分（出库、拆以后，云端占的照样够）
4. 规则拒绝的命令什么都不改（不扣一半）
5. 撤销一次操作以后，各批数量和这次操作之前一模一样

这里的「执行命令」是测试自己写的一个最小账本，只为了把规则串起来跑；正式的用例层在 PR4。
用 Hypothesis（老大 11-26 同意，只在测试里用）。固定随机种子（derandomize），每次跑一样，CI 好复现。
"""

from dataclasses import replace

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    rule,
    run_state_machine_as_test,
)

from astral_toolkit.inventory import ids, rules
from astral_toolkit.inventory.errors import InventoryError
from astral_toolkit.inventory.model import (
    CONSUMED,
    OUTSIDE,
    Lot,
    LotState,
    ManagedBy,
    Move,
    MoveKind,
    Purpose,
    Reservation,
    ResState,
    SourceKind,
)
from astral_toolkit.inventory.qty import Qty, Unit, count

ITEMS = ("Gadget", "Medpen")  # 种类少一点，几条命令才容易碰到同一批
QUALITIES = (None, 900)
PLACES = ("A", "B")


class Ledger:
    """最小账本：批次、占用、流水，全在内存里。每个方法 = 一次操作（一个 op_id），失败时什么都不改"""

    def __init__(self):
        self.lots: dict[str, Lot] = {}
        self.res: dict[str, Reservation] = {}
        self.moves: list[Move] = []
        self.clock = 0

    def _move(self, op, lot, delta, kind, frm, to, undo_of=None):
        self.clock += 1
        self.moves.append(
            Move(
                id=ids.new_id(),
                op_id=op,
                lot_id=lot.id,
                delta=delta,
                unit=lot.unit,
                from_place=frm,
                to_place=to,
                kind=kind,
                qty_after=lot.qty.amount,
                at_ms=self.clock,
                undo_of=undo_of,
            )
        )

    def _set_qty(self, op, lot, new_amount, kind, frm, to, undo_of=None):
        delta = new_amount - lot.qty.amount
        state = LotState.ACTIVE if new_amount > 0 else LotState.GONE
        lot = replace(lot, qty=Qty(new_amount, lot.unit), state=state, rev=lot.rev + 1)
        self.lots[lot.id] = lot
        self._move(op, lot, delta, kind, frm, to, undo_of)

    def add(self, item, quality, place, n):
        op = ids.new_id()
        self.clock += 1
        lot = Lot(
            id=ids.new_id(now_ms=self.clock),
            item_key=item,
            qty=count(0),
            place_id=place,
            owner_id="me",
            holder_id="main",
            source=SourceKind.MANUAL,
            quality=quality,
            state=LotState.GONE,
        )
        self._set_qty(op, lot, n, MoveKind.IN, OUTSIDE, place)
        return op

    def take_out(self, item, quality, n):
        lots = [
            x for x in self.lots.values() if (x.item_key, x.quality) == (item, quality)
        ]
        picks = rules.pick_lots(
            lots, self.res.values(), count(n)
        )  # 不够就抛，什么都没改
        op = ids.new_id()
        for lot, q in picks:
            self._set_qty(
                op, lot, lot.qty.amount - q.amount, MoveKind.OUT, lot.place_id, CONSUMED
            )
        return op

    def set_qty(self, lot_id, n):
        lot = self.lots[lot_id]
        rules.assert_active(lot)
        op = ids.new_id()
        self._set_qty(op, lot, n, MoveKind.SET, OUTSIDE, lot.place_id)
        return op

    def split(self, lot_id, n):
        lot = self.lots[lot_id]
        plan = rules.plan_split(lot, self.res.values(), count(n))
        op = ids.new_id()
        self.clock += 1
        new = replace(
            lot,
            id=ids.new_id(now_ms=self.clock),
            qty=count(0),
            parent_id=lot.id,
            source=SourceKind.SPLIT,
            state=LotState.GONE,
            rev=1,
        )
        self._set_qty(
            op, lot, plan.keep.amount, MoveKind.SPLIT, lot.place_id, lot.place_id
        )
        self._set_qty(
            op, new, plan.new.amount, MoveKind.SPLIT, lot.place_id, lot.place_id
        )
        return op

    def merge(self, into_id, from_id):
        a, b = self.lots[into_id], self.lots[from_id]
        rules.check_merge(a, b, self.res.values())
        op = ids.new_id()
        self._set_qty(
            op, a, a.qty.amount + b.qty.amount, MoveKind.MERGE, b.place_id, a.place_id
        )
        self._set_qty(op, b, 0, MoveKind.MERGE, b.place_id, a.place_id)
        return op

    def reserve(self, lot_id, n, cloud):
        lot = self.lots[lot_id]
        rules.check_reserve(lot, self.res.values(), count(n))
        rid = ids.new_id()
        self.res[rid] = Reservation(
            id=rid,
            lot_id=lot_id,
            qty=count(n),
            purpose=Purpose.LISTING if cloud else Purpose.GOAL,
            managed_by=ManagedBy.CLOUD if cloud else ManagedBy.LOCAL,
        )
        return None

    def release(self, rid):
        r = self.res[rid]
        rules.assert_reservation_local(r)
        if r.state != ResState.HELD:
            return None
        self.res[rid] = replace(r, state=ResState.RELEASED, rev=r.rev + 1)
        return None

    def undo(self, op):
        """撤销：这次操作的每笔流水记一笔反向的（倒着来）"""
        mine = [m for m in self.moves if m.op_id == op and m.undo_of is None]
        new_op = ids.new_id()
        for m in reversed(mine):
            lot = self.lots[m.lot_id]
            self._set_qty(
                new_op,
                lot,
                lot.qty.amount - m.delta,
                MoveKind.UNDO,
                m.to_place,
                m.from_place,
                op,
            )


class InventoryMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.book = Ledger()
        self.last_op: tuple[str, dict[str, int]] | None = None

    def _amounts(self):
        return {k: v.qty.amount for k, v in self.book.lots.items()}

    def _try(self, fn, *args):
        """跑一个命令：被规则拒绝时，账本必须一点没变"""
        before_lots, before_res, n_moves = (
            dict(self.book.lots),
            dict(self.book.res),
            len(self.book.moves),
        )
        amounts = self._amounts()
        try:
            op = fn(*args)
        except InventoryError:
            assert self.book.lots == before_lots and self.book.res == before_res
            assert len(self.book.moves) == n_moves
            return
        if op:
            self.last_op = (op, amounts)

    def _pick(self, data):
        lots = [x for x in self.book.lots.values() if x.state == LotState.ACTIVE]
        return (
            data.draw(st.sampled_from(sorted(lots, key=lambda x: x.id)))
            if lots
            else None
        )

    @rule(
        item=st.sampled_from(ITEMS),
        quality=st.sampled_from(QUALITIES),
        place=st.sampled_from(PLACES),
        n=st.integers(1, 20),
    )
    def add(self, item, quality, place, n):
        self._try(self.book.add, item, quality, place, n)

    @rule(
        item=st.sampled_from(ITEMS),
        quality=st.sampled_from(QUALITIES),
        n=st.integers(1, 30),
    )
    def take_out(self, item, quality, n):
        short_before = self._cloud_short()
        self._try(self.book.take_out, item, quality, n)
        for lot_id, short in self._cloud_short().items():  # 出库从不吃进云端占的那部分
            assert short <= short_before.get(lot_id, 0), lot_id

    @rule(data=st.data(), n=st.integers(0, 25))
    def set_qty(self, data, n):
        lot = self._pick(data)
        if lot:
            self._try(self.book.set_qty, lot.id, n)

    @rule(data=st.data(), n=st.integers(0, 25))
    def split(self, data, n):
        lot = self._pick(data)
        if lot:
            self._try(self.book.split, lot.id, n)

    @rule(data=st.data())
    def merge(self, data):
        a, b = self._pick(data), self._pick(data)
        if a and b:
            self._try(self.book.merge, a.id, b.id)

    @rule(data=st.data(), n=st.integers(1, 10), cloud=st.booleans())
    def reserve(self, data, n, cloud):
        lot = self._pick(data)
        if lot:
            self._try(self.book.reserve, lot.id, n, cloud)

    @rule(data=st.data())
    def release(self, data):
        if self.book.res:
            rid = data.draw(st.sampled_from(sorted(self.book.res)))
            self._try(self.book.release, rid)

    @rule()
    def undo_last(self):
        if not self.last_op:
            return
        op, before = self.last_op
        self.book.undo(op)
        self.last_op = None
        for lot_id, amount in self._amounts().items():
            assert amount == before.get(lot_id, 0), (lot_id, amount, before.get(lot_id))

    def _cloud_short(self):
        """每批：云端占的比现有多出多少（只有盘点照实改少时才会大于 0）"""
        return {
            lot.id: max(
                0,
                rules.held_by_cloud(lot, self.book.res.values()).amount
                - lot.qty.amount,
            )
            for lot in self.book.lots.values()
        }

    @invariant()
    def qty_equals_ledger(self):
        bal = rules.balance(self.book.moves)
        for lot in self.book.lots.values():
            assert lot.qty.amount == bal.get(lot.id, 0), lot.id
            assert lot.qty.amount >= 0
            assert (lot.state == LotState.ACTIVE) == (lot.qty.amount > 0)

    @invariant()
    def available_never_more_than_held_stock(self):
        for lot in self.book.lots.values():
            free = rules.available(lot, self.book.res.values())
            assert free.amount <= lot.qty.amount
            assert free.unit == Unit.COUNT


def test_inventory_rules_state_machine():
    run_state_machine_as_test(
        InventoryMachine,
        settings=settings(
            max_examples=200,
            stateful_step_count=40,
            deadline=None,
            derandomize=True,
            database=None,
            suppress_health_check=[HealthCheck.too_slow],
        ),
    )
