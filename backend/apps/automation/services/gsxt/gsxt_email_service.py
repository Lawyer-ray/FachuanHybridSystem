"""163 邮箱 IMAP 收取企业信用报告 PDF 附件。"""

from __future__ import annotations

import email
import imaplib
import logging
import re
import ssl
from datetime import UTC, datetime, timedelta
from email.header import decode_header

logger = logging.getLogger("apps.automation")

EMAIL_CREDENTIAL_ID = 4  # AccountCredential pk for 163 邮箱
IMAP_TIMEOUT_SECONDS = 30
# 只取最近 1 天内到达的邮件：任务轮询窗口仅 30 分钟，避免新邮件未到时命中同公司历史报告
REPORT_MAIL_LOOKBACK = timedelta(days=1)
_COMPANY_TOKEN_SEPARATORS = re.compile(r"[\s_\-—()（）\[\]【】、]+")


def _connect_163(user: str, password: str) -> imaplib.IMAP4_SSL:  # pragma: no cover
    """连接 163 IMAP，发送 ID 命令绕过 Unsafe Login 限制。"""
    ctx = ssl.create_default_context()
    mail = imaplib.IMAP4_SSL("imap.163.com", 993, ssl_context=ctx, timeout=IMAP_TIMEOUT_SECONDS)

    # 163 (Coremail) 要求 LOGIN 前发送 ID 命令，否则 SELECT 报 Unsafe Login
    imaplib.Commands["ID"] = ("NONAUTH",)
    tag = mail._new_tag()
    mail.send(tag + b' ID ("name" "IMAPClient" "version" "1.0.0")\r\n')
    mail.readline()

    mail.login(user, password)
    return mail


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts = decode_header(raw)
    return "".join(
        part.decode(enc or "utf-8", errors="replace") if isinstance(part, bytes) else part for part, enc in parts
    )


GSXT_REPORT_FOLDER = "&TwFOGk,hdShP4WBv-"  # 163 企业信用报告专用文件夹（modified UTF-7）


def _filename_matches_company(filename: str, company_name: str) -> bool:
    """附件文件名中的企业名称与目标企业边界精确匹配，避免子串命中分公司/同名企业。"""
    stem = filename.rsplit(".", 1)[0].strip()
    target = company_name.strip().casefold()
    if not stem or not target:
        return False
    return target in (token.casefold() for token in _COMPANY_TOKEN_SEPARATORS.split(stem))


def _fetch_report_attachment(user: str, password: str, company_name: str) -> bytes | None:  # pragma: no cover
    """
    从 163 企业信用报告文件夹最近 1 天的邮件里找企业名称精确匹配的 PDF 附件，
    返回 bytes，未找到返回 None。
    """
    mail: imaplib.IMAP4_SSL | None = None
    try:
        mail = _connect_163(user, password)
        ret, _ = mail.select(f'"{GSXT_REPORT_FOLDER}"')
        if ret != "OK":
            # 专用文件夹不存在时不回退 INBOX：INBOX 混有其它邮件，容易错取别家报告
            logger.warning("企业信用报告文件夹不存在，跳过本次收取")
            return None

        since_date = (datetime.now(UTC) - REPORT_MAIL_LOOKBACK).strftime("%d-%b-%Y")
        _, data = mail.search(None, "SINCE", since_date)
        all_ids = data[0].split() if data[0] else []
        if not all_ids:
            return None

        # 从最新的开始找，找到即返回
        for msg_id in reversed(all_ids):
            _, msg_data = mail.fetch(msg_id, "(RFC822)")
            raw = msg_data[0][1]  # type: ignore[index]
            if not isinstance(raw, bytes):
                continue
            msg = email.message_from_bytes(raw)

            for part in msg.walk():
                if part.get_content_disposition() != "attachment":
                    continue
                filename = _decode_header_value(part.get_filename())
                if filename.lower().endswith(".pdf") and _filename_matches_company(filename, company_name):
                    payload = part.get_payload(decode=True)
                    if payload:
                        logger.info("找到报告附件: %s", filename)
                        return payload  # type: ignore[return-value]
    except Exception:
        logger.exception("163 IMAP 收取报告失败")
    finally:
        if mail is not None:
            try:
                mail.logout()
            except (imaplib.IMAP4.error, OSError):
                logger.debug("163 IMAP 连接关闭失败（已忽略）", exc_info=True)
    return None


class GsxtEmailService:
    """Class-based facade for GSXT email retrieval."""

    def fetch_report_attachment(self, user: str, password: str, company_name: str) -> bytes | None:
        return _fetch_report_attachment(user, password, company_name)
