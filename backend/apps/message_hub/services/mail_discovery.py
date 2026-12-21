"""邮箱连接自动发现（预设 / DNS MX / RFC 6186 SRV / Exchange EWS 探测）与在线测连服务。"""

from __future__ import annotations

import imaplib
import logging
import re
import socket
import ssl
import time
from typing import Any

import httpx

from apps.core.exceptions import ValidationException
from apps.message_hub.models import MailProtocol, MessageSource
from apps.message_hub.services.ews.ews_fetcher import list_ews_folders, resolve_ews_url
from apps.message_hub.services.imap.imap_fetcher import (
    IMAP_PORT,
    _build_imap_host_candidates,
    _looks_like_valid_host,
    _send_imap_id_if_supported,
)

logger = logging.getLogger("apps.message_hub")

# 常见个人/企业邮箱域名直达预设
_DOMAIN_PRESETS: dict[str, dict[str, Any]] = {
    "qq.com": {
        "provider": "QQ 邮箱",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": "imap.qq.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "supports_idle": True,
        "hint": "QQ 邮箱请使用「设置 → 账户 → POP3/IMAP」生成的 16 位授权码作为密码。",
    },
    "foxmail.com": {
        "provider": "Foxmail / QQ 邮箱",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": "imap.qq.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "supports_idle": True,
        "hint": "请使用 QQ 邮箱生成的 IMAP 授权码作为密码。",
    },
    "163.com": {
        "provider": "网易 163 邮箱",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": "imap.163.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "supports_idle": False,
        "hint": "网易邮箱需使用客户端授权密码（系统已自动发送 RFC 2971 ID 握手）。",
    },
    "126.com": {
        "provider": "网易 126 邮箱",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": "imap.126.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "supports_idle": False,
        "hint": "网易邮箱需使用客户端授权密码（系统已自动发送 RFC 2971 ID 握手）。",
    },
    "aliyun.com": {
        "provider": "阿里云邮箱",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": "imap.aliyun.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "supports_idle": True,
        "hint": "若开启安全登录，请在邮箱设置中生成三方客户端专用密码。",
    },
    "gmail.com": {
        "provider": "Gmail",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "supports_idle": True,
        "hint": "Gmail 需开启两步验证并使用应用专用密码（App Password）。",
    },
    "outlook.com": {
        "provider": "Outlook.com",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "imap_use_ssl": True,
        "supports_idle": True,
        "hint": "Microsoft 个人/365 邮箱若禁用基础认证，需开启应用密码或 OAuth2。",
    },
}

# 按企业域名 MX 记录反推云邮厂商
_MX_PROVIDER_RULES: tuple[tuple[str, dict[str, Any]], ...] = (
    (
        "qq.com",
        {
            "provider": "腾讯企业邮 / 企业微信邮箱",
            "mail_protocol": MailProtocol.IMAP,
            "imap_host": "imap.exmail.qq.com",
            "imap_port": 993,
            "imap_use_ssl": True,
            "supports_idle": True,
            "hint": "腾讯企业邮开启微信安全登录后需使用「客户端专用密码」。",
        },
    ),
    (
        "mxhichina.com",
        {
            "provider": "阿里企业邮箱",
            "mail_protocol": MailProtocol.IMAP,
            "imap_host": "imap.qiye.aliyun.com",
            "imap_port": 993,
            "imap_use_ssl": True,
            "supports_idle": True,
            "hint": "阿里企业邮支持 IMAP IDLE 秒级推送。",
        },
    ),
    (
        "netease.com",
        {
            "provider": "网易企业邮箱",
            "mail_protocol": MailProtocol.IMAP,
            "imap_host": "imap.qiye.163.com",
            "imap_port": 993,
            "imap_use_ssl": True,
            "supports_idle": False,
            "hint": "网易企业邮暂不支持 IDLE，系统将自动使用高频轻量 STATUS 探测。",
        },
    ),
    (
        "protection.outlook.com",
        {
            "provider": "Microsoft 365 / Exchange Online",
            "mail_protocol": MailProtocol.IMAP,
            "imap_host": "outlook.office365.com",
            "imap_port": 993,
            "imap_use_ssl": True,
            "supports_idle": True,
            "hint": "Microsoft 365 云邮支持 IMAP IDLE，建议确认管理员已允许 IMAP/OAuth。",
        },
    ),
    (
        "google.com",
        {
            "provider": "Google Workspace",
            "mail_protocol": MailProtocol.IMAP,
            "imap_host": "imap.gmail.com",
            "imap_port": 993,
            "imap_use_ssl": True,
            "supports_idle": True,
            "hint": "Google Workspace 请使用应用专用密码或 OAuth2。",
        },
    ),
)

_LIST_MAILBOX_RE = re.compile(r'\((?P<flags>[^)]*)\)\s+"(?P<delim>[^"]*)"\s+(?P<name>.+)$')


def _probe_exchange_ews(host: str) -> tuple[bool, str]:
    """快速探测目标主机是否开放 Exchange EWS（仅读 HTTP 401/WWW-Authenticate，不传凭证）。"""
    url = f"https://{host}/EWS/Exchange.asmx"
    try:
        with httpx.Client(timeout=3.0, verify=True, trust_env=False, follow_redirects=False) as client:
            resp = client.get(url)
            if resp.status_code == 401:
                auth_header = (resp.headers.get("www-authenticate") or "").lower()
                server = (resp.headers.get("server") or "").lower()
                if "basic" in auth_header or "negotiate" in auth_header or "iis" in server:
                    return True, url
    except (httpx.HTTPError, OSError):
        pass
    return False, ""


def _resolve_dns_srv(domain: str) -> tuple[str, int] | None:
    """按 RFC 6186 查询 ``_imaps._tcp.<domain>`` SRV 记录。"""
    try:
        import dns.resolver

        answers = dns.resolver.resolve(f"_imaps._tcp.{domain}", "SRV", lifetime=2.5)
        best = sorted(answers, key=lambda r: (r.priority, -r.weight))[0]
        target = str(best.target).rstrip(".").lower()
        if target and _looks_like_valid_host(target):
            return target, int(best.port)
    except (ImportError, OSError, ValueError, RuntimeError):
        pass
    return None


def _resolve_dns_mx(domain: str) -> list[str]:
    """查询域名 MX 记录主机列表。"""
    try:
        import dns.resolver

        answers = dns.resolver.resolve(domain, "MX", lifetime=2.5)
        return [str(r.exchange).rstrip(".").lower() for r in sorted(answers, key=lambda r: r.preference)]
    except (ImportError, OSError, ValueError, RuntimeError):
        return []


def discover_mail_config(email_or_host: str) -> dict[str, Any]:
    """根据邮箱地址或域名自动探测推荐协议（Exchange EWS / IMAP）、主机与端口。"""
    raw = (email_or_host or "").strip().lower()
    if not raw:
        raise ValidationException("请输入邮箱地址或域名", code="MAIL_DISCOVER_EMPTY")

    domain = raw.rsplit("@", 1)[1] if "@" in raw else raw
    domain = domain.split("://")[-1].split("/")[0].strip()
    if not _looks_like_valid_host(domain):
        raise ValidationException("邮箱域名格式不正确", code="MAIL_DISCOVER_INVALID")

    # 1. 命中已知公共邮箱预设
    if domain in _DOMAIN_PRESETS:
        preset = dict(_DOMAIN_PRESETS[domain])
        preset.setdefault("ews_url", "")
        preset["domain"] = domain
        preset["ews_available"] = False
        return preset

    # 2. 查 MX 记录识别托管企业邮
    mx_hosts = _resolve_dns_mx(domain)
    for mx in mx_hosts:
        for suffix, rule in _MX_PROVIDER_RULES:
            if mx.endswith(suffix):
                result = dict(rule)
                result["ews_url"] = ""
                result["domain"] = domain
                result["ews_available"] = False
                return result

    # 3. 查 RFC 6186 SRV 记录
    srv = _resolve_dns_srv(domain)
    candidate_host = srv[0] if srv else (domain if domain.startswith(("mail.", "imap.")) else f"mail.{domain}")
    candidate_port = srv[1] if srv else IMAP_PORT

    # 4. 探测自建 Exchange EWS（如律所自建 mail.xxx.com）
    ews_host = candidate_host if not candidate_host.startswith("imap.") else f"mail.{candidate_host[5:]}"
    ews_ok, ews_url = _probe_exchange_ews(ews_host)
    if ews_ok:
        return {
            "domain": domain,
            "provider": "自建 Microsoft Exchange",
            "mail_protocol": MailProtocol.EWS,
            "imap_host": ews_host,
            "imap_port": candidate_port,
            "imap_use_ssl": True,
            "ews_url": ews_url,
            "ews_available": True,
            "supports_idle": True,
            "hint": "检测到服务器已开放 Exchange EWS，推荐使用 Exchange EWS（增量游标 + 单附件直取 + 零误标已读）。",
        }

    return {
        "domain": domain,
        "provider": "自建 / 通用 IMAP 邮箱",
        "mail_protocol": MailProtocol.IMAP,
        "imap_host": candidate_host,
        "imap_port": candidate_port,
        "imap_use_ssl": True,
        "ews_url": "",
        "ews_available": False,
        "supports_idle": False,
        "hint": "已按域名自动推断 IMAP 地址，请点击「测试连接」验证连通性与实时推送能力。",
    }


def _parse_imap_folders(raw_list: list[Any]) -> list[str]:
    folders: list[str] = []
    for item in raw_list or []:
        if not isinstance(item, bytes):
            continue
        text = item.decode("utf-8", errors="replace")
        m = _LIST_MAILBOX_RE.search(text)
        if not m:
            continue
        flags = m.group("flags").lower()
        if "\\noselect" in flags:
            continue
        name = m.group("name").strip().strip('"')
        if name and name not in folders:
            folders.append(name)
    return folders[:50]


def test_source_connection(
    source: MessageSource,
    *,
    mail_protocol: str | None = None,
    imap_host: str | None = None,
    imap_port: int | None = None,
    imap_use_ssl: bool | None = None,
    imap_account: str | None = None,
    ews_url: str | None = None,
) -> dict[str, Any]:
    """测试已有消息来源的邮箱连通性、延迟、协议能力与可用文件夹列表（不修改任何邮件状态）。"""
    cred = source.credential
    if cred is None:
        raise ValidationException("该来源尚未绑定账号凭证，无法测试连接", code="MAIL_NO_CREDENTIAL")

    protocol = (mail_protocol or source.mail_protocol or MailProtocol.IMAP).strip().lower()
    account = (imap_account if imap_account is not None else source.imap_account) or cred.account
    host_cfg = imap_host if imap_host is not None else source.imap_host
    port = int(imap_port if imap_port is not None else (source.imap_port or IMAP_PORT))
    use_ssl = bool(imap_use_ssl if imap_use_ssl is not None else source.imap_use_ssl)
    ews_cfg = ews_url if ews_url is not None else source.ews_url

    started = time.monotonic()

    # EWS 或 AUTO 优先尝试 EWS
    if protocol in (MailProtocol.EWS, MailProtocol.AUTO):
        effective_ews = ews_cfg.strip() or _infer_ews_url(host_cfg, cred.url or cred.site_name)
        if effective_ews:
            ews_res = _test_ews(effective_ews, account, cred.password, started)
            if ews_res["ok"] or protocol == MailProtocol.EWS:
                return ews_res

    return _test_imap(
        host_cfg=host_cfg,
        fallback_url=cred.url or cred.site_name,
        port=port,
        use_ssl=use_ssl,
        account=account,
        password=cred.password,
        started=started,
    )


def _infer_ews_url(host_cfg: str, fallback_url: str) -> str:
    class _Shim:
        ews_url = ""
        imap_host = host_cfg
        credential = type("_Cred", (), {"url": fallback_url, "site_name": ""})()

    return resolve_ews_url(_Shim())  # type: ignore[arg-type]


def _test_ews(url: str, account: str, password: str, started: float) -> dict[str, Any]:
    try:
        from apps.message_hub.services.ews.ews_fetcher import _ews_client

        with _ews_client(account, password) as client:
            folders = list_ews_folders(client, url)
        latency_ms = int((time.monotonic() - started) * 1000)
        inbox_count = next(
            (
                int(f["total_count"])
                for f in folders
                if f["name"].lower() in ("inbox", "收件箱") and f["total_count"].isdigit()
            ),
            None,
        )
        return {
            "ok": True,
            "protocol_used": MailProtocol.EWS,
            "host": url,
            "latency_ms": latency_ms,
            "capabilities": ["EWS", "SyncFolderItems", "GetAttachment", "HTTP2"],
            "supports_idle": True,
            "supports_ews": True,
            "folders": [f["name"] for f in folders[:30]] or ["INBOX"],
            "inbox_count": inbox_count,
            "message": f"Exchange EWS 连接成功（{latency_ms} ms，发现 {len(folders)} 个文件夹）",
            "hint": "EWS 支持真增量同步、单附件按需拉取且不改写 Outlook 已读状态。",
        }
    except (httpx.HTTPError, OSError, RuntimeError, ValueError) as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "protocol_used": MailProtocol.EWS,
            "host": url,
            "latency_ms": latency_ms,
            "capabilities": [],
            "supports_idle": False,
            "supports_ews": False,
            "folders": [],
            "inbox_count": None,
            "message": str(exc),
            "hint": "请确认 EWS 地址可访问且账号密码正确；如服务器禁用了 EWS Basic 认证，可切回 IMAP 协议。",
        }


def _test_imap(
    *,
    host_cfg: str,
    fallback_url: str,
    port: int,
    use_ssl: bool,
    account: str,
    password: str,
    started: float,
) -> dict[str, Any]:
    hosts = _build_imap_host_candidates(host_cfg, fallback_url)
    if not hosts:
        return {
            "ok": False,
            "protocol_used": MailProtocol.IMAP,
            "host": "",
            "latency_ms": 0,
            "capabilities": [],
            "supports_idle": False,
            "supports_ews": False,
            "folders": [],
            "inbox_count": None,
            "message": "未配置 IMAP 主机名",
            "hint": "请填写邮箱服务器地址或先点击「自动识别」。",
        }

    ctx = ssl.create_default_context()
    last_err = ""
    for host in hosts:
        if not _looks_like_valid_host(host):
            continue
        conn: imaplib.IMAP4 | None = None
        try:
            if use_ssl:
                conn = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=8)
            else:
                conn = imaplib.IMAP4(host, port, timeout=8)
                conn.starttls(ssl_context=ctx)
            _send_imap_id_if_supported(conn)
            conn.login(account, password)

            caps = sorted({str(c) for c in (getattr(conn, "capabilities", ()) or ())})
            _, select_data = conn.select("INBOX", readonly=True)
            inbox_count = None
            if select_data and isinstance(select_data[0], bytes) and select_data[0].strip().isdigit():
                inbox_count = int(select_data[0].strip())

            _, list_data = conn.list()
            folders = _parse_imap_folders(list_data if isinstance(list_data, list) else [])
            if "INBOX" not in folders:
                folders.insert(0, "INBOX")

            ews_ok, _ = _probe_exchange_ews(host)
            latency_ms = int((time.monotonic() - started) * 1000)
            supports_idle = "IDLE" in caps
            hint = (
                "检测到该服务器同时开放 Exchange EWS，可切换为「Exchange EWS」获得更快增量同步与单附件直取。"
                if ews_ok
                else (
                    "服务器支持 IMAP IDLE 秒级推送。"
                    if supports_idle
                    else "服务器不支持 IDLE，将走轻量 STATUS 高频探测。"
                )
            )
            return {
                "ok": True,
                "protocol_used": MailProtocol.IMAP,
                "host": host,
                "latency_ms": latency_ms,
                "capabilities": caps,
                "supports_idle": supports_idle,
                "supports_ews": ews_ok,
                "folders": folders,
                "inbox_count": inbox_count,
                "message": f"IMAP 连接成功（{host}:{port}，{latency_ms} ms）",
                "hint": hint,
            }
        except imaplib.IMAP4.error as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            return {
                "ok": False,
                "protocol_used": MailProtocol.IMAP,
                "host": host,
                "latency_ms": latency_ms,
                "capabilities": [],
                "supports_idle": False,
                "supports_ews": False,
                "folders": [],
                "inbox_count": None,
                "message": f"IMAP 登录失败：{exc}",
                "hint": "请检查账号密码；QQ/163/腾讯企业邮等需使用客户端专用密码或授权码，而非网页登录密码。",
            }
        except (socket.gaierror, TimeoutError, OSError) as exc:
            last_err = f"{host}: {exc}"
            continue
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except (OSError, imaplib.IMAP4.error):
                    pass

    latency_ms = int((time.monotonic() - started) * 1000)
    return {
        "ok": False,
        "protocol_used": MailProtocol.IMAP,
        "host": hosts[0],
        "latency_ms": latency_ms,
        "capabilities": [],
        "supports_idle": False,
        "supports_ews": False,
        "folders": [],
        "inbox_count": None,
        "message": f"无法连接 IMAP 服务器（{last_err}）",
        "hint": "请检查主机名、端口（993 SSL / 143 STARTTLS）及本机网络是否可达。",
    }
