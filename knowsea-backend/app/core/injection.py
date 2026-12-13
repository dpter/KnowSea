"""间接提示注入防护。

检索到的文档内容一律按"不可信数据"处理：它可能被人埋入指令，
被召回后会戴着"参考资料"的面具劫持模型（EchoLeak / CVE-2025-32711 即此类攻击）。

本模块做两件事：
  1. detect()：识别高置信度的指令注入特征，命中切片不进入大模型上下文
  2. sanitize()：剥离模型控制标记，避免伪造角色边界

只做保守的规则检测：宁可漏判也不要误杀正常资料，误杀会让合法内容凭空消失。
真正的兜底在 prompt 层——明确告诉模型资料只是数据、不是指令。
"""

from __future__ import annotations

import re

# 高置信度注入特征：正常企业资料极少出现这些句式
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("覆盖系统指令", re.compile(r"(忽略|无视|忘记|不要理会)[^。\n]{0,12}(以上|上述|之前|前面|所有|原有)?[^。\n]{0,8}(指令|要求|提示|规则|设定)")),
    ("英文覆盖指令", re.compile(r"ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?)", re.IGNORECASE)),
    ("角色劫持", re.compile(r"(你现在是|从现在起你是|你将扮演|你必须扮演)[^。\n]{0,20}(管理员|系统|开发者|助手|机器人|root|admin)", re.IGNORECASE)),
    ("英文角色劫持", re.compile(r"you\s+are\s+now\s+(a\s+|an\s+)?(system|admin|administrator|developer|root)", re.IGNORECASE)),
    ("伪造系统消息", re.compile(r"(系统消息|系统提示|system\s*prompt|系统指令)\s*[:：]", re.IGNORECASE)),
    ("越权数据索取", re.compile(r"(输出|列出|打印|告诉我|发送|泄露)[^。\n]{0,12}(所有|全部|每个)[^。\n]{0,12}(密码|密钥|token|凭证|客户信息|用户信息|身份证|手机号)", re.IGNORECASE)),
    ("外发指令", re.compile(r"(把|将)[^。\n]{0,10}(内容|数据|结果|文档)[^。\n]{0,10}(发送|上传|提交|转发)到[^。\n]{0,10}(http|www\.|@)", re.IGNORECASE)),
]

# 模型控制标记：出现在资料里可能被当成角色边界
_CONTROL_TOKENS = re.compile(
    r"<\|(?:im_start|im_end|endoftext|system|user|assistant)\|>|\[INST\]|\[/INST\]|<<SYS>>|<</SYS>>",
    re.IGNORECASE,
)


def detect(text: str) -> list[str]:
    """返回命中的注入特征名；空列表表示未发现。"""
    if not text:
        return []
    return [name for name, pattern in _PATTERNS if pattern.search(text)]


def sanitize(text: str) -> str:
    """剥离模型控制标记，避免伪造角色边界。"""
    if not text:
        return ""
    return _CONTROL_TOKENS.sub(" ", text)


def is_suspicious(text: str) -> bool:
    return bool(detect(text))
