"""领域需要外面提供的东西：存储、一次事务、时钟、云端。这里只写接口（Protocol），实现在
infrastructure/inventory_store（PR3）和 infrastructure/ata_client（等 ATA 接口说明出来）。

用例层（tasks/inventory，PR4）一次动作一个事务：

    with uow:
        done = uow.operations.get(cmd.op_id)   # 做过就原样返回
        ...读、调 rules、写流水、改批次、写待上传、写回执...
        uow.commit()

测试用内存里的假实现，换上就能跑，不用真库。
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from .model import Lot, Move, Place, Reservation


class LotRepo(Protocol):
    def get(self, lot_id: str) -> Lot | None: ...
    def by_item(self, item_key: str) -> list[Lot]: ...
    def at_places(self, place_ids: Iterable[str]) -> list[Lot]: ...
    def add(self, lot: Lot) -> None: ...
    def update(self, lot: Lot) -> None: ...


class MoveRepo(Protocol):
    """流水：只有 append，没有改和删"""

    def append(self, move: Move) -> None: ...
    def for_lot(self, lot_id: str) -> list[Move]: ...
    def for_op(self, op_id: str) -> list[Move]: ...
    def page(self, offset: int, limit: int) -> tuple[list[Move], int]: ...


class ReservationRepo(Protocol):
    def get(self, res_id: str) -> Reservation | None: ...
    def for_lots(self, lot_ids: Iterable[str]) -> list[Reservation]: ...
    def add(self, res: Reservation) -> None: ...
    def update(self, res: Reservation) -> None: ...


class PlaceRepo(Protocol):
    def get(self, place_id: str) -> Place | None: ...
    def all(self) -> list[Place]: ...


@dataclass(frozen=True)
class Receipt:
    """一次操作做完的回执：同号重发直接回它"""

    op_id: str
    digest: str
    result: dict[str, Any]
    at_ms: int


class OperationRepo(Protocol):
    def get(self, op_id: str) -> Receipt | None: ...
    def record(self, receipt: Receipt) -> None: ...


class Outbox(Protocol):
    """待上传：和数据改动在同一个事务里写，后台再慢慢发"""

    def add(self, op_id: str, kind: str, payload: dict[str, Any]) -> None: ...


class UnitOfWork(Protocol):
    lots: LotRepo
    moves: MoveRepo
    reservations: ReservationRepo
    places: PlaceRepo
    operations: OperationRepo
    outbox: Outbox

    def __enter__(self) -> "UnitOfWork": ...
    def __exit__(self, *exc: object) -> None: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...


class Clock(Protocol):
    def now_ms(self) -> int: ...


@dataclass(frozen=True)
class CloudResult:
    ok: bool
    code: str = ""  # 云端的错误代号：uid_taken / unknown_item / op_conflict / lot_in_use / version_conflict / offline
    body: dict[str, Any] | None = None


class CloudPort(Protocol):
    """和 ATA 同步。照 ATA 11-26 的答复：写请求都带 Idempotency-Key = op_id；往下拉按序号。
    接口说明出来以前只有这几个名字，没有实现"""

    def push(self, op_id: str, change: dict[str, Any]) -> CloudResult: ...
    def pull(
        self, after_seq: int, limit: int
    ) -> tuple[Sequence[dict[str, Any]], int, bool]: ...
    def report_count(
        self, op_id: str, lot_uid: str, qty: str, version: int
    ) -> CloudResult: ...
    def void(self, op_id: str, lot_uid: str) -> CloudResult: ...
