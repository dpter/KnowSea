"""小工具：ID 生成、时间统计。"""

import time
import uuid


def new_id(prefix: str, length: int = 10) -> str:
    """生成可读的短 ID，如 kb-a1b2c3d4e5。"""
    return f"{prefix}-{uuid.uuid4().hex[:length]}"


class Timer:
    """用 with 语句统计耗时（毫秒）。"""

    def __init__(self) -> None:
        self.start = 0.0
        self.end: float | None = None

    @property
    def elapsed_ms(self) -> int:
        # 提前返回（如拒答、无候选）时也能读取已用时间。
        end = self.end if self.end is not None else time.perf_counter()
        return int((end - self.start) * 1000) if self.start else 0

    def __enter__(self) -> "Timer":
        self.end = None
        self.start = time.perf_counter()
        return self

    def __exit__(self, *args) -> None:
        self.end = time.perf_counter()
