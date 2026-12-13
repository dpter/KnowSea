"""时间序列化：统一给 UTC 时间打上时区标记。

数据库（MySQL/SQLite）里的 datetime 都是无时区的 UTC 时间，
直接序列化成 `2026-12-13T05:35:00` 后，浏览器会把它当成本地时间解析，
东八区用户看到的时间因此比实际早 8 小时。

这里在所有 JSON 响应出网关前，把无时区的完整时间戳补上 `Z`（UTC）。
前端 `new Date(...)` 就能按浏览器本地时区正确显示，不需要每个页面各自加偏移。
只处理完整的日期时间字符串，不动普通文本里的日期片段。
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any

from fastapi.responses import JSONResponse

# 只匹配完整的时间戳：2026-12-13T05:35:00 / 2026-12-13T05:35:00.123456 / 空格分隔形式
_NAIVE_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?$"
)


def _attach_utc(value: Any) -> Any:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return value + "Z" if _NAIVE_DATETIME.match(value) else value
    if isinstance(value, dict):
        return {key: _attach_utc(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_attach_utc(item) for item in value]
    return value


class UTCJSONResponse(JSONResponse):
    """把响应里无时区的 UTC 时间标记成 `Z` 后再输出。"""

    def render(self, content: Any) -> bytes:
        return json.dumps(
            _attach_utc(content),
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        ).encode("utf-8")
