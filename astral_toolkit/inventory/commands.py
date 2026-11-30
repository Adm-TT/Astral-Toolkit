"""写命令：玩家每一个动作一个数据类，都带操作号 op_id（UUIDv7，界面或 AT 生成）。

同一个 op_id 重发（双击、断网重试）只做一次：用例层（PR4）先查回执，做过就原样返回上次的结果；
同号但内容不一样就报 OpConflict。内容一不一样看 digest()：命令按固定格式编成文字再算 SHA-256。
"""

import hashlib
import json
from dataclasses import dataclass, fields
from enum import Enum
from typing import Any

from .model import Purpose, SourceKind
from .qty import Qty


@dataclass(frozen=True)
class Command:
    op_id: str


@dataclass(frozen=True)
class AddLot(Command):
    """入库：新建一批（从「外面」挪进来）"""

    item_key: str
    qty: Qty
    place_id: str
    owner_id: str
    holder_id: str
    source: SourceKind = SourceKind.MANUAL
    source_ref: str = ""
    quality: int | None = None
    spec_hash: str | None = None
    note: str = ""


@dataclass(frozen=True)
class TakeOut(Command):
    """出库：从这几种版本里按规则扣（rules.pick_lots）；lot_ids 为空时由用例层按物品找"""

    lot_ids: tuple[str, ...]
    qty: Qty
    reason: str = ""
    note: str = ""


@dataclass(frozen=True)
class SetQuantity(Command):
    """改成多少（玩家手改、盘点照实记）"""

    lot_id: str
    qty: Qty
    note: str = ""


@dataclass(frozen=True)
class MoveLot(Command):
    """挪地方：整批挪改地点；挪一部分先拆再挪"""

    lot_id: str
    qty: Qty
    to_place: str
    note: str = ""


@dataclass(frozen=True)
class SplitLot(Command):
    lot_id: str
    qty: Qty


@dataclass(frozen=True)
class MergeLots(Command):
    into_id: str
    from_id: str


@dataclass(frozen=True)
class SetQuality(Command):
    lot_id: str
    quality: int | None
    spec_hash: str | None = None


@dataclass(frozen=True)
class TransferOwner(Command):
    """换货主（交给舰队、卖掉）"""

    lot_id: str
    owner_id: str


@dataclass(frozen=True)
class ChangeHolder(Command):
    """换保管人（交给另一个游戏 ID）"""

    lot_id: str
    holder_id: str


@dataclass(frozen=True)
class Reserve(Command):
    lot_id: str
    qty: Qty
    purpose: Purpose
    ref: str = ""


@dataclass(frozen=True)
class Release(Command):
    reservation_id: str


@dataclass(frozen=True)
class VoidLot(Command):
    """作废（撤销一笔已经上云的入库）"""

    lot_id: str


@dataclass(frozen=True)
class Undo(Command):
    """撤销另一次操作：记反向的流水，不删原来的"""

    target_op_id: str


def _plain(value: Any) -> Any:
    if isinstance(value, Qty):
        return {"amount": str(value.amount), "unit": value.unit.value}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, float):
        raise TypeError("命令里不许有浮点数")
    return value


def digest(cmd: Command) -> str:
    """命令内容的指纹：类型名 + 除 op_id 外的字段，键排序、紧凑 JSON，SHA-256。
    数量写成文字，免得大整数在别的语言里丢精度"""
    body = {f.name: getattr(cmd, f.name) for f in fields(cmd) if f.name != "op_id"}
    data = {"type": type(cmd).__name__, "body": _plain(body)}
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def as_dict(cmd: Command) -> dict[str, Any]:
    """给回执、待上传存的样子"""
    body = {f.name: getattr(cmd, f.name) for f in fields(cmd)}
    return {"type": type(cmd).__name__, **_plain(body)}
