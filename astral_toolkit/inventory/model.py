"""新库存的数据：批次、流水、占用、地点、游戏 ID、快照。都是不可变的数据类，改的时候用 replace 出一份新的。

字段对应表结构方案里的表（lots、moves、reservations、places、game_ids、snapshots / snapshot_lines），
存储层（PR3）照这些字段建表。
"""

from dataclasses import dataclass, field
from enum import StrEnum

from .qty import Qty, Unit


class PlaceKind(StrEnum):
    STATION = "station"  # 空间站
    CITY = "city"  # 城市
    SHIP = "ship"  # 船（货舱）
    BODY = "body"  # 角色身上（背包、护甲）
    CUSTOM = "custom"  # 玩家自己起名的地方
    VIRTUAL = "virtual"  # 虚拟地点：货从这里来、到这里去，不是真放东西的地方


# 虚拟地点（照 Odoo 双重记账：货只在地点之间挪，入库是从「外面」挪进来）。编号固定，每个库都有
OUTSIDE = "virtual:outside"  # 外面：手动入库、买来的
PRODUCED = "virtual:produced"  # 活动产出
CONSUMED = "virtual:consumed"  # 用掉了、卖了、交出去了
COUNT_DIFF = "virtual:count_diff"  # 盘点差额
LEGACY = "virtual:legacy"  # 从旧库存迁移
VIRTUAL_PLACES = (OUTSIDE, PRODUCED, CONSUMED, COUNT_DIFF, LEGACY)


class LotState(StrEnum):
    ACTIVE = "active"  # 在
    GONE = "gone"  # 没了（用完、交出去了），数量是 0
    VOID = "void"  # 作废（当初就不该有），不进任何统计


class SourceKind(StrEnum):
    MANUAL = "manual"  # 手动入库
    F8 = "f8"  # F8 看物品时入库
    COUNT = "count"  # 盘点
    ACTIVITY = "activity"  # 活动产出
    TRADE = "trade"  # 交易得来
    SPLIT = "split"  # 从别的批拆出来
    LEGACY = "legacy"  # 旧库存迁移
    CLOUD = "cloud"  # 云端拉下来的


class MoveKind(StrEnum):
    IN = "in"  # 入库
    OUT = "out"  # 出库
    MOVE = "move"  # 挪地方
    SET = "set"  # 改数量
    SPLIT = "split"  # 拆出去 / 拆出来
    MERGE = "merge"  # 并进来 / 并出去
    COUNT = "count"  # 盘点修正
    PRODUCED = "produced"  # 活动产出
    LEGACY = "legacy"  # 迁移
    UNDO = "undo"  # 撤销（反向的一笔）
    VOID = "void"  # 作废


class Purpose(StrEnum):
    GOAL = "goal"  # 目标
    LISTING = "listing"  # ATA 在售
    PROMISED = "promised"  # 已答应买家
    ACTIVITY = "activity"  # 活动待分配
    KEEP = "keep"  # 自己留着（旧「不给目标用」）


class ResState(StrEnum):
    HELD = "held"  # 占着
    FULFILLED = "fulfilled"  # 已兑现
    RELEASED = "released"  # 已放开


class ManagedBy(StrEnum):
    LOCAL = "local"
    CLOUD = "cloud"  # 归云端管：本机不能改也不能撤


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    kind: PlaceKind
    parent_id: str | None = None
    game_key: str | None = None  # place_registry.pid；虚拟地点和自起名的没有
    bin: str = ""  # 仓位说明（只留在本机）
    capacity: Qty | None = None  # 船货舱容量（uSCU）；没有就不显示「已用 / 容量」


@dataclass(frozen=True)
class GameId:
    id: str
    party_id: str  # 属于哪个主体（我 / 舰队 / 店）
    handle: str  # 游戏 ID，玩家自己填
    is_main: bool = False


@dataclass(frozen=True)
class Lot:
    """一批货：同一物品、同一品质版本、同一来源"""

    id: str  # 批次号，UUIDv7
    item_key: str  # 游戏数据的 item_id；旧库对不上的是 legacy: 开头、待核
    qty: Qty
    place_id: str
    owner_id: str  # 是谁的（主体）
    holder_id: str  # 在谁那儿（游戏 ID）
    source: SourceKind
    source_ref: str = ""  # 来源号：活动号、盘点号、操作号
    quality: int | None = None  # 门面品质 0–1000，说明框上显示的那个数；没有就空
    spec_hash: str | None = None  # 制造槽品质细节的指纹（rules.spec_hash 算）
    parent_id: str | None = None  # 从哪批拆出来
    state: LotState = LotState.ACTIVE
    rev: int = 1  # 本机每改一次加 1
    cloud_version: int | None = None  # 最后一次从云端拿到的版本号；没上过云是空
    needs_review: bool = False  # 待核：物品认不准、地点认不出

    @property
    def unit(self) -> Unit:
        return self.qty.unit

    @property
    def uploaded(self) -> bool:
        return self.cloud_version is not None


@dataclass(frozen=True)
class Move:
    """一笔流水：一批货的一次变动。只加不改"""

    id: str
    op_id: str  # 哪一次操作（玩家点一次确认 = 一次操作，可能有好几笔）
    lot_id: str
    delta: int  # 这批货变了多少（带正负，单位同批次）
    unit: Unit
    from_place: str
    to_place: str
    kind: MoveKind
    qty_after: int  # 这笔之后这批还有多少
    at_ms: int
    undo_of: str | None = None  # 撤销的是哪一次操作


@dataclass(frozen=True)
class Reservation:
    id: str
    lot_id: str
    qty: Qty
    purpose: Purpose
    ref: str = ""  # 对应的目标号、挂单号、活动号
    state: ResState = ResState.HELD
    managed_by: ManagedBy = ManagedBy.LOCAL
    rev: int = 1


@dataclass(frozen=True)
class SnapshotLine:
    """一眼里认出的一格（或几格合起来）"""

    item_key: str | None  # 认不出是空
    qty: Qty
    place_id: str  # 在哪看到的
    quality: int | None = None
    spec_hash: str | None = None
    raw_name: str = ""  # 认出来的原文


@dataclass(frozen=True)
class Snapshot:
    """看一眼：整屏盘点一次，或活动开始 / 结束。scope 是这次真正看到的地点，只改这些地方"""

    id: str
    kind: str  # count / activity_start / activity_end
    scope: frozenset[str]
    lines: tuple[SnapshotLine, ...] = field(default_factory=tuple)
    at_ms: int = 0
