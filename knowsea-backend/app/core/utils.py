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
        self.elapsed_ms = 0

    def __enter__(self) -> "Timer":
        self.start = time.perf_counter()
        return self

    def __exit__(self, *args) -> None:
        self.elapsed_ms = int((time.perf_counter() - self.start) * 1000)
