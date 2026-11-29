"""「这份文件现在有没有画布开着 / 是谁开着」——一个带 TTL 的在场登记。

## 为什么不能靠数据库里的会话行判断

`EditorSession` 是**持久**的：律师关掉标签页之后那行还在，`updated_at` 可能
只是几分钟前的一次保存。拿它当「画布开着」的证据会长期误判。

前端在 `OfficeView` 就绪时登记、每 30 秒续期、卸载时注销；后端只认 TTL 内的
登记。TTL 取 90 秒 = 3 个心跳周期，容忍一次丢包。

## 这个判断用来做什么

不是「决定写不写盘」，而是「写完盘要不要**同时**下发画布重放」。

- 画布开着 → 写盘 + 下发重放：律师立刻看到修订痕迹长出来，且即使重放失败
  （锚点漂移、插件没握手）磁盘上那份也已经是新的，不会丢。
- 画布没开 → 只写盘：没人需要重放。

**为什么不「画布开着就只写画布」**：重放是有失败率的（插件未握手、原文在编辑
过程中被改过）。只写画布意味着这次 AI 改动飘在内存里，律师一刷新就没了，而且
没有任何报错。落盘兜底的成本是一次原子写，换来的是「绝不因重放失败而丢内容」。

## 名单怎么存

同一个 cache key 存**一份**状态：

    {
        "open": True,
        "members": {"12": {"user_id": 12, "name": "张伟", "at": 1761885600.0}},
    }

- `open` 是**原来那个布尔键**：`is_open()` 只认它，`write_target()` 据此决定
  要不要下发画布重放。它和名单同生共死——只有**最后一人**离开才随 key 一起消失。
- `members` 是名单：`user_id` 做键（字符串，缓存/JSON 的键名只能是字符串），
  值是展示用的 `{user_id, name, at}`，`at` 由服务端盖章。

## 为什么读名单时还要按 `at` 再剔一次过期

key 的 TTL 是**任何一人心跳就续期**。A 掉线、B 还开着时，整个 key 一直活着——
只看 key 有没有过期，掉线的 A 会永久钉在名单里。所以 `list_open()` 还要按每条
自己的 `at` 与 TTL 比一次。

## 已知取舍：读改写会丢更新

`mark_open` / `mark_closed` 都是「读整份 → 改自己那一条 → 写整份」。cache 没有
compare-and-set，两个请求同时进来时，后写的那个会拿旧快照覆盖先写的：两个人同时
打开画布，这一次心跳里可能只留下一个。

不加锁 / 不上事务的理由：这是**展示信号**，不是权限、也不是计数的依据。丢掉的那
条会在下一次心跳（30 秒内）自动补回；为它引入分布式锁，成本与故障面都远大于它
守住的东西。**不要拿这份名单做「有几个人就有几条权限」之类的判断。**
"""

from __future__ import annotations

import time
from typing import Any

from django.core.cache import cache

#: 在场登记有效期（秒）。必须 > 前端心跳间隔，否则健康画布会周期性被判「没开」。
PRESENCE_TTL_SECONDS = 90

_KEY_PREFIX = "doc_workspace:canvas:"

#: 状态里的两个字段名（旧值与名单同住一份状态）
_FIELD_OPEN = "open"
_FIELD_MEMBERS = "members"


def _key(kind: str, owner_id: int | str, subpath: str) -> str:
    return f"{_KEY_PREFIX}{kind}:{owner_id}:{subpath}"


def _now() -> float:
    """盖章用的时钟（epoch 秒）。抽成函数是为了让用例能把时间拨到 TTL 之外。"""
    return time.time()


def _load(kind: str, owner_id: int | str, subpath: str) -> dict[str, Any]:
    """读出可改写的状态。

    旧版本往这个 key 里存的是裸 `user_id`（只有布尔语义、没有名单）：那种值一律
    当「有人开着、名单未知」，能让滚动升级期间的两代进程互相读懂。
    """
    raw = cache.get(_key(kind, owner_id, subpath))
    if isinstance(raw, dict):
        members = raw.get(_FIELD_MEMBERS)
        return {_FIELD_OPEN: True, _FIELD_MEMBERS: dict(members) if isinstance(members, dict) else {}}
    return {_FIELD_OPEN: raw is not None, _FIELD_MEMBERS: {}}


def _store(kind: str, owner_id: int | str, subpath: str, state: dict[str, Any]) -> None:
    cache.set(_key(kind, owner_id, subpath), state, timeout=PRESENCE_TTL_SECONDS)


def mark_open(
    *,
    kind: str,
    owner_id: int | str,
    subpath: str,
    user_id: int | None = None,
    user_name: str = "",
) -> None:
    """登记「我正在看这份文件的画布」（前端就绪时调，之后按心跳续期）。

    `user_id` / `user_name` 只用于名单展示；不给 `user_id` 时只续期布尔键，
    名单不动（老调用方就是这样）。
    """
    state = _load(kind, owner_id, subpath)
    state[_FIELD_OPEN] = True
    if user_id is not None:
        state[_FIELD_MEMBERS][str(user_id)] = {"user_id": user_id, "name": user_name, "at": _now()}
    _store(kind, owner_id, subpath, state)


def mark_closed(
    *,
    kind: str,
    owner_id: int | str,
    subpath: str,
    user_id: int | None = None,
) -> None:
    """注销。

    - 带 `user_id`：只撤掉这一位，名单**空了才**删 key（否则 `is_open` 会在还有
      别人开着的时候翻成 False，写盘就不再下发画布重放）；
    - 不带 `user_id`：整份清掉（老调用方只知道布尔，没有名单可撤）。
    """
    key = _key(kind, owner_id, subpath)
    if user_id is None:
        cache.delete(key)
        return
    state = _load(kind, owner_id, subpath)
    state[_FIELD_MEMBERS].pop(str(user_id), None)
    if not state[_FIELD_MEMBERS]:
        cache.delete(key)
        return
    _store(kind, owner_id, subpath, state)


def is_open(*, kind: str, owner_id: int | str, subpath: str) -> bool:
    return cache.get(_key(kind, owner_id, subpath)) is not None


def list_open(*, kind: str, owner_id: int | str, subpath: str) -> list[dict[str, Any]]:
    """当前名单 `[{user_id, name}]`，按登记先后排。

    读时剔过期（见模块 docstring）：key 活着不等于里面每个人都还活着。
    """
    state = _load(kind, owner_id, subpath)
    cutoff = _now() - PRESENCE_TTL_SECONDS
    alive = [
        member
        for member in state[_FIELD_MEMBERS].values()
        if isinstance(member, dict) and float(member.get("at") or 0) >= cutoff
    ]
    alive.sort(key=lambda member: float(member.get("at") or 0))
    return [{"user_id": member.get("user_id"), "name": member.get("name") or ""} for member in alive]


def snapshot_state() -> dict[str, Any]:
    """诊断用：当前有哪些画布登记在案（Admin/排查用，不进业务路径）。"""
    return {"ttl_seconds": PRESENCE_TTL_SECONDS}
