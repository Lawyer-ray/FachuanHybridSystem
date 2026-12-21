"""收件箱附件「取字节」的唯一收口：把外部失败翻成可读的业务异常。

## 为什么需要这一层

``fetcher.download_attachment`` 背后是三类完全不同的 IO：读本地 media / 连 IMAP /
连一张网法院 OSS。失败时抛的是各自的底层异常（``httpx.ConnectError``、
``imaplib.IMAP4.error``、``ValueError``…），**任何一条漏到 API 层**都会落到全局
兜底 handler，变成 500 + 一句「系统错误,请稍后重试」——用户看到既不知道是网络、
也不知道该不该重试。

真实事故（2026-12-03）：收件箱预览一条一张网消息，三份附件全部 500
「系统错误,请稍后重试」，而真正的错因是 ``.env`` 里 ``HTTPS_PROXY`` 指向的
本机代理没开（``ConnectError: [Errno 61] Connection refused``）。缩略图那条路
早就把这类失败收成可读文案（见 ``attachment_thumbnail_service._load_attachment_bytes``），
预览/下载这条路没接上——同一个失败，缩略图位置显示占位、预览位置显示「系统错误」。

## 两条出口

* ``NotFoundError``（404）：这份附件真的不在了（``attachments_meta`` 里没有这个
  ``part_index``、本地文件已被清理）。重试没有意义，只能说清楚。
* ``ServiceUnavailableError``（503，``retryable=True``）：来源暂时取不到（网络不通、
  OSS 预签名刷新失败、IMAP 断线）。**可重试**，前端据此给「重试」而不是让用户刷页面。

## 不放宽成 ``Exception``

异常族来自 ``attachment_thumbnail_service._fetch_errors()``（``doc_verify`` 也复用它，
是这条链上唯一的定义处）。``Exception`` 兜底会把「代码写错了」（如 TypeError）
也伪装成「附件取不到」，那就永远修不掉真正的 bug。
"""

from __future__ import annotations

import logging
from typing import Any

from apps.core.exceptions import NotFoundError, ServiceUnavailableError

from .attachment_thumbnail_service import _fetch_errors

logger = logging.getLogger("apps.message_hub")

#: 底层 ``ValueError`` 里表达「这份附件不在了」的说法。
#:
#: fetcher 们用 ``ValueError`` 表达两种完全不同的事：meta 里没有这个
#: ``part_index`` / 本地文件不存在（→ 404），以及「有 meta 但拿不到下载链接」
#: （→ 503，法院 OSS 链接过期、刷新也失败）。两者只能按文案分开，故集中列在这里，
#: 新增说法时**改这一处**，别在各分支里散着判断。
_MISSING_HINTS = ("不存在", "未找到")

#: 取不到字节时给用户的文案（前端原样显示在预览区，不要写成技术描述）
_FETCH_FAILED_MESSAGE = "附件暂时取不到：连接法院/邮件服务器失败，请稍后重试"
_MISSING_MESSAGE = "这份附件不见了：可能已在来源处删除，或同步后附件清单有变化"


def load_attachment(message: Any, part_index: int) -> tuple[bytes, str, str]:
    """取一份附件的 ``(字节, 文件名, content_type)``。

    Raises:
        NotFoundError: 附件已不在（``part_index`` 不存在 / 本地文件已被清理）。
        ServiceUnavailableError: 来源暂时取不到（可重试）。
    """
    # 局部导入：get_fetcher 会按需加载 plugins 里的适配器，模块级导入会把
    # 一张网 / IMAP 适配器拖进所有 import 了本模块的进程（含只跑迁移的场景）。
    from apps.message_hub.services import get_fetcher

    try:
        fetcher = get_fetcher(message.source.source_type, message.source)
        content, filename, content_type = fetcher.download_attachment(
            message.source,
            message.message_id,
            part_index,
        )
    except _fetch_errors() as exc:
        is_missing = isinstance(exc, ValueError) and any(hint in str(exc) for hint in _MISSING_HINTS)
        logger.warning(
            "取附件字节失败 message=%s part=%s missing=%s: %s",
            getattr(message, "pk", None),
            part_index,
            is_missing,
            exc,
        )
        if is_missing:
            raise NotFoundError(_MISSING_MESSAGE, code="INBOX_ATTACHMENT_MISSING") from exc
        raise ServiceUnavailableError(
            _FETCH_FAILED_MESSAGE,
            code="INBOX_ATTACHMENT_FETCH_FAILED",
            errors={"part_index": part_index},
            service_name="inbox_attachment",
        ) from exc

    return bytes(content), filename, content_type
