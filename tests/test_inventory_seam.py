"""新库存 PR1：业务层读写库存只走 tasks.inventory 的门面（换新库存时只改门面一处）。"""

import ast
from pathlib import Path

TASKS = Path(__file__).resolve().parent.parent / "astral_toolkit" / "tasks"
ALLOWED = {TASKS / "inventory" / "legacy.py"}  # 门面的旧实现本身


def _inventory_uses(path: Path) -> list[int]:
    """`xxx.inventory.yyy` 这种直接碰 Trade.inventory 的写法出现在哪几行"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "inventory"
    ]


def test_tasks_reach_inventory_only_through_backend():
    bad = {
        str(p.relative_to(TASKS)): lines
        for p in sorted(TASKS.rglob("*.py"))
        if p not in ALLOWED and (lines := _inventory_uses(p))
    }
    assert not bad, (
        f"业务层直接碰了 Trade.inventory，改成 tasks.inventory.backend(t)：{bad}"
    )


def test_crafting_goals_has_no_stock_access():
    """crafting/goals.py 只留纯规则：不再拿着交易库读写库存"""
    src = (TASKS.parent / "crafting" / "goals.py").read_text(encoding="utf-8")
    assert ".inventory" not in src and "..trade" not in src and "..tasks" not in src
