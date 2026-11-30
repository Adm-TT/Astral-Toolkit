"""编号：UUIDv7（RFC 9562）。前 48 位是毫秒时间，后面是随机数，所以本机离线也能发号、不会和云端撞，
按字符串排序就是按时间排序（做主键时索引不乱）。Python 3.12 没有自带 uuid7，这里自己拼。"""

import os
import re
import time
import uuid

_UUID7 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


def new_id(now_ms: int | None = None, rand: bytes | None = None) -> str:
    """一个新的 UUIDv7 文字（小写带横线）。now_ms、rand 只给测试用"""
    ms = int(time.time() * 1000) if now_ms is None else now_ms
    if not 0 <= ms < 1 << 48:
        raise ValueError("时间超出 UUIDv7 的范围")
    r = os.urandom(10) if rand is None else rand
    if len(r) != 10:
        raise ValueError("随机数要 10 个字节")
    rand_a = int.from_bytes(r[:2]) & 0x0FFF
    rand_b = int.from_bytes(r[2:]) & ((1 << 62) - 1)
    value = (ms << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return str(uuid.UUID(int=value))


def is_id(text: object) -> bool:
    """是不是一个 UUIDv7 文字（小写带横线）"""
    return isinstance(text, str) and bool(_UUID7.match(text))


def id_time_ms(text: str) -> int:
    """编号里的毫秒时间"""
    return uuid.UUID(text).int >> 80
