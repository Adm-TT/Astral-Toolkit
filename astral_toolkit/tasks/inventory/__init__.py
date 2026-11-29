"""业务层的库存：库存页、盘点、目标都经这里读写库存（新库存 PR1，2026-11-30）。

- legacy.backend(t)：库存门面，现在转给旧的 Trade.inventory；新库存做好后只换这一处
- goal_stock：目标要用的库存（认物品、按优先级分库存、完成时扣料、入库），从 crafting/goals.py 搬来
"""
