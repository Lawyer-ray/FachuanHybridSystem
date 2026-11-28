"""跨 worker 的「本会话正在跑的 detached 轮次」注册表（Redis hash）。

## 为什么需要它

``services/chat/detached.py::running_turns`` 只在**本进程内存**里，而生产是多
worker 部署：断线续跑的那一轮跑在 worker A，律师刷新页面后
``GET /sessions/{id}/background`` 可能落到 worker B——进程内快照读不到，界面于是
显示「后台什么也没跑」，而实际上模型还在花 token。把登记搬进 Redis 之后，任一
worker 都能看见全部在跑的轮次。

## 边界

- **只登记，不调度**：删掉这张表 detached 续跑逐字不变，只是那个视图会少几条。
  登记点因此只有 ``DetachedTurn.hand_off`` 一处、注销在 ``detached._forget`` 一处，
  不散在业务分支里。
- **Redis 不可用 = 视图少一条**（开发环境的 LocMemCache、Redis 抖动）：所有函数
  静默降级为「空」，**绝不抛**。续跑本身跑在进程内，与此表无关，所以这里的失败
  不该变成 500。
- **一张 hash 一张表**：条目数是「全集群同时在跑的断线轮次」（个位数），扫全表按
  ``session_id`` 过滤比再维护一份索引省心——索引本身也是要同步的第二份真相。
- **僵尸自愈**：进程被 kill 时 ``_forget`` 跑不到，条目会留在 hash 里。每行带
  ``started_at``，:func:`reap_stale` 删掉超过 :data:`STALE_AFTER_S` 的那些（正常
  超时由 detached 自己收尾注销，这里只兜「连 finally 都没跑」）；hash 整体还有
  :data:`RUNNING_TTL_S` 作为最后一道闸。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from .chat.detached import DETACHED_TIMEOUT_S

logger = logging.getLogger(__name__)

#: 全集群共用一张表：字段 = ``run_id``，值 = 一行 JSON（见 :func:`register_turn`）。
RUNNING_KEY = "fachuan:running:turns"

#: hash 整体 TTL（秒）。进程被 kill 时无人 ``HDEL``，靠它兜底。
RUNNING_TTL_S = 3600

#: 条目「算尸体」的年龄（秒）= detached 自己的最长存活 + 5 分钟余量。
#:
#: 必须**大于** ``DETACHED_TIMEOUT_S``：正常超时的轮次会先被它自己的收尾注销，
#: 在那之前把条目删掉会让「跑满 29 分钟的一轮」从视图里提前消失。
STALE_AFTER_S = DETACHED_TIMEOUT_S + 300.0

#: 可重试的缓存异常（与 ``event_bus._CACHE_ERRORS`` 同口径：这里失败本来就该降级）。
_CACHE_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError, RuntimeError)
try:  # pragma: no cover - redis 一定装了（RedisCache 依赖），这里只为类型收敛
    from redis.exceptions import RedisError as _RedisError

    _CACHE_ERRORS = (*_CACHE_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass


def _client() -> Any:
    """原生 Redis 客户端（与 event_bus / live_sessions 同源）。

    缓存后端不是 Redis（开发环境 LocMemCache）时返回 ``None``，调用方一律降级为
    空。刻意**延迟 import**：测试经 ``event_bus`` 模块属性打桩，模块级具名导入
    会在 import 时绑死真实函数、让桩静默失效。
    """
    from .event_bus import raw_redis_client

    return raw_redis_client()


def _text(raw: Any) -> str:
    """Bytes / str 统一成 str（原生客户端默认 ``decode_responses=False``）。"""
    return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")


def _parse_entry(raw: Any) -> dict[str, Any] | None:
    """把 hash 的一行 JSON 解成条目；解析不出来返回 ``None``（调用方当尸体处理）。"""
    text = _text(raw)
    if not text:
        return None
    try:
        entry = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(entry, dict):
        return None
    try:
        turn_no = int(entry.get("turn") or 0)
    except (TypeError, ValueError):
        turn_no = 0
    return {
        "run_id": str(entry.get("run_id") or ""),
        "session_id": str(entry.get("session_id") or ""),
        "agent": str(entry.get("agent") or ""),
        "turn": turn_no,
        "started_at": str(entry.get("started_at") or ""),
    }


def _age_seconds(started_at: str, now: datetime) -> float:
    """``started_at`` 到 ``now`` 的秒数；时间戳坏了返回 ``inf``（当尸体）。"""
    try:
        return (now - datetime.fromisoformat(started_at)).total_seconds()
    except (TypeError, ValueError):
        # 坏时间戳 / naive 与 aware 混用：说不出它多老，就当它永远修不好
        return float("inf")


def register_turn(run_id: str, session_id: str, agent: str, turn_no: int, started_at_iso: str) -> None:
    """登记一轮正在跑的 detached 轮次（``DetachedTurn.hand_off`` 是唯一调用点）。

    Args:
        run_id: 运行 id（``{session}:{kind}:{turn}``，同一轮的唯一键）。
        session_id: 会话 id（:func:`list_turns` 的唯一过滤条件）。
        agent: 后端 kind（视图里显示「哪一栏在跑」）。
        turn_no: 轮次号。
        started_at_iso: 开跑的**墙钟** ISO 时刻（前端据此算已跑时长）。

    Redis 不可用或写入失败：静默（只留 debug 日志），不影响续跑。
    """
    client = _client()
    if client is None:
        return
    entry = {
        "run_id": run_id,
        "session_id": session_id,
        "agent": agent,
        "turn": turn_no,
        "started_at": started_at_iso,
    }
    try:
        client.hset(RUNNING_KEY, run_id, json.dumps(entry, ensure_ascii=False))
        # 每次登记都续一遍 hash 的 TTL：只要还有轮次在跑，整张表就不该过期
        client.expire(RUNNING_KEY, RUNNING_TTL_S)
    except _CACHE_ERRORS:
        logger.debug("登记 detached 轮次失败（视图会少一条）run_id=%s", run_id, exc_info=True)


def unregister_turn(run_id: str) -> None:
    """注销一轮（``detached._forget`` 是唯一调用点；幂等）。"""
    client = _client()
    if client is None:
        return
    try:
        client.hdel(RUNNING_KEY, run_id)
    except _CACHE_ERRORS:
        logger.debug("注销 detached 轮次失败（最多留一条僵尸给 reap）run_id=%s", run_id, exc_info=True)


def list_turns(session_id: str) -> list[dict[str, Any]]:
    """本会话在跑的轮次（跨 worker），按开跑时刻升序。

    Returns:
        ``[{run_id, session_id, agent, turn, started_at}]``；形状与
        ``detached.running_turns()`` 的**公共子集**一致（少一个只在本进程有意义的
        ``answer_chars``），合并见 ``services/background.py::_session_turns``。
        Redis 不可用或读失败返回空列表。
    """
    client = _client()
    if client is None:
        return []
    try:
        raw = client.hgetall(RUNNING_KEY)
    except _CACHE_ERRORS:
        logger.debug("读取 detached 轮次注册表失败（视图会少几条）", exc_info=True)
        return []
    turns: list[dict[str, Any]] = []
    for value in raw.values():
        entry = _parse_entry(value)
        if entry is None or entry["session_id"] != session_id:
            continue
        turns.append(entry)
    turns.sort(key=lambda turn: str(turn.get("started_at") or ""))
    return turns


def reap_stale(now: datetime) -> int:
    """删掉 ``started_at`` 超过 :data:`STALE_AFTER_S` 的条目，返回删除条数。

    兜的是「进程被 kill、收尾代码没跑」留下的僵尸：没有它，那些条目会一直挂在
    「后台还有 N 个在跑」上，直到 3600s 的 TTL 到期。时间戳解析不出来的行一并删
    （说不清它多老，就永远修不好）。

    Args:
        now: 当前时刻（墙钟，带时区；由调用方给，测试才好造「过期」）。
    """
    client = _client()
    if client is None:
        return 0
    try:
        raw = client.hgetall(RUNNING_KEY)
    except _CACHE_ERRORS:
        logger.debug("读取 detached 轮次注册表失败（本轮不清理）", exc_info=True)
        return 0
    dead: list[str] = []
    for field, value in raw.items():
        entry = _parse_entry(value)
        if entry is None or _age_seconds(entry["started_at"], now) > STALE_AFTER_S:
            dead.append(_text(field))
    if not dead:
        return 0
    try:
        client.hdel(RUNNING_KEY, *dead)
    except _CACHE_ERRORS:
        logger.debug("清理僵尸 detached 轮次失败（下次再试）", exc_info=True)
        return 0
    return len(dead)
