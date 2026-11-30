"""库存规则不满足时抛的错。每种一个固定代号（code），接口层照代号回给界面和云端，不靠文字判断。"""


class InventoryError(ValueError):
    """库存规则不满足。message 是给玩家看的一句中文"""

    code = "inventory_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class BadQuantity(InventoryError):
    """数量不对：负数、小数位太多、不是数、单位不一样的两个数相加减"""

    code = "bad_quantity"


class NotEnough(InventoryError):
    """要拿的比能拿的多"""

    code = "not_enough"


class NotFound(InventoryError):
    """批次、占用、地点找不到"""

    code = "not_found"


class WrongState(InventoryError):
    """状态不对：批次已经没了或作废了、占用已经放开了"""

    code = "wrong_state"


class ForeignLot(InventoryError):
    """别人的货（已经上云、货主不是本机）：本机只读"""

    code = "foreign_lot"


class CloudManaged(InventoryError):
    """归云端管的占用（ATA 在售）：本机不能改也不能撤"""

    code = "cloud_managed"


class MergeRefused(InventoryError):
    """这两批不能并：版本、地点、货主、保管人不一样，或者上过云、有占用"""

    code = "merge_refused"


class OpConflict(InventoryError):
    """同一个操作号带了不一样的内容（重发应当一字不差）"""

    code = "op_conflict"
