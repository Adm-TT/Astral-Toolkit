"""新库存规则层（PR2）：数量、编号、扣哪几批、占用、拆并、快照求差和对账、命令指纹。只测纯规则，不碰库。"""

import ast
from dataclasses import replace
from pathlib import Path

from tests import minipytest as pytest

from astral_toolkit.inventory import commands as C
from astral_toolkit.inventory import diff, ids, rules
from astral_toolkit.inventory.errors import (
    BadQuantity,
    CloudManaged,
    ForeignLot,
    MergeRefused,
    NotEnough,
    WrongState,
)
from astral_toolkit.inventory.model import (
    Lot,
    LotState,
    ManagedBy,
    Purpose,
    Reservation,
    ResState,
    SnapshotLine,
    SourceKind,
)
from astral_toolkit.inventory.qty import Qty, Unit, count, scu, uscu

ME = "party-me"
MAIN = "gid-main"


def _lot(n, lot_id, *, item="Gadget", place="A", quality=None, unit=Unit.COUNT, **kw):
    return Lot(
        id=lot_id,
        item_key=item,
        qty=Qty(n, unit),
        place_id=place,
        owner_id=kw.pop("owner", ME),
        holder_id=MAIN,
        source=SourceKind.MANUAL,
        quality=quality,
        **kw,
    )


def _res(lot_id, n, *, cloud=False, state=ResState.HELD, rid="r", unit=Unit.COUNT):
    return Reservation(
        id=rid,
        lot_id=lot_id,
        qty=Qty(n, unit),
        purpose=Purpose.LISTING if cloud else Purpose.GOAL,
        state=state,
        managed_by=ManagedBy.CLOUD if cloud else ManagedBy.LOCAL,
    )


# ---------------------------------------------------------------- 数量


def test_qty_integer_only_and_no_negative():
    assert count(3) + count(2) == count(5)
    for bad in (-1, 1.5, True):
        with pytest.raises(BadQuantity):
            Qty(bad, Unit.COUNT)  # type: ignore[arg-type]
    with pytest.raises(BadQuantity):
        _ = count(2) - count(3)
    with pytest.raises(BadQuantity):
        _ = count(1) + uscu(1)  # 单位不一样不能加
    assert count(2).minus_floor(count(5)) == count(0)


def test_scu_text_exact_without_float():
    assert scu("2.5") == uscu(2_500_000)
    assert scu("0.495") == uscu(495_000)
    assert scu("0.000001") == uscu(1)
    assert scu(3) == uscu(3_000_000)
    for bad in ("0.0000001", "abc", "nan", "inf", "-1"):
        with pytest.raises(BadQuantity):
            scu(bad)
    with pytest.raises(BadQuantity):
        scu(0.1)  # type: ignore[arg-type]
    assert uscu(495_000).text() == "0.495 SCU"
    assert uscu(3_000_000).text() == "3 SCU"
    assert count(4).text() == "4 件"


# ---------------------------------------------------------------- 编号


def test_uuid7_format_and_time_order():
    a = ids.new_id(now_ms=1_000, rand=bytes(10))
    b = ids.new_id(now_ms=1_001, rand=b"\xff" * 10)
    assert ids.is_id(a) and ids.is_id(b) and a < b
    assert ids.id_time_ms(a) == 1_000
    assert a[14] == "7" and a[19] in "89ab"  # 版本 7、变体 10
    many = {ids.new_id() for _ in range(200)}
    assert len(many) == 200 and all(ids.is_id(x) for x in many)
    assert not ids.is_id("not-an-id") and not ids.is_id(None)


# ---------------------------------------------------------------- 可用、扣哪几批


def test_available_subtracts_held_only():
    lot = _lot(10, "1")
    res = [_res("1", 3), _res("1", 2, state=ResState.RELEASED, rid="r2")]
    assert rules.held(lot, res) == count(3)
    assert rules.available(lot, res) == count(7)
    assert rules.available(replace(lot, state=LotState.GONE), res) == count(0)
    assert rules.overcommitted(replace(lot, qty=count(2)), res) == count(1)


def test_pick_free_first_then_fifo_then_local_reserved_never_cloud():
    a, b = _lot(5, "01", place="A"), _lot(5, "02", place="B")
    res = [_res("01", 4, rid="ra"), _res("02", 2, cloud=True, rid="rb")]
    # 可用：a 1、b 3。先拿可用的（先进先出），再拿本机占的 a 那 4，云端占的 b 那 2 不拿
    assert [(x.id, q) for x, q in rules.pick_lots([b, a], res, count(3))] == [
        ("01", count(1)),
        ("02", count(2)),
    ]
    assert [(x.id, q) for x, q in rules.pick_lots([a, b], res, count(8))] == [
        ("01", count(5)),
        ("02", count(3)),
    ]
    with pytest.raises(NotEnough):
        rules.pick_lots([a, b], res, count(9))  # 只剩云端占的 2 个，不拿
    with pytest.raises(BadQuantity):
        rules.pick_lots([a], [], count(0))


def test_pick_skips_other_units_and_inactive():
    a = _lot(5, "01")
    gone = _lot(5, "02", state=LotState.GONE)
    ore = _lot(9_000_000, "03", unit=Unit.USCU)
    assert [(x.id, q) for x, q in rules.pick_lots([a, gone, ore], [], count(5))] == [
        ("01", count(5))
    ]


def test_reserve_only_from_available():
    lot = _lot(10, "1")
    rules.check_reserve(lot, [_res("1", 6)], count(4))
    with pytest.raises(NotEnough):
        rules.check_reserve(lot, [_res("1", 6)], count(5))
    with pytest.raises(WrongState):
        rules.check_reserve(replace(lot, state=LotState.VOID), [], count(1))


def test_cloud_managed_and_foreign_lot_are_read_only():
    with pytest.raises(CloudManaged):
        rules.assert_reservation_local(_res("1", 1, cloud=True))
    rules.assert_reservation_local(_res("1", 1))
    mine_up = _lot(1, "1", cloud_version=3)
    rules.assert_writable(mine_up, [ME])
    rules.assert_writable(_lot(1, "2", owner="fleet"), [ME])  # 没上过云：本机的账，能改
    with pytest.raises(ForeignLot):
        rules.assert_writable(_lot(1, "3", owner="fleet", cloud_version=1), [ME])


# ---------------------------------------------------------------- 拆、并


def test_split_keeps_reservations_on_original():
    lot = _lot(10, "1")
    plan = rules.plan_split(lot, [_res("1", 6)], count(4))
    assert (plan.keep, plan.new) == (count(6), count(4))
    with pytest.raises(NotEnough):
        rules.plan_split(lot, [_res("1", 7)], count(4))
    for bad in (0, 10, 11):
        with pytest.raises(BadQuantity):
            rules.plan_split(lot, [], count(bad))


def test_merge_rules():
    a, b = _lot(3, "1"), _lot(4, "2")
    rules.check_merge(a, b, [])
    cases = [
        replace(b, quality=900),  # 版本不同
        replace(b, place_id="B"),  # 地点不同
        replace(b, cloud_version=1),  # 上过云
    ]
    for other in cases:
        with pytest.raises(MergeRefused):
            rules.check_merge(a, other, [])
    with pytest.raises(MergeRefused):
        rules.check_merge(a, b, [_res("2", 1)])  # 有占用
    with pytest.raises(MergeRefused):
        rules.check_merge(a, a, [])


def test_spec_hash_canonical():
    h1 = rules.spec_hash({"槽1": 900, "槽2": 750})
    h2 = rules.spec_hash({"槽2": 750, "槽1": 900})
    assert h1 == h2 and h1 is not None and len(h1) == 64
    assert rules.spec_hash({"槽1": 901}) != h1
    assert rules.spec_hash(None) is None and rules.spec_hash({}) is None
    with pytest.raises(BadQuantity):
        rules.spec_hash({"x": "y" * 5000})


# ---------------------------------------------------------------- 快照


def _line(item, n, place="A", quality=None, unit=Unit.COUNT):
    return SnapshotLine(
        item_key=item, qty=Qty(n, unit), place_id=place, quality=quality
    )


def test_diff_snapshots_gain_and_loss():
    before = [_line("Ore", 1_000_000, unit=Unit.USCU), _line("Gun", 1), _line("Gun", 1)]
    after = [
        _line("Ore", 3_500_000, unit=Unit.USCU),
        _line("Gun", 1),
        _line("Medpen", 2),
        SnapshotLine(item_key=None, qty=count(1), place_id="A", raw_name="??"),
    ]
    got = {
        d.key[0]: (d.before, d.after, d.gained)
        for d in diff.diff_snapshots(before, after)
    }
    assert got == {
        "Ore": (uscu(1_000_000), uscu(3_500_000), True),
        "Gun": (count(2), count(1), False),
        "Medpen": (count(0), count(2), True),
    }


def test_reconcile_only_scope_and_not_seen_is_not_zeroed():
    lots = [
        _lot(2, "1", item="Gadget", place="A"),
        _lot(5, "2", item="Gadget", place="B"),  # 范围外：不动
        _lot(3, "3", item="Medpen", place="A"),  # 范围里、这次没看到
        _lot(1, "4", item="Knife", place="A"),
    ]
    lines = [
        _line("Gadget", 4, place="A"),
        _line("Knife", 1, place="A"),
        _line("Gadget", 9, place="B"),  # 看到了但不在范围里：不算
        SnapshotLine(item_key=None, qty=count(1), place_id="A", raw_name="认不出"),
    ]
    r = diff.reconcile(lines, lots, scope=["A"])
    assert [(d.key[0], d.key[4], d.before, d.after) for d in r.changes] == [
        ("Gadget", "A", count(2), count(4))
    ]
    assert [k[0] for k in r.same] == ["Knife"]
    assert [(d.key[0], d.before, d.after) for d in r.not_seen] == [
        ("Medpen", count(3), count(0))
    ]
    assert [u.raw_name for u in r.unknown] == ["认不出"]


# ---------------------------------------------------------------- 命令指纹


def test_digest_ignores_op_id_and_tracks_content():
    a = C.TakeOut(op_id="x", lot_ids=("1",), qty=count(3), reason="卖了")
    b = C.TakeOut(op_id="y", lot_ids=("1",), qty=count(3), reason="卖了")
    c = C.TakeOut(op_id="x", lot_ids=("1",), qty=count(4), reason="卖了")
    assert C.digest(a) == C.digest(b) != C.digest(c)
    assert C.digest(C.SplitLot(op_id="x", lot_id="1", qty=count(3))) != C.digest(a)
    assert C.as_dict(a)["qty"] == {"amount": "3", "unit": "count"}


# ---------------------------------------------------------------- 边界


def test_inventory_package_imports_only_itself_and_stdlib():
    """领域层不引用别的领域、业务层、界面、存储（import-linter 的 inventory-independent 本机没装时也能拦）"""
    root = Path(__file__).resolve().parent.parent / "astral_toolkit" / "inventory"
    bad = []
    for p in sorted(root.glob("*.py")):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level >= 2 or (
                    node.level == 0 and mod.startswith("astral_toolkit")
                ):
                    bad.append(f"{p.name}: {'.' * node.level}{mod}")
            elif isinstance(node, ast.Import):
                bad += [
                    f"{p.name}: {a.name}"
                    for a in node.names
                    if a.name.startswith("astral_toolkit")
                ]
    assert bad == [], bad
