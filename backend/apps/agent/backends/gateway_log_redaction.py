"""loopback 网关日志脱敏（安全审计 C-22）。

两个本机 loopback 代理（``codex_gateway`` / ``antigravity_gateway``）把随机路由 token
放在 URL 路径第一段（``/r/<token>/v1/...``）。该 token **等价于上游网关的临时凭据**：
任何能读到日志的本机进程，拿到完整路径即可借代理注入 ``Authorization: Bearer`` 转发
请求。因此 token 与真实 API key 同一口径——**不得进入任何日志或异常文本**。

这里提供统一的文本脱敏：只保留固定的 ``/r/`` 前缀与后续上游路径（如
``/r/<redacted>/v1/chat/completions``），方便排障时认出「打到哪条上游路由」，同时
不泄露路由 token。
"""

from __future__ import annotations

import re

#: ``/r/`` 后的第一段（到下一个 ``/``、空白、引号、``?``、``#`` 为止）是路由 token。
#: 匹配整段而非仅前缀：即使只泄露一部分也不可接受（C-22）。
_ROUTE_TOKEN_RE = re.compile(r"(/r/)[^/\s\"'?#]+")

#: 脱敏后的占位符（固定值，不含 token 任何字符）。
REDACTED_TOKEN = "<redacted>"


def redact_route_token(text: object) -> str:
    """把文本里所有 ``/r/<token>`` 形态的 token 段替换为 ``<redacted>``。

    用于日志消息、格式化后的请求行与异常文本。幂等：已脱敏的文本再次处理不变。
    """
    return _ROUTE_TOKEN_RE.sub(rf"\1{REDACTED_TOKEN}", str(text or ""))


def safe_route_path(path: str) -> str:
    """只返回脱敏后的路径（丢弃 query string，避免 query 里的凭据落日志）。"""
    return redact_route_token((path or "").split("?", 1)[0])


__all__ = ["REDACTED_TOKEN", "redact_route_token", "safe_route_path"]
