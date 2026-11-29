"""OnlyOffice 演示会话：把随包 demo docx 复制到 MEDIA_ROOT 下的独立沙盒。

**为什么必须是一份副本**：演示要真跑 DS 协同、修订署名与保存回写，但一个字节
都不能碰真实合同/案件文件。每次演示新建一个 32 位 hex 会话目录
（`uuid4().hex`），把 `demo_files/contract-cn-th.docx` 复制成 `contract.docx`，
demo 业务域的取文件 / 保存回写钩子被限定在这个目录里（见 domain_registry）。

**sid 即凭证**：演示路径没有业务 ACL，凭 sid 访问；sid 由 uuid4 生成、不可枚举，
且每次访问都校验「格式 + meta 里的过期时间」，非法 / 过期一律返回 None。
TTL 7200 秒，过期目录由 `manage.py demo_sessions_purge` 清掉。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

DEMO_TTL_SECONDS = 7200

#: 演示身份白名单。key 是 URL 参数 `demo_actor` 的取值，value 是 DS 里显示的名字
#: （也就是修订里的 `w:author`）。只允许这四个虚构人物，绝不接受真实账号。
DEMO_ACTORS: dict[str, str] = {
    "zhang": "张律师（主办）",
    "wang": "王律师（协办）",
    "chen": "陈律师（合伙人）",
    "somchai": "Somchai（泰国顾问）",
}

DEMO_FILE_NAME = "contract.docx"
META_FILE_NAME = "meta.json"
DEMO_SOURCE_FILE = Path(__file__).resolve().parents[1] / "demo_files" / "contract-cn-th.docx"

_SID_RE = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class DemoSession:
    """一次演示会话的元信息（目录路径由 sid 派生，不另存字段）。"""

    sid: str
    created_at: datetime
    expires_at: datetime


def _root() -> Path:
    return Path(settings.MEDIA_ROOT) / "demo-sessions"


def _parse_ts(value: object) -> datetime:
    if not isinstance(value, str):
        raise TypeError("会话时间戳必须是字符串")
    parsed = datetime.fromisoformat(value)
    return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed


def _read_meta(directory: Path) -> dict[str, datetime] | None:
    """读 meta.json；缺失 / 损坏 / 缺字段返回 None（调用方按过期处理）。"""
    try:
        raw = json.loads((directory / META_FILE_NAME).read_text(encoding="utf-8"))
        created_at = _parse_ts(raw["created_at"])
        expires_at = _parse_ts(raw["expires_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"created_at": created_at, "expires_at": expires_at}


def create_session() -> DemoSession:
    """新建会话目录：复制演示合同 + 写 meta.json，返回 sid 与过期时间。"""
    if not DEMO_SOURCE_FILE.is_file():
        raise RuntimeError(f"演示合同模板缺失: {DEMO_SOURCE_FILE}")

    # 每次建会话顺手清一次过期目录：会话有 2h TTL，但没人会记得手工跑清理命令；
    # 失败只记 warning，不能因为「清理失败」把新演示卡住。
    try:
        purge_expired()
    except OSError:
        logger.warning("演示会话过期清理失败（不影响新建）", exc_info=True)

    sid = uuid4().hex
    created_at = timezone.localtime()
    expires_at = created_at + timedelta(seconds=DEMO_TTL_SECONDS)
    directory = _root() / sid
    directory.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(DEMO_SOURCE_FILE, directory / DEMO_FILE_NAME)
    (directory / META_FILE_NAME).write_text(
        json.dumps({"created_at": created_at.isoformat(), "expires_at": expires_at.isoformat()}),
        encoding="utf-8",
    )
    logger.info("已创建 OnlyOffice 演示会话: sid=%s expires_at=%s", sid, expires_at.isoformat())
    return DemoSession(sid=sid, created_at=created_at, expires_at=expires_at)


def session_dir(sid: str) -> Path | None:
    """sid → 会话目录；格式非法、meta 缺失/损坏、已过期一律 None。

    这是演示域的**唯一**有效性闸门：取文件、保存回写、证据读取都先过它，
    避免各处各写一遍「存在且未过期」而漏掉过期判断。
    """
    if not isinstance(sid, str) or _SID_RE.fullmatch(sid) is None:
        return None
    directory = _root() / sid
    meta = _read_meta(directory)
    if meta is None or meta["expires_at"] <= timezone.now():
        return None
    return directory


def contract_path(sid: str) -> Path | None:
    """会话副本文件路径；会话无效 / 过期 / 副本不存在返回 None。"""
    directory = session_dir(sid)
    if directory is None:
        return None
    path = directory / DEMO_FILE_NAME
    return path if path.is_file() else None


def purge_expired() -> int:
    """删除已过期的会话目录，返回删除数。

    meta 缺失/损坏的目录同样删除：会话目录是一次性的，没有可读 meta 就
    无法证明它还有效，留着只会越积越多。
    """
    root = _root()
    if not root.is_dir():
        return 0

    now = timezone.now()
    removed = 0
    for directory in root.iterdir():
        if not directory.is_dir():
            continue
        meta = _read_meta(directory)
        if meta is not None and meta["expires_at"] > now:
            continue
        shutil.rmtree(directory, ignore_errors=True)
        removed += 1
    if removed:
        logger.info("已清理过期 OnlyOffice 演示会话: %d 个", removed)
    return removed
