"""进程内远程接管会话管理器：按用户隔离、闲置 TTL 回收。"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .session import TakeoverSession, is_allowed_takeover_url

logger = logging.getLogger("apps.core")

DEFAULT_IDLE_TTL_SECONDS = 600.0


class TakeoverManager:
    """进程内单例：每个用户最多一个活跃接管会话。"""

    def __init__(self, *, idle_ttl_seconds: float = DEFAULT_IDLE_TTL_SECONDS) -> None:
        self._sessions: dict[int, TakeoverSession] = {}
        self._user_locks: dict[int, threading.Lock] = {}
        self._lock = threading.Lock()
        self._idle_ttl_seconds = float(idle_ttl_seconds)

    def _user_lock(self, user_id: int) -> threading.Lock:
        with self._lock:
            lock = self._user_locks.get(user_id)
            if lock is None:
                lock = threading.Lock()
                self._user_locks[user_id] = lock
            return lock

    def sweep_idle(self, now: float | None = None) -> int:
        """关闭并移除闲置超过 TTL 的会话；返回清理数量。"""
        current = time.monotonic() if now is None else float(now)
        stale: list[TakeoverSession] = []
        with self._lock:
            for user_id, session in list(self._sessions.items()):
                last = float(getattr(session, "last_activity_at", current))
                if current - last > self._idle_ttl_seconds:
                    stale.append(session)
                    self._sessions.pop(user_id, None)
        for session in stale:
            try:
                session.close()
            except (OSError, RuntimeError, ValueError, TimeoutError):
                logger.debug("browser_takeover_sweep_close_error session_id=%s", getattr(session, "session_id", ""))
        return len(stale)

    def start_for_user(
        self,
        user_id: int,
        url: str,
        *,
        cookie_injector: Any = None,
        prepare: Any = None,
    ) -> TakeoverSession:
        # 入口层已校验一次；此处兜底保证任何调用路径都不能绕过白名单（仅 HTTPS 默认端口）
        if not is_allowed_takeover_url(url):
            raise ValueError("URL 不在允许接管的站点白名单内（仅 HTTPS 默认端口）")
        uid = int(user_id)
        self.sweep_idle()
        with self._user_lock(uid):
            old: TakeoverSession | None = None
            with self._lock:
                old = self._sessions.pop(uid, None)
            if old is not None:
                try:
                    old.close()
                except (OSError, RuntimeError, ValueError, TimeoutError):
                    logger.debug("browser_takeover_replace_close_error session_id=%s", old.session_id)
            if cookie_injector is None and prepare is None:
                session = TakeoverSession(user_id=uid, url=url)
            else:
                session = TakeoverSession(
                    user_id=uid,
                    url=url,
                    cookie_injector=cookie_injector,
                    prepare=prepare,
                )
            try:
                session.start(url)
            except BaseException:
                try:
                    session.close()
                except (OSError, RuntimeError, ValueError, TimeoutError):
                    logger.debug("browser_takeover_abort_close_error session_id=%s", session.session_id)
                raise
            with self._lock:
                self._sessions[uid] = session
            return session

    def get_for_user(self, user_id: int, session_id: str) -> TakeoverSession | None:
        self.sweep_idle()
        uid = int(user_id)
        with self._lock:
            session = self._sessions.get(uid)
        if session is None or session.session_id != session_id:
            return None
        return session

    def list_for_user(self, user_id: int) -> list[TakeoverSession]:
        self.sweep_idle()
        uid = int(user_id)
        with self._lock:
            session = self._sessions.get(uid)
        if session is None or getattr(session, "status", "") == "closed":
            return []
        return [session]

    def close_for_user(self, user_id: int, session_id: str) -> bool:
        self.sweep_idle()
        uid = int(user_id)
        with self._lock:
            session = self._sessions.get(uid)
            if session is None or session.session_id != session_id:
                return False
            self._sessions.pop(uid, None)
        try:
            session.close()
        except (OSError, RuntimeError, ValueError, TimeoutError):
            logger.debug("browser_takeover_close_error session_id=%s", session_id)
        return True


_default_manager: TakeoverManager | None = None
_default_manager_lock = threading.Lock()


def get_takeover_manager() -> TakeoverManager:
    """返回进程内单例管理器。"""
    global _default_manager
    with _default_manager_lock:
        if _default_manager is None:
            _default_manager = TakeoverManager()
        return _default_manager


def reset_manager_for_tests() -> None:
    """测试用：丢弃单例（不负责关闭已有会话）。"""
    global _default_manager
    with _default_manager_lock:
        _default_manager = None


__all__ = [
    "DEFAULT_IDLE_TTL_SECONDS",
    "TakeoverManager",
    "get_takeover_manager",
    "reset_manager_for_tests",
]
