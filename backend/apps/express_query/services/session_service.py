"""快递查询会话（扫码登录态）的解析、加锁与状态维护。"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.utils import timezone

from apps.core.tasking import submit_task
from apps.express_query.models import ExpressSession, ExpressSessionStatus

if TYPE_CHECKING:
    from collections.abc import Iterator

    from apps.express_query.models import ExpressQueryTask
    from apps.organization.models import Lawyer

logger = logging.getLogger("apps.express_query")

#: 会话锁的过期时间（秒）。单次查询 600s 上限，留一点余量。
SESSION_LOCK_TTL: int = 700


class SessionUnavailableError(Exception):
    """当前律师没有可用的登录会话。"""


def get_or_create_session(lawyer: Lawyer, carrier_type: str) -> ExpressSession:
    """取该律师在某承运商下的会话记录（不存在则创建空会话）。"""
    session, _created = ExpressSession.objects.get_or_create(
        lawyer=lawyer,
        carrier_type=carrier_type,
        defaults={"status": ExpressSessionStatus.EMPTY},
    )
    return session


def resolve_session(task: ExpressQueryTask) -> ExpressSession | None:
    """解析任务应使用的会话。

    会话归属任务的创建人；创建人为空的历史任务回退到默认共享目录（None）。
    """
    lawyer = task.created_by
    if lawyer is None:
        logger.info("任务无创建人，回退到共享 profile 目录", extra={"task_id": task.id})
        return None

    return get_or_create_session(lawyer, task.carrier_type)


def _lock_key(session_id: int) -> str:
    return f"express_query:session_lock:{session_id}"


@contextmanager
def session_lock(session: ExpressSession | None) -> Iterator[None]:
    """同一会话串行化，避免两个任务同时操作同一浏览器导致 Cookie 互踩。

    拿不到锁直接抛错，由调用方把任务转入等待，而不是无限排队。
    """
    if session is None:
        yield
        return

    key = _lock_key(session.id)
    acquired = cache.add(key, "1", timeout=SESSION_LOCK_TTL)
    if not acquired:
        raise SessionUnavailableError("该账号正在被其他任务使用，请稍后重试")

    try:
        yield
    finally:
        try:
            cache.delete(key)
        except Exception:
            logger.debug("释放会话锁失败（已忽略）", exc_info=True)


def mark_login_success(session: ExpressSession) -> None:
    """扫码成功后标记会话可用。"""
    now = timezone.now()
    session.status = ExpressSessionStatus.ACTIVE
    session.last_login_at = now
    session.last_verified_at = now
    session.last_error = ""
    session.save(update_fields=["status", "last_login_at", "last_verified_at", "last_error", "updated_at"])
    logger.info("会话已激活", extra={"session_id": session.id, "carrier": session.carrier_type})


def mark_login_expired(session: ExpressSession, reason: str = "") -> None:
    """标记会话失效，等待重新扫码。"""
    session.status = ExpressSessionStatus.EXPIRED
    session.last_error = reason[:255]
    session.save(update_fields=["status", "last_error", "updated_at"])
    logger.info("会话已失效", extra={"session_id": session.id, "reason": reason})


def mark_verified(session: ExpressSession) -> None:
    """确认会话仍然有效。"""
    session.last_verified_at = timezone.now()
    session.save(update_fields=["last_verified_at", "updated_at"])


def _safe_profile_key(profile_key: str) -> str:
    """与 get_express_profile 同款 safe_key 过滤，防目录穿越。"""
    safe_key = "".join(ch for ch in str(profile_key or "") if ch.isalnum() or ch in "_-")
    if not safe_key or safe_key != str(profile_key):
        raise ValueError("profile_key 非法")
    return safe_key


def storage_state_path(profile_key: str) -> Path:
    """会话登录态 storage_state.json 的路径（与浏览器 profile 目录同级）。"""
    from apps.core.services.browser.profiles import get_express_profile

    safe_key = _safe_profile_key(profile_key)
    profile = get_express_profile(safe_key)
    base_dir = Path(str(profile.user_data_dir or "")).parent
    return base_dir / safe_key / "storage_state.json"


def save_session_storage_state(profile_key: str, state: dict[str, Any]) -> Path:
    """原子写 storage_state.json（临时文件 + os.replace，0600）。"""
    path = storage_state_path(profile_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".storage_state.", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except (OSError, TypeError, ValueError):
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def load_session_storage_state_exists(profile_key: str) -> bool:
    """storage_state.json 是否已落盘。"""
    try:
        return storage_state_path(profile_key).is_file()
    except ValueError:
        return False


def delete_session_storage_state(profile_key: str) -> None:
    """删除已落盘的 storage_state.json（不存在则忽略）。"""
    try:
        storage_state_path(profile_key).unlink(missing_ok=True)
    except (OSError, ValueError):
        logger.debug("删除 storage_state 失败（已忽略）", exc_info=True)


def mark_login_success_by_id(session_id: int) -> None:
    """按 id 标记登录成功（供无头接管后台协程用，避免跨线程持有模型实例）。"""
    session = ExpressSession.objects.filter(id=session_id).first()
    if session is not None:
        mark_login_success(session)


def mark_login_expired_by_id(session_id: int, reason: str = "") -> None:
    """按 id 标记会话失效（供无头接管后台协程用）。"""
    session = ExpressSession.objects.filter(id=session_id).first()
    if session is not None:
        mark_login_expired(session, reason)


def enqueue_login_helper(lawyer_id: int, carrier_type: str) -> None:
    """投递一个「打开浏览器等扫码」的后台任务。"""
    submit_task(
        "apps.express_query.tasks.open_login_browser_task",
        lawyer_id,
        carrier_type,
        task_name="express_open_login",
    )
