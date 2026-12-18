"""会话标题生成规则。"""

from __future__ import annotations

TITLE_MAX_LENGTH = 30


def make_title(text: str) -> str:
    """按首条用户消息生成会话标题：去首尾空格，取前 30 个字符，超出追加省略号。"""
    stripped = text.strip()
    if len(stripped) <= TITLE_MAX_LENGTH:
        return stripped
    return stripped[:TITLE_MAX_LENGTH] + "…"
