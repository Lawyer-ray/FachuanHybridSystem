"""Redis 任务队列管理服务。

提供对 Django Q Redis broker 中排队任务的查看、删除、清空操作。
仅在 Redis broker 激活时可用（即 REDIS_URL 已配置）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

logger = logging.getLogger("apps.core.tasking")


@dataclass
class QueuedTask:
    """从 Redis 队列中反序列化的任务信息。"""

    index: int  # 在所属队列（cluster）里的位置，0-based
    task_id: str
    name: str
    func: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    started: datetime | None
    raw: str  # 原始签名字符串，用于 LREM 定位
    cluster: str = ""  # 所属集群名；多池并列时用它定位队列（见 _get_queue_entries）


def _get_redis_connection() -> Any:
    """获取 Django Q 使用的 Redis 连接。"""
    from django_q.conf import Conf

    if not getattr(Conf, "REDIS", None):
        return None

    import redis

    return redis.Redis.from_url(Conf.REDIS)


def _queue_key(cluster: str) -> str:
    """指定集群名的 Redis 队列 key。"""
    return f"django_q:{cluster}:q"


def _get_queue_key() -> str:
    """获取本池（Conf.CLUSTER_NAME）Redis 队列的 key 名称。"""
    from django_q.conf import Conf

    return _queue_key(str(Conf.CLUSTER_NAME))


def _alt_cluster_names() -> list[str]:
    """Q_CLUSTER 的 ALT_CLUSTERS 里的备用集群名（长任务池等）。

    从 settings 读而不是 Conf：django_q.conf 载入时已把 ALT_CLUSTERS 从它的配置
    副本里 pop 掉，Conf 上根本没这个属性。
    """
    from django.conf import settings

    q_cluster = getattr(settings, "Q_CLUSTER", None)
    if not isinstance(q_cluster, dict):
        return []
    alt_clusters = q_cluster.get("ALT_CLUSTERS")
    if not isinstance(alt_clusters, dict):
        return []
    return [str(name) for name in alt_clusters]


def _get_queue_entries() -> list[tuple[str, str]]:
    """本池 + ALT_CLUSTERS 分池的 (集群名, 队列 key) 列表（先本池，再备用池，去重）。

    长任务单独分池后，队列统计必须把所有池加起来：只看本池时，长任务 qcluster 挂了、
    long 队列堆着几十条，状态卡片却显示深度 0（与 2026-11-20 那次「Redis 堆了 296 条、
    卡片显示 0」是同一类假象）。
    """
    from django_q.conf import Conf

    primary = str(Conf.CLUSTER_NAME)
    entries: list[tuple[str, str]] = [(primary, _queue_key(primary))]
    for name in _alt_cluster_names():
        if name != primary:
            entries.append((name, _queue_key(name)))
    return entries


def is_redis_broker() -> bool:
    """检查当前是否使用 Redis 作为 Django Q broker。"""
    from django_q.conf import Conf

    return bool(getattr(Conf, "REDIS", None))


def get_queue_length() -> int:
    """获取队列中的待处理任务数量（本池 + ALT_CLUSTERS 分池合计）。"""
    conn = _get_redis_connection()
    if conn is None:
        return 0
    return sum(int(conn.llen(key)) for _, key in _get_queue_entries())


def _deserialize_tasks(raw_items: list[Any], *, cluster: str) -> list[QueuedTask]:
    """把一串队列原始条目反序列化成 QueuedTask（解不开的保留占位行）。"""
    from django_q.signing import SignedPackage

    tasks: list[QueuedTask] = []
    for idx, raw_bytes in enumerate(raw_items):
        try:
            raw_str = raw_bytes.decode("utf-8") if isinstance(raw_bytes, bytes) else raw_bytes
            task_dict: dict[str, Any] = SignedPackage.loads(raw_str)
            tasks.append(
                QueuedTask(
                    index=idx,
                    task_id=task_dict.get("id", ""),
                    name=task_dict.get("name", ""),
                    func=task_dict.get("func", ""),
                    args=task_dict.get("args", ()),
                    kwargs=task_dict.get("kwargs", {}),
                    started=task_dict.get("started"),
                    raw=raw_str,
                    cluster=cluster,
                )
            )
        except Exception:
            logger.warning("Failed to deserialize queued task at index %d", idx, exc_info=True)
            tasks.append(
                QueuedTask(
                    index=idx,
                    task_id="(decode error)",
                    name="(decode error)",
                    func="",
                    args=(),
                    kwargs={},
                    started=None,
                    raw="",
                    cluster=cluster,
                )
            )
    return tasks


def list_tasks(limit: int = 200) -> list[QueuedTask]:
    """列出队列中的任务（不移除），跨本池与 ALT_CLUSTERS 分池。

    Args:
        limit: 最多返回的任务数量（所有池合计）

    Returns:
        按入队顺序排列的任务列表；每条带上所属 ``cluster``，``index`` 是该池内的位置
    """
    conn = _get_redis_connection()
    if conn is None:
        return []

    tasks: list[QueuedTask] = []
    for cluster, key in _get_queue_entries():
        remaining = limit - len(tasks)
        if remaining <= 0:
            break
        raw_items = conn.lrange(key, 0, remaining - 1)
        if not raw_items:
            continue
        tasks.extend(_deserialize_tasks(raw_items, cluster=cluster))
    return tasks


def delete_task_by_index(index: int, cluster: str | None = None) -> bool:
    """根据队列位置删除单个任务。

    Redis LREM 通过值匹配删除，所以需要先定位到对应 raw bytes。

    Args:
        index: 任务在队列中的位置（0-based，指该池内部的位置）
        cluster: 所属集群名（``list_tasks()`` 返回的 QueuedTask.cluster）；
            缺省删除本池

    Returns:
        是否成功删除
    """
    conn = _get_redis_connection()
    if conn is None:
        return False

    key = _queue_key(cluster) if cluster else _get_queue_key()
    raw_bytes = conn.lindex(key, index)
    if raw_bytes is None:
        return False

    removed = conn.lrem(key, 1, raw_bytes)
    return bool(removed > 0)


def _delete_ids_in_key(conn: Any, key: str, task_ids: set[str]) -> int:
    """在单个队列里按 task_id 逐条 LREM，返回删除条数。"""
    all_raw = conn.lrange(key, 0, -1)
    if not all_raw:
        return 0

    from django_q.signing import SignedPackage

    removed = 0
    for raw_bytes in all_raw:
        try:
            raw_str = raw_bytes.decode("utf-8") if isinstance(raw_bytes, bytes) else raw_bytes
            task_dict = SignedPackage.loads(raw_str)
        except Exception:
            continue
        if task_dict.get("id") in task_ids:
            removed += int(conn.lrem(key, 1, raw_bytes))

    if removed and int(conn.llen(key)) == 0:
        conn.delete(key)
    return removed


def delete_tasks_by_ids(task_ids: set[str]) -> int:
    """根据 task_id 批量删除任务（跨本池与 ALT_CLUSTERS 分池）。

    策略：读取快照定位匹配项，逐条 LREM 精确移除；不再删 key 重建，
    避免并发入队的新任务被误删、已出队的幸存者被重复推回。

    Args:
        task_ids: 要删除的 task_id 集合

    Returns:
        成功删除的数量
    """
    conn = _get_redis_connection()
    if conn is None:
        return 0
    return sum(_delete_ids_in_key(conn, key, task_ids) for _, key in _get_queue_entries())


def purge_queue() -> int:
    """清空整个队列（本池 + ALT_CLUSTERS 分池）。

    Returns:
        被清除的任务数量（所有池合计）
    """
    conn = _get_redis_connection()
    if conn is None:
        return 0

    total = 0
    for _, key in _get_queue_entries():
        count = int(conn.llen(key))
        if count > 0:
            conn.delete(key)
            total += count
    return total
