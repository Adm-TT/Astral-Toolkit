"""目标要用的库存：认物品、挑批次、按优先级把库存分给目标、完成时扣料、入库。

新库存 PR1（2026-11-30）从 crafting/goals.py 原样搬来（只搬家，行为不变）：这几块要读写交易模块的库存，
是业务层的事，放在制造领域里会让制造反过来引用交易和业务层。纯规则（品质下限、单位对不对得上、挑哪几批）
还在 crafting/goals.py，这里用 G.xxx 调。库存一律经 tasks.inventory.backend(t) 读写，不直接碰 Trade.inventory。
"""

from ...crafting import goals as G
from .legacy import backend

RESERVED = "stock_reserved"  # 库存页标了「不给目标用」的行（物品|品质|位置|单位），目标不算它们


def lot_key(item_id, quality, location, unit):
    return f"{item_id}|{quality}|{location}|{unit}"


def reserved_keys(trade):
    try:
        return set(trade.db.get(RESERVED, []) or [])
    except Exception:
        return set()


def stock_lots(trade, include_reserved=False):
    """{物品 id: [[品质下限或 None, 品质显示, 位置, 数量, 单位, 品质键, 物品 id], …]}；uSCU / cSCU 已换算成 SCU。
    库存页标了「不给目标用」的行不算（include_reserved=True 时也算上）"""
    lots = {}
    skip = set() if include_reserved else reserved_keys(trade)
    for line in backend(trade).list_stock():
        k = line.key
        if lot_key(k.item_id, k.quality, k.location, k.unit) in skip:
            continue
        f = G._quality_floor(k.quality)
        label = (
            k.quality.replace("exact:", "品质 ")
            if k.quality.startswith("exact:")
            else ("品质未知" if f is None else k.quality.upper())
        )
        qty = (
            line.quantity / 1e6
            if k.unit == G.USCU
            else line.quantity / 100
            if k.unit == G.CSCU
            else line.quantity
        )
        lots.setdefault(k.item_id, []).append(
            [f, label, k.location, qty, k.unit, k.quality, k.item_id]
        )
    return lots


def local_id(en):
    return "local:" + en


def resolve_all(trade, en, zh=""):
    """材料名 → 库存里可能记着它的所有物品 id（市场上的正式物品 + 本地物品），第一个是能查价的。
    英文名带出来的（英文别名、名字就是它的、本地副本）都算；按中文别名找到的要 matching.alias_ok 认是同一件，或者和英文名
    带出来的哪件同名，才算——中文别名可能是 F8 以前模糊配上时记错的（本体的中文名记到了变体上、原矿的记到了精炼上），
    信了会把别的东西的库存算成「已有」、完成目标时扣错（老大 2026-11-08 定直接修；和盘点 tasks/count 同一条规则）。
    名字就是这个中文名的物品照算"""
    from ...trade.matching import _fold, alias_ok

    ids = []
    if en:
        item = trade.catalog.by_alias(en)
        if item:
            ids.append(item.id)
        ids += _same_name(trade, en)
    if zh:
        same = {_fold(it.name) for iid in ids if (it := trade.catalog.get(iid))}
        ids += [
            i.id
            for i in trade.catalog.all_by_alias(zh)
            if alias_ok(i, zh, en) or _fold(i.name) in same
        ]
        ids += _same_name(trade, zh)
    if trade.catalog.get(local_id(en)):
        ids.append(local_id(en))
    ids = list(dict.fromkeys(ids))
    ids.sort(key=lambda i: i.startswith("local:"))
    return ids


def _same_name(trade, name):
    """名字一字不差（不分大小写）就是 name 的物品 id"""
    return [
        i.id for i in trade.catalog.search(name) if i.name.casefold() == name.casefold()
    ]


def resolve(trade, en, zh=""):
    """能查价的那个物品 id（只有本地物品时返回本地物品；什么都没有返回 None）"""
    ids = resolve_all(trade, en, zh)
    return ids[0] if ids else None


def ensure_item(trade, en, zh=""):
    """确保库存能记这个材料：交易库里没有就建一个本地物品（和 F8 入库时「记成本地物品」一样）"""
    iid = resolve(trade, en, zh)
    if iid:
        return iid
    from ...trade.models import Item

    item = Item(local_id(en), en)
    trade.catalog.upsert([item])
    if zh:
        trade.catalog.add_alias(item.id, zh)
    return item.id


def plan(trade=None, goals=None):
    """按优先级把库存分给每个目标，算出每样还差多少"""
    if trade is None:
        try:
            from ..trade import trade as _t

            trade = _t()
        except Exception:
            from ...trade.console import Trade

            trade = Trade()
    goals = G.load() if goals is None else goals
    pool = stock_lots(trade)
    ids = {}

    def ids_of(alt):
        key = (alt["en"], alt["zh"])
        if key not in ids:
            ids[key] = resolve_all(trade, alt["en"], alt["zh"])
        return ids[key]

    out, total, alloc = [], {}, {}
    for g in goals:
        reqs = G.requirements(g)
        if reqs is None:
            out.append({**g, "missing": True, "rows": [], "progress": 0})
            continue
        rows = []
        for req in reqs:
            best = None
            for n, alt in enumerate(
                req["alts"]
            ):  # 几种材料可选：每种都试拿一下，挑还差最少的
                own = [
                    lot
                    for i in ids_of(alt)
                    for lot in pool.get(i, [])
                    if G.unit_fits(lot, alt["unit"])
                ]
                trial = [lot[:] for lot in own]
                got, used, unknown = G._take(trial, alt["qty"], alt["minq"])
                short = max(0.0, alt["qty"] - got)
                cand = (short / alt["qty"] if alt["qty"] else 0, n)
                if best is None or cand < best[0]:
                    best = (cand, alt, got, used, unknown, own, trial)
            _, alt, got, used, unknown, own, trial = best
            for lot, after in zip(own, trial):  # 真的拿走
                lot[3] = after[3]
            for (
                _loc,
                _q,
                qty,
                _f,
                key,
            ) in used:  # 库存页「目标占用」：每行分给了哪些目标、多少
                if key and qty > 0:
                    a = alloc.setdefault(lot_key(*key), {"qty": 0.0, "goals": []})
                    a["qty"] = round(a["qty"] + qty, 6)
                    if g["title"] not in a["goals"]:
                        a["goals"].append(g["title"])
            iid = (ids_of(alt) or [None])[0]
            wrong = G.other_unit(
                [lot for i in ids_of(alt) for lot in pool.get(i, [])], alt["unit"]
            )
            short = round(max(0.0, alt["qty"] - got), 4)
            rows.append(
                {
                    "slot": req["slot"],
                    "slot_zh": G._slot_zh(req["slot"]),
                    "en": alt["en"],
                    "zh": alt["zh"],
                    "item": iid,
                    "local": bool(iid and iid.startswith("local:")),
                    "need": round(alt["qty"], 4),
                    "have": round(got, 4),
                    "short": short,
                    "unit": alt["unit"],
                    "minq": alt["minq"],
                    "from": [
                        f"{loc}（{q}）{round(qty, 3):g}" for loc, q, qty, *_ in used
                    ],
                    "avg_q": G._avg_quality(used),
                    "unknown": unknown,
                    "other_unit": wrong,
                    "others": [a["zh"] or a["en"] for a in req["alts"] if a is not alt],
                }
            )
            if short > 0:
                t = total.setdefault(
                    (alt["en"], alt["minq"], alt["unit"]),
                    {
                        "en": alt["en"],
                        "zh": alt["zh"],
                        "item": iid if iid and not iid.startswith("local:") else None,
                        "unit": alt["unit"],
                        "minq": alt["minq"],
                        "short": 0.0,
                        "goals": [],
                    },
                )
                t["short"] = round(t["short"] + short, 4)
                t["goals"].append(g["title"])
        progress = (
            sum(min(1.0, r["have"] / r["need"]) if r["need"] else 1.0 for r in rows)
            / len(rows)
            if rows
            else 1.0
        )
        out.append(
            {
                **g,
                "rows": rows,
                "progress": progress,
                "done": all(r["short"] <= 0 for r in rows),
            }
        )
    return {
        "goals": out,
        "shortfall": sorted(total.values(), key=lambda t: t["zh"] or t["en"]),
        "alloc": alloc,
    }


def finish_takes(trade, gid):
    """做完一次这个目标要从库存扣的：[{key: (物品, 品质, 位置, 单位), raw: 库存里的整数, en, zh, qty, unit, place, quality}]。
    按做一次的量、从全部库存里拿（标了「不给目标用」的不拿，品质门槛照算）；材料不够返回 (None, 还差的材料名)"""
    g = next((x for x in G.load() if x["id"] == gid), None)
    if not g:
        raise ValueError("未找到此目标")
    reqs = G.requirements({**g, "times": 1})
    if reqs is None:
        raise ValueError("新数据中已无此兑换或蓝图")
    pool = stock_lots(trade)
    out, short = [], []
    for req in reqs:
        best = None
        for alt in req["alts"]:
            own = [
                lot
                for i in resolve_all(trade, alt["en"], alt["zh"])
                for lot in pool.get(i, [])
                if G.unit_fits(lot, alt["unit"])
            ]
            trial = [lot[:] for lot in own]
            got, used, _unknown = G._take(trial, alt["qty"], alt["minq"])
            if got >= alt["qty"] - 1e-9 and best is None:
                best = (alt, used, own, trial)
        if best is None:
            a0 = req["alts"][0]
            wrong = G.other_unit(
                [
                    lot
                    for i in resolve_all(trade, a0["en"], a0["zh"])
                    for lot in pool.get(i, [])
                ],
                a0["unit"],
            )
            short.append(
                (a0["zh"] or a0["en"])
                + (f"（库存另有 {wrong}，单位对不上，未计入）" if wrong else "")
            )
            continue
        alt, used, own, trial = best
        for lot, after in zip(own, trial):
            lot[3] = after[3]
        for loc, qlabel, qty, _f, key in used:
            item_id, quality, _loc, unit = key
            raw = (
                int(round(qty * 1_000_000))
                if unit == G.USCU
                else int(round(qty * 100))
                if unit == G.CSCU
                else int(round(qty))
            )
            if raw > 0:
                out.append(
                    {
                        "key": key,
                        "raw": raw,
                        "en": alt["en"],
                        "zh": alt["zh"],
                        "qty": round(qty, 6),
                        "unit": "个" if unit == "unit" else "SCU",
                        "place": loc,
                        "quality": qlabel,
                    }
                )
    return (None, short) if short else (out, [])


def finish(trade, gid):
    """目标「做完了」：从库存扣掉做一次用掉的材料（一笔出库，原因「用于制造」，能撤销），次数 -1（做完最后一次就删掉这个目标）"""
    from ...trade.models import StockKey

    takes, short = finish_takes(trade, gid)
    if takes is None:
        raise ValueError("材料不足，无法扣除：" + "、".join(short))
    with G._LOCK:
        g = next(
            (x for x in G._load_strict() if x["id"] == gid), None
        )  # 目标文件现在读得到，等下才敢扣库存
        if g is None:
            raise ValueError("未找到此目标")
        batch = (
            backend(trade).out_many(
                [(StockKey(*t["key"]), t["raw"]) for t in takes],
                reason="用于制造",
                note=g["title"],
                source="目标",
            )
            if takes
            else None
        )
        try:
            if g["times"] > 1:
                G._update(gid, times=g["times"] - 1)
            else:
                G._update(gid, remove=True)
        except Exception as e:
            if batch:  # 目标没记下来：把刚扣的材料退回去，别再点一次就重复扣（审查 2026-10-28）
                try:
                    backend(trade).undo(batch)
                except Exception as u:  # 退也没退成：不能吞掉，不然玩家以为什么都没发生、再点一次就扣两遍
                    raise ValueError(
                        f"目标次数没记上（{e}），刚扣的材料也没能退回（{u}）。"
                        f"请到库存页的记录里核对「{g['title']}」这笔「用于制造」的出库，需要时手动撤销"
                    ) from e
            raise
    return {
        "batch": batch,
        "taken": takes,
        "title": g["title"],
        "left": max(0, g["times"] - 1),
    }


def stock_line(trade, en, zh, qty, unit, quality, location, item_id=None):
    """入库前把一行算清楚（不写库）：返回 (StockKey, 数量)。unit 是「个」「SCU」「uSCU」，SCU 和 uSCU 都按 uSCU 存。
    数量、单位、位置不对就抛 ValueError（盘点确认也用它，审查 2026-10-28 第 8 条）"""
    from ...trade.console import _quality
    from ...trade.models import StockKey

    qty = float(qty)
    import math

    if not math.isfinite(qty):  # inf、nan：比大小全是 False，会一路混过下面的校验
        raise ValueError("数量不对")
    if qty <= 0 or not str(location).strip():
        raise ValueError("数量要大于 0，位置不能空")
    if unit in ("SCU", "uSCU"):
        n, u = int(round(qty * 1_000_000 if unit == "SCU" else qty)), G.USCU
        if n <= 0:
            raise ValueError("最少 1 uSCU")
        if unit == "uSCU" and qty != int(qty):
            raise ValueError("uSCU 要是整数")
    else:
        if qty != int(qty):
            raise ValueError("这个按「个」记，数量要是整数")
        n, u = int(qty), "unit"
    qs = (
        "" if quality is None else str(quality).strip()
    )  # 品质 0 是「没有品质」，不是没填
    q = _quality(qs) if qs else "unknown"
    iid = (
        item_id
        if item_id and trade.catalog.get(item_id)
        else ensure_item(trade, en, zh)
    )  # 全校验过了再建本地物品，被拒的不留下空物品
    return StockKey(iid, q, location.strip(), u), n


def add_stock(
    trade,
    en,
    zh,
    qty,
    unit,
    quality,
    location,
    item_id=None,
    note="",
    source="",
    craft=None,
):
    """入库：unit 是「个」「SCU」「uSCU」。SCU 和 uSCU 都按 uSCU 存（1 SCU = 1,000,000 uSCU）。
    item_id：已经知道是交易库里哪个物品（物品查询里查过价的）就直接用它，不再按名字找。
    note / source：这笔记录的备注、从哪录的（库存页 / F8 / 物品查询 / 目标），仓储记录里显示"""
    from ...trade.models import StockLine

    key, n = stock_line(trade, en, zh, qty, unit, quality, location, item_id=item_id)
    iid, q = key.item_id, key.quality
    with trade.db.connection():  # 预览、确认、备注放进同一个事务：中间别的线程写一笔，这笔入库不会白白报「库存已经变化」（同 S3 15cfbde）
        preview = backend(trade).prepare([StockLine(key, n)], "add")
        batch = backend(trade).commit(preview, allow_duplicate=True)
        if note or source:
            backend(trade).set_note(batch, note=note, source=source)
        if craft:  # 制造出来的东西：各材料槽的品质（1.6.67）
            backend(trade).set_craft(iid, q, craft)
        trade.db.set(
            "last_location", key.location
        )  # 入库成了才记「上次位置」，失败一起回滚
    return iid
