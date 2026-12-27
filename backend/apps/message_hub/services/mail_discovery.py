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
from apps.core.utils.outbound_guard import (
    ALLOWED_HTTPS_PORTS,
    ALLOWED_IMAP_PORTS,
    OutboundTargetError,
    is_public_ip,
    parse_ip,
    resolve_host_ips,
    validate_outbound_host,
    validate_outbound_url,
    validate_port,
)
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


def _blocked_target_message(exc: OutboundTargetError) -> str:
    return f"目标地址未通过出站安全校验（仅允许公网地址与标准邮件端口）：{exc}"


def _probe_exchange_ews(host: str) -> tuple[bool, str]:
    """快速探测目标主机是否开放 Exchange EWS（仅读 HTTP 401/WWW-Authenticate，不传凭证）。

    B-INJ-05：目标主机必须通过共享 outbound_guard 的 DNS 全量公网校验与 HTTPS 443 端口白名单，
    请求钉在已校验 IP 上（Host/SNI 保留原主机名），防 DNS rebinding 与内网探测。
    """
    url = f"https://{host}/EWS/Exchange.asmx"
    try:
        target = validate_outbound_url(url, schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS)
    except OutboundTargetError as exc:
        logger.info("跳过 Exchange EWS 探测：目标未通过出站安全校验 host=%s reason=%s", host, exc)
        return False, ""
    try:
        with httpx.Client(timeout=3.0, verify=True, trust_env=False, follow_redirects=False) as client:
            resp = client.get(
                target.pinned_url,
                headers={"Host": target.host_header},
                extensions={"sni_hostname": target.sni_hostname},
            )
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
        port = int(best.port)
        if target and _looks_like_valid_host(target):
            # B-INJ-05：SRV 目标与端口同样必须公网 + IMAP 端口白名单，否则忽略该 SRV 记录
            try:
                validate_outbound_host(target, port=port, allowed_ports=ALLOWED_IMAP_PORTS)
            except OutboundTargetError:
                return None
            return target, port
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


def _validate_discover_domain(domain: str) -> None:
    """discover 入口的域名公网校验（B-INJ-05）：内网 IP / 解析到私网的域名直接拒绝。"""
    literal = parse_ip(domain)
    if literal is not None:
        if not is_public_ip(literal):
            raise ValidationException(
                f"邮箱域名未通过出站安全校验：{domain} 属于内网/本机/保留地址",
                code="MAIL_DISCOVER_TARGET_BLOCKED",
            )
        return
    try:
        addresses = resolve_host_ips(domain)
    except OSError:
        return
    blocked = [str(addr) for addr in addresses if not is_public_ip(addr)]
    if blocked:
        raise ValidationException(
            f"邮箱域名未通过出站安全校验：{domain} 解析到非公网地址 {', '.join(blocked[:3])}",
            code="MAIL_DISCOVER_TARGET_BLOCKED",
        )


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

    # B-INJ-05：未命中预设的域名先做公网校验（字面 IP 或解析出的任一地址在非公网段即拒绝），
    # 再允许触发 MX/SRV/EWS 探测——防止任意登录用户用 discover 探测内网主机与元数据端点。
    # 纯 MX 域（无 A/AAAA 记录）不在此处拒绝：后续候选主机/端口还会逐个过出站守卫，
    # 不在 discover 阶段误伤只有 MX 记录的企业域。
    _validate_discover_domain(domain)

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
    """测试已有消息来源的邮箱连通性、延迟、协议能力与可用文件夹列表（不修改任何邮件状态）。

    B-INJ-05：
    - 所有出站目标（EWS URL / IMAP 主机+端口）必须通过共享 outbound_guard 校验；
    - 前端「保存前测试连接」会把表单草稿（可能未保存的 imap_host / ews_url）原样回传，
      因此请求覆盖目标时必须保持可用：只要请求覆盖的主机/EWS 地址与已保存配置不一致，
      本次测试**不带任何已保存密码**（只做无凭证的连通性探测，并清楚告知未验证登录），
      避免把 ``cred.password``（EWS Basic Auth / IMAP LOGIN）发往请求方可改写的地址；
      目标与已保存配置一致时仍用已保存凭证做完整登录测试。
    """
    cred = source.credential
    if cred is None:
        raise ValidationException("该来源尚未绑定账号凭证，无法测试连接", code="MAIL_NO_CREDENTIAL")

    protocol = (mail_protocol or source.mail_protocol or MailProtocol.IMAP).strip().lower()
    account = (imap_account if imap_account is not None else source.imap_account) or cred.account
    saved_host = (getattr(source, "imap_host", "") or "").strip()
    saved_ews = (getattr(source, "ews_url", "") or "").strip()
    host_cfg = (imap_host or "").strip() if imap_host is not None else saved_host
    ews_cfg = (ews_url or "").strip() if ews_url is not None else saved_ews
    port = int(imap_port if imap_port is not None else (source.imap_port or IMAP_PORT))
    use_ssl = bool(imap_use_ssl if imap_use_ssl is not None else source.imap_use_ssl)

    # 请求覆盖了连接目标（与已保存配置不同）→ 禁止携带已保存密码。
    allow_credentials = True
    if imap_host is not None and host_cfg != saved_host:
        allow_credentials = False
    if protocol in (MailProtocol.EWS, MailProtocol.AUTO) and ews_url is not None and ews_cfg != saved_ews:
        allow_credentials = False
    credential_password = cred.password if allow_credentials else ""

    started = time.monotonic()

    # EWS 或 AUTO 优先尝试 EWS
    if protocol in (MailProtocol.EWS, MailProtocol.AUTO):
        effective_ews = ews_cfg or _infer_ews_url(host_cfg, cred.url or cred.site_name)
        if effective_ews:
            try:
                ews_res = _test_ews(
                    effective_ews,
                    account,
                    credential_password,
                    started,
                    authenticate=allow_credentials,
                )
            except ValidationException:
                # 显式 EWS 来源：直接把安全拒绝上抛；AUTO 来源回落到 IMAP（IMAP 目标同样过守卫）
                if protocol == MailProtocol.EWS:
                    raise
            else:
                if ews_res["ok"] or protocol == MailProtocol.EWS:
                    return ews_res

    return _test_imap(
        host_cfg=host_cfg,
        fallback_url=cred.url or cred.site_name,
        port=port,
        use_ssl=use_ssl,
        account=account,
        password=credential_password,
        started=started,
        authenticate=allow_credentials,
    )


def _infer_ews_url(host_cfg: str, fallback_url: str) -> str:
    class _Shim:
        ews_url = ""
        imap_host = host_cfg
        credential = type("_Cred", (), {"url": fallback_url, "site_name": ""})()

    return resolve_ews_url(_Shim())  # type: ignore[arg-type]


def _test_ews(
    url: str,
    account: str,
    password: str,
    started: float,
    *,
    authenticate: bool = True,
) -> dict[str, Any]:
    # B-INJ-05：EWS 地址只允许 https + 443 + 公网解析（禁私网/环回/链路本地/元数据/保留段），
    # 校验失败直接拒绝（不创建带 Basic 凭证的客户端、不发请求）；请求钉在已校验 IP 上。
    try:
        target = validate_outbound_url(url, schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS)
    except OutboundTargetError as exc:
        raise ValidationException(_blocked_target_message(exc), code="MAIL_TEST_TARGET_BLOCKED") from exc
    if not authenticate:
        return _probe_ews_without_credentials(url, target, started)
    try:
        from apps.message_hub.services.ews.ews_fetcher import _ews_client

        with _ews_client(account, password) as client:
            folders = list_ews_folders(
                client,
                target.pinned_url,
                headers={"Host": target.host_header},
                extensions={"sni_hostname": target.sni_hostname},
            )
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


def _probe_ews_without_credentials(url: str, target: Any, started: float) -> dict[str, Any]:
    """请求覆盖了未保存的 EWS 地址时的无凭证探测（不发 Basic Auth，只确认主机可达）。"""
    try:
        with httpx.Client(timeout=8.0, verify=True, trust_env=False, follow_redirects=False) as client:
            resp = client.get(
                target.pinned_url,
                headers={"Host": target.host_header},
                extensions={"sni_hostname": target.sni_hostname},
            )
        latency_ms = int((time.monotonic() - started) * 1000)
        reachable = resp.status_code < 500
        return {
            "ok": reachable,
            "protocol_used": MailProtocol.EWS,
            "host": url,
            "latency_ms": latency_ms,
            "capabilities": ["EWS"] if reachable else [],
            "supports_idle": False,
            "supports_ews": reachable,
            "folders": [],
            "inbox_count": None,
            "message": (
                f"EWS 地址可达（HTTP {resp.status_code}，未携带已保存密码；请保存连接设置后再验证账号密码）"
                if reachable
                else f"EWS 地址返回 HTTP {resp.status_code}"
            ),
            "hint": "测试连接覆盖了尚未保存的 EWS 地址，为防密码外带本次未发送登录凭证；保存后再测即可验证账号密码。",
        }
    except (httpx.HTTPError, OSError) as exc:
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
            "hint": "请确认 EWS 地址可访问；保存连接设置后再测试以验证账号密码。",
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
    authenticate: bool = True,
) -> dict[str, Any]:
    try:
        validate_port(port, allowed_ports=ALLOWED_IMAP_PORTS)
    except OutboundTargetError as exc:
        raise ValidationException(_blocked_target_message(exc), code="MAIL_TEST_TARGET_BLOCKED") from exc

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

    # B-INJ-05：IMAP 主机逐个做 DNS 全量公网校验（任一候选为私网/环回/保留段/不可解析即跳过）；
    # 显式配置的主机被安全拒绝时直接报错，不让用户误以为只是网络不通。
    safe_hosts: list[str] = []
    first_block_reason = ""
    for host in hosts:
        if not _looks_like_valid_host(host):
            continue
        try:
            validate_outbound_host(host, port=port, allowed_ports=ALLOWED_IMAP_PORTS)
        except OutboundTargetError as exc:
            if not first_block_reason:
                first_block_reason = str(exc)
            continue
        safe_hosts.append(host)
    if not safe_hosts:
        raise ValidationException(
            _blocked_target_message(OutboundTargetError(first_block_reason or "无可用的公网 IMAP 主机")),
            code="MAIL_TEST_TARGET_BLOCKED",
        )
    hosts = safe_hosts

    ctx = ssl.create_default_context()
    last_err = ""
    from apps.message_hub.services.mail_target_guard import build_pinned_imap_connection

    for host in hosts:
        if not _looks_like_valid_host(host):
            continue
        conn: imaplib.IMAP4 | None = None
        try:
            # 与同步路径同口径：钉到已校验公网 IP（TLS SNI/证书校验仍按原主机名）。
            try:
                pinned_ip = validate_outbound_host(host, port=port, allowed_ports=ALLOWED_IMAP_PORTS)
            except OutboundTargetError as exc:
                last_err = f"{host}: {exc}"
                continue
            conn = build_pinned_imap_connection(
                host,
                pinned_ip,
                port,
                use_ssl=use_ssl,
                ssl_context=ctx,
                timeout=8,
                imap4=imaplib.IMAP4,
                imap4_ssl=imaplib.IMAP4_SSL,
            )
            _send_imap_id_if_supported(conn)
            if not authenticate:
                caps = sorted({str(c) for c in (getattr(conn, "capabilities", ()) or ())})
                latency_ms = int((time.monotonic() - started) * 1000)
                return {
                    "ok": True,
                    "protocol_used": MailProtocol.IMAP,
                    "host": host,
                    "latency_ms": latency_ms,
                    "capabilities": caps,
                    "supports_idle": False,
                    "supports_ews": False,
                    "folders": [],
                    "inbox_count": None,
                    "message": f"IMAP 服务器可达（{host}:{port}，{latency_ms} ms，未携带已保存密码）",
                    "hint": "测试连接覆盖了尚未保存的主机配置，为防密码外带本次未发送登录凭证；保存后再测即可验证账号密码。",
                }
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
