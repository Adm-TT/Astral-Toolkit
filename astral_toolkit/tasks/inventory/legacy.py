"""库存门面的旧实现：原样转给交易模块的 Trade.inventory（新库存 PR1，2026-11-30）。

业务层读写库存一律走 backend(t)，不再直接碰 t.inventory。新库存做好以后，在 backend() 里换成新实现，
调用方不用再改。这里只转发、不加规则，方法名和参数照旧（库存页、盘点、目标用到的全部在这）。
"""

from typing import Any


class LegacyBackend:
    """旧库存（trade/inventory.Inventory）的一层薄壳"""

    def __init__(self, trade: Any):
        self._inv = trade.inventory

    # 读
    def list_stock(self, query=""):
        return self._inv.list_stock(query)

    def history(self):
        return self._inv.history()

    def last_changes(self):
        return self._inv.last_changes()

    def craft_map(self):
        return self._inv.craft_map()

    def revision(self):
        return self._inv.revision()

    def quantity_of(self, key):
        return self._inv._quantity_of(key)

    # 写
    def prepare(self, lines, mode, image_hash=None):
        return self._inv.prepare(lines, mode, image_hash=image_hash)

    def commit(self, preview, allow_duplicate=False):
        return self._inv.commit(preview, allow_duplicate=allow_duplicate)

    def set_note(self, batch, note="", reason="", source=""):
        return self._inv.set_note(batch, note=note, reason=reason, source=source)

    def set_craft(self, item_id, quality, slots):
        return self._inv.set_craft(item_id, quality, slots)

    def out(self, key, quantity, reason="", note="", source=""):
        return self._inv.out(key, quantity, reason=reason, note=note, source=source)

    def out_many(self, items, reason="", note="", source=""):
        return self._inv.out_many(items, reason=reason, note=note, source=source)

    def set_quantity(self, key, quantity, note="", source="", mode="set"):
        return self._inv.set_quantity(
            key, quantity, note=note, source=source, mode=mode
        )

    def move(self, key, destination, quantity, note="", source=""):
        return self._inv.move(key, destination, quantity, note=note, source=source)

    def relocate(self, location, destination, note=""):
        return self._inv.relocate(location, destination, note=note)

    def requality(self, key, quality, note=""):
        return self._inv.requality(key, quality, note=note)

    def normalize_locations(self, canon, backup=None, note="", source="AT"):
        return self._inv.normalize_locations(
            canon, backup=backup, note=note, source=source
        )

    def apply_count(self, targets, revision, source="盘点"):
        return self._inv.apply_count(targets, revision, source=source)

    def undo(self, batch_id):
        return self._inv.undo(batch_id)


def backend(trade: Any) -> LegacyBackend:
    """这个交易库对应的库存门面。现在是旧实现；切到新库存时只改这里"""
    return LegacyBackend(trade)
