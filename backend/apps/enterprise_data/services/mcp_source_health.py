"""外部 MCP 源的可用性闸门：用不了就**跳过**，别让模型反复撞墙。

## 为什么需要这一层

外部源的免费额度会用完、key 会失效、上游会 5xx。这些情况下工具面仍然在
（注册表是启动时快照），于是模型每轮都会再调一次同一个不可用的源：每次一次
网络往返、每次一条同样的错误，最后回答里还会写「实时数据获取失败」——而正确
行为是**立刻跳过**，用能用的工具继续干活。

已有的三套闸门都不覆盖这件事：

| 已有机制 | 粒度 | 行为 |
|:--|:--|:--|
| ``McpApiKeyPool``（``api_key_pool.py``） | **单把 key** | 401 → 该 key 熔断 1h；429 → 2min。多把 key 时只是换下一把 |
| ``McpToolClient._mark_transport_unhealthy`` | provider × 传输 | 10min 内不再尝试 SSE 回退（省一次白撞，不是跳过） |
| ``plugin_tools.check_available`` | 插件**启动时** | 不可用就整块不注册（静态，进程内不变） |

本模块补的是**源级、运行期、自动恢复**的那一层：连续失败到一个阈值，就在
``cache`` 里写一个冷却窗口；窗口内该源的工具**不发网络请求**，直接回一句
可读的「已跳过」；窗口到期自动恢复，不需要人工重启。

## 三种失败各自的处置

| 分类 | 触发 | 冷却 | 理由 |
|:--|:--|--:|:--|
| ``auth`` | key 无效 / 未配置 | 1h | 换 key 也没用，得人去改配置；与 ``McpApiKeyPool`` 的 1h 同口径 |
| ``quota`` | 429 / 额度用完 / 限流 | 10min | 免费额度可能按小时/天刷新，等一会儿再试比硬撞划算 |
| ``transport`` | 超时 / 断连 / 5xx | 3min（**连续** 3 次才计） | 偶发抖动不该停用一个源，连续失败才是真挂 |

业务错误（远端 ``PARAM_INVALID`` 等）**不进**冷却：那是模型参数写错，换个参数
就能成，停用反而把正确答案挡在外面。

## 为什么状态放 ``cache`` 不放进程内存

共享 MCP 是**单进程**没错，但同一个源还会被 Django（工作台、管理命令）调；
放 ``cache``（Redis）才能让「工作台里刚试出 429」也影响 agent 侧，反之亦然。
缓存不可用时一律当「可用」——闸门失效的代价是多重试一次，比整层不可用轻。
"""

from __future__ import annotations

import logging
from typing import Literal

from django.core.cache import cache

from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger(__name__)

#: 冷却时长（秒）。
COOLDOWN_AUTH_SECONDS = 60 * 60
COOLDOWN_QUOTA_SECONDS = 10 * 60
COOLDOWN_TRANSPORT_SECONDS = 3 * 60

#: 传输类失败连续达到这个次数才停用（单次抖动不算）。
TRANSPORT_FAILURE_THRESHOLD = 3

#: 连续失败计数自身也过期：隔很久的失败不该累积。比最长冷却略长即可。
_FAILURE_COUNTER_TTL_SECONDS = COOLDOWN_AUTH_SECONDS

FailureKind = Literal["auth", "quota", "transport"]

_COOLDOWN_BY_KIND: dict[str, int] = {
    "auth": COOLDOWN_AUTH_SECONDS,
    "quota": COOLDOWN_QUOTA_SECONDS,
    "transport": COOLDOWN_TRANSPORT_SECONDS,
}

#: 额度类错误在文案里常见的中文说法。上游没有统一错误码（实测外部源对参数错回
#: ``PARAM_INVALID``，额度错的具体形状未测），只能同时认码与文案。
_QUOTA_HINTS: tuple[str, ...] = (
    "额度",
    "配额",
    "限额",
    "超限",
    "次数已用完",
    "次数不足",
    "quota",
    "rate limit",
    "too many requests",
)


def _cooldown_key(source_name: str) -> str:
    return f"fachuan:mcp_source:cooldown:{source_name}"


def _fails_key(source_name: str) -> str:
    return f"fachuan:mcp_source:fails:{source_name}"


def cooldown_remaining(source_name: str) -> int:
    """该源还要冷却多少秒；``0`` 表示可用。缓存故障按「可用」处理。"""
    try:
        remaining = int(cache.get(_cooldown_key(source_name)) or 0)
    except CACHE_ERRORS:
        return 0
    return max(0, remaining)


def is_available(source_name: str) -> bool:
    """该源现在能不能用（= 不在冷却窗口里）。"""
    return cooldown_remaining(source_name) == 0


def note_success(source_name: str) -> None:
    """一次成功：清掉连续失败计数（冷却窗口不动——它只在冷却期内被查，不会自己续期）。"""
    try:
        cache.delete(_fails_key(source_name))
    except CACHE_ERRORS:
        logger.debug("清理外部源 %s 的失败计数失败（忽略）", source_name)


def note_failure(source_name: str, *, kind: FailureKind) -> int:
    """记一次失败；达到阈值就开冷却窗口。返回本次生效的冷却秒数（0 = 暂不停用）。

    ``transport`` 类需要**连续** ``TRANSPORT_FAILURE_THRESHOLD`` 次才停用：偶发
    超时停用一个源，等于把一次抖动放大成一次能力缺失。
    """
    if kind not in _COOLDOWN_BY_KIND:
        return 0
    try:
        if kind == "transport":
            failures = int(cache.get(_fails_key(source_name)) or 0) + 1
            cache.set(_fails_key(source_name), failures, timeout=_FAILURE_COUNTER_TTL_SECONDS)
            if failures < TRANSPORT_FAILURE_THRESHOLD:
                return 0
        seconds = _COOLDOWN_BY_KIND[kind]
        cache.set(_cooldown_key(source_name), seconds, timeout=seconds)
    except CACHE_ERRORS:
        logger.debug("记录外部源 %s 的失败（%s）失败（忽略）", source_name, kind)
        return 0
    logger.warning(
        "外部 MCP 源 %s 进入冷却 %ds（原因：%s）——冷却期内该源工具直接跳过，不再发请求",
        source_name,
        seconds,
        kind,
    )
    return seconds


def clear(source_name: str) -> None:
    """手动解除冷却（admin/测试用）。"""
    try:
        cache.delete(_cooldown_key(source_name))
        cache.delete(_fails_key(source_name))
    except CACHE_ERRORS:
        logger.debug("清除外部源 %s 的冷却状态失败（忽略）", source_name)


def classify_failure(*, code: str, message: str, http_status: int = 0) -> FailureKind | None:
    """把一次失败归到 ``auth`` / ``quota`` / ``transport``；业务错误返回 ``None``。

    判据优先级：错误码 > HTTP 状态 > 文案。**不含 key 的任何内容**。
    """
    normalized_code = (code or "").strip().upper()
    if normalized_code in {"MCP_AUTH_ERROR", "MCP_API_KEY_MISSING"}:
        return "auth"
    if normalized_code == "MCP_RATE_LIMITED" or http_status == 429:
        return "quota"
    if http_status >= 500 or normalized_code in {"MCP_TIMEOUT", "MCP_NETWORK_ERROR", "MCP_TRANSPORT_ERROR"}:
        return "transport"
    lowered = (message or "").lower()
    if any(hint in lowered for hint in _QUOTA_HINTS):
        return "quota"
    return None


def skip_message(display_name: str, seconds: int) -> str:
    """冷却期内直接给模型看的一句话：明确「跳过」+ 还有多久 + 建议怎么办。"""
    minutes = max(1, round(seconds / 60))
    return (
        f"外部数据源「{display_name}」暂不可用（额度/鉴权/连续失败），已跳过，约 {minutes} 分钟后自动恢复。"
        "这次请改用其它工具或已有材料作答，不要重复调用本数据源。"
    )


__all__ = [
    "COOLDOWN_AUTH_SECONDS",
    "COOLDOWN_QUOTA_SECONDS",
    "COOLDOWN_TRANSPORT_SECONDS",
    "TRANSPORT_FAILURE_THRESHOLD",
    "FailureKind",
    "classify_failure",
    "clear",
    "cooldown_remaining",
    "is_available",
    "note_failure",
    "note_success",
    "skip_message",
]
