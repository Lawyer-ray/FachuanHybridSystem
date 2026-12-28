"""常驻消息实时监听守护进程（IMAP IDLE + Exchange EWS + 一张网 Token 保活与轻量探测）。

运行方式：
    cd backend/apiSystem && ../.venv/bin/python manage.py mail_watcher

设计原则：
1. 单进程 asyncio 托管全部启用中的邮箱与一张网来源，内存占用 < 50MB。
2. 支持 ``IDLE`` 的 IMAP 服务器（Exchange / 腾讯企业邮 / 阿里企业邮 / QQ / Gmail）：
   建立只读 ``EXAMINE INBOX`` + ``IDLE`` 长连接，收到 ``* N EXISTS`` 在 1–3 秒内唤醒
   ``sync_source_by_id``；每 18 分钟 ``DONE`` 保活，避免被防火墙或 Exchange 29 分钟踢断。
3. Exchange EWS 或不支持 ``IDLE`` 的服务器（如网易企业邮）：自动降级为轻频轮询
   （默认 45 秒），不浪费长连接资源。
4. **一张网（``SourceType.COURT``）**：
   - 复用单条常驻 Keep-Alive ``httpx.AsyncClient`` 连接池；
   - 每 18 分钟调用 ``POST /yzw-zxfw-yhfw/api/v1/token_refresh`` 原地续期（~116ms，0 验证码），
     让全系统（收件箱 / 案件同步 / 在线立案）随时拿到热 Token；
   - 每 120 秒并发探测 ``znxx/count`` + ``sdfw(pageSize=5)``（~150–250ms），仅指纹变化时
     秒级唤醒 ``sync_source_by_id`` 并经 Valkey SSE 推送前端，0 变化时零 DB 写入。
5. 断线采用指数退避（5s → 10s → 20s … 上限 300s）；每 60 秒热重载启用的来源列表，
   新增/停用来源无需重启进程。
"""

from __future__ import annotations

import asyncio
import logging
import re
import signal
import ssl
from dataclasses import dataclass
from typing import Any

from asgiref.sync import sync_to_async
from django.core.management.base import BaseCommand
from django.db import DatabaseError

from apps.message_hub.models import MailProtocol, MessageSource, SourceType
from apps.message_hub.services.base import DEFAULT_SYNC_WINDOW_DAYS
from apps.message_hub.services.imap.imap_fetcher import IMAP_PORT, _build_imap_host_candidates

logger = logging.getLogger("apps.message_hub.watcher")

_IDLE_REFRESH_SECONDS = 18 * 60  # 18 分钟续租，低于 Exchange / 常见 NAT 29 分钟断开线
_SOURCE_RELOAD_SECONDS = 60
_FALLBACK_POLL_SECONDS = 45
_COURT_PROBE_SECONDS = 120  # 一张网轻量变更探测间隔（~150–250ms/次）
_COURT_TOKEN_REFRESH_SECONDS = 18 * 60  # 低于一张网 SPA 20 分钟续期周期，保持热 Token 不断线
_EXISTS_RE = re.compile(rb"^\*\s+(\d+)\s+EXISTS\b", re.IGNORECASE)


@dataclass(frozen=True)
class _SourceSpec:
    source_id: int
    display_name: str
    protocol: str
    host: str
    port: int
    use_ssl: bool
    account: str
    password: str


@dataclass(frozen=True)
class _CourtSpec:
    source_id: int
    display_name: str
    credential_id: int
    site_name: str
    account: str
    password: str


def _load_active_court_sources() -> list[_CourtSpec]:
    qs = (
        MessageSource.objects.select_related("credential")
        .filter(
            is_enabled=True,
            source_type__in=[SourceType.COURT, SourceType.COURT_NOTICE],
            poll_interval_minutes__gt=0,
        )
        .exclude(credential__isnull=True)
    )
    specs: list[_CourtSpec] = []
    for src in qs:
        cred = src.credential
        if cred is None or not cred.account or not cred.password:
            continue
        specs.append(
            _CourtSpec(
                source_id=src.pk,
                display_name=src.display_name,
                credential_id=cred.pk,
                site_name=str(cred.site_name or ""),
                account=str(cred.account),
                password=str(cred.password),
            )
        )
    return specs


def _load_court_probe_cursor(source_id: int) -> dict[str, Any]:
    try:
        raw = MessageSource.objects.filter(pk=source_id).values_list("sync_cursor", flat=True).first()
    except DatabaseError:
        return {}
    if isinstance(raw, dict) and isinstance(raw.get("court_probe"), dict):
        return dict(raw["court_probe"])
    return {}


def _save_court_probe_cursor(source_id: int, snapshot: dict[str, Any]) -> None:
    try:
        src = MessageSource.objects.filter(pk=source_id).only("id", "sync_cursor").first()
        if src is None:
            return
        cur = dict(src.sync_cursor) if isinstance(src.sync_cursor, dict) else {}
        cur["court_probe"] = snapshot
        src.sync_cursor = cur
        src.save(update_fields=["sync_cursor"])
    except DatabaseError:
        logger.debug("保存一张网探测指纹跳过（可能尚未迁移 0028）: source=%s", source_id)


def _load_active_mail_sources() -> list[_SourceSpec]:
    qs = (
        MessageSource.objects.select_related("credential")
        .filter(is_enabled=True, source_type=SourceType.IMAP, poll_interval_minutes__gt=0)
        .exclude(credential__isnull=True)
    )
    specs: list[_SourceSpec] = []
    for src in qs:
        cred = src.credential
        if cred is None:
            continue
        account = src.imap_account or cred.account
        hosts = _build_imap_host_candidates(src.imap_host, cred.url or cred.site_name)
        host = hosts[0] if hosts else ""
        if not host or not account or not cred.password:
            continue
        specs.append(
            _SourceSpec(
                source_id=src.pk,
                display_name=src.display_name,
                protocol=str(src.mail_protocol or MailProtocol.IMAP).lower(),
                host=host,
                port=int(src.imap_port or IMAP_PORT),
                use_ssl=bool(src.imap_use_ssl),
                account=account,
                password=cred.password,
            )
        )
    return specs


def _enqueue_fast_sync(source_id: int) -> None:
    from apps.core.tasking import submit_task

    submit_task(
        "apps.message_hub.tasks.sync_source_by_id",
        source_id,
        DEFAULT_SYNC_WINDOW_DAYS,
        group="message_hub",
        timeout=300,
    )


def _imap_quote(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


async def _read_until_tag(reader: asyncio.StreamReader, tag: bytes, timeout: float = 15.0) -> list[bytes]:
    lines: list[bytes] = []
    while True:
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not line:
            raise ConnectionError("IMAP 服务器关闭了连接")
        lines.append(line)
        if line.startswith(tag + b" "):
            return lines


async def _imap_cmd(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    tag_num: int,
    cmd: str,
) -> tuple[bool, list[bytes]]:
    tag = f"A{tag_num:04d}".encode("ascii")
    writer.write(tag + b" " + cmd.encode("utf-8") + b"\r\n")
    await writer.drain()
    lines = await _read_until_tag(reader, tag)
    ok = bool(lines and (tag + b" OK") in lines[-1].upper())
    return ok, lines


async def _watch_imap_idle(spec: _SourceSpec, stop_event: asyncio.Event) -> None:
    """单来源 IMAP IDLE 长连接协程（不支持 IDLE 时自动切到高频轻量探测）。"""
    backoff = 5
    while not stop_event.is_set():
        writer: asyncio.StreamWriter | None = None
        try:
            ctx = ssl.create_default_context() if spec.use_ssl else None
            reader, conn_writer = await asyncio.wait_for(
                asyncio.open_connection(spec.host, spec.port, ssl=ctx),
                timeout=12.0,
            )
            writer = conn_writer
            # 读欢迎行
            welcome = await asyncio.wait_for(reader.readline(), timeout=10.0)
            if not welcome:
                raise ConnectionError("未收到 IMAP 欢迎横幅")

            tag = 1
            _ok_cap, cap_lines = await _imap_cmd(reader, conn_writer, tag, "CAPABILITY")
            tag += 1
            cap_blob = b" ".join(cap_lines).upper()

            if b" ID" in cap_blob or b"ID " in cap_blob:
                await _imap_cmd(reader, conn_writer, tag, 'ID ("name" "FachuanCopilot" "version" "2.0")')
                tag += 1

            ok_login, login_lines = await _imap_cmd(
                reader,
                conn_writer,
                tag,
                f"LOGIN {_imap_quote(spec.account)} {_imap_quote(spec.password)}",
            )
            tag += 1
            if not ok_login:
                raise ValueError(f"IMAP 登录失败: {login_lines[-1].decode('utf-8', errors='replace').strip()}")

            # 再次检查登录后能力（部分服务器登录后才宣告 IDLE）
            if b"IDLE" not in cap_blob:
                _, post_caps = await _imap_cmd(reader, conn_writer, tag, "CAPABILITY")
                tag += 1
                cap_blob += b" " + b" ".join(post_caps).upper()

            ok_sel, _ = await _imap_cmd(reader, conn_writer, tag, 'EXAMINE "INBOX"')
            tag += 1
            if not ok_sel:
                raise RuntimeError("IMAP EXAMINE INBOX 失败")

            supports_idle = b"IDLE" in cap_blob
            backoff = 5
            logger.info(
                "邮件监听已上线: source=%s(%s) host=%s mode=%s",
                spec.source_id,
                spec.display_name,
                spec.host,
                "IDLE" if supports_idle else "FAST_POLL",
            )

            if not supports_idle:
                # 网易企业邮等无 IDLE 服务器：复用长连接轻量 NOOP 检测 * N EXISTS
                while not stop_event.is_set():
                    await asyncio.sleep(_FALLBACK_POLL_SECONDS)
                    if stop_event.is_set():
                        break
                    ok_noop, noop_lines = await _imap_cmd(reader, conn_writer, tag, "NOOP")
                    tag += 1
                    if not ok_noop:
                        raise ConnectionError("IMAP NOOP 失败")
                    if any(_EXISTS_RE.match(line) for line in noop_lines):
                        logger.info("NOOP 检测到新邮件，唤醒同步: source=%s", spec.source_id)
                        await sync_to_async(_enqueue_fast_sync)(spec.source_id)
                continue

            # IDLE 主循环
            while not stop_event.is_set():
                idle_tag = f"A{tag:04d}".encode("ascii")
                tag += 1
                conn_writer.write(idle_tag + b" IDLE\r\n")
                await conn_writer.drain()

                # 等待服务端 `+ idling` 续行
                cont = await asyncio.wait_for(reader.readline(), timeout=10.0)
                if not cont.startswith(b"+"):
                    raise RuntimeError(f"服务器拒绝 IDLE: {cont.decode('utf-8', errors='replace').strip()}")

                triggered = False
                deadline = asyncio.get_running_loop().time() + _IDLE_REFRESH_SECONDS
                while not stop_event.is_set():
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    try:
                        line = await asyncio.wait_for(reader.readline(), timeout=min(remaining, 30.0))
                    except TimeoutError:
                        continue
                    if not line:
                        raise ConnectionError("IDLE 期间连接被远端关闭")
                    if _EXISTS_RE.match(line):
                        triggered = True
                        break

                # 结束本轮 IDLE
                conn_writer.write(b"DONE\r\n")
                await conn_writer.drain()
                await _read_until_tag(reader, idle_tag, timeout=10.0)

                if triggered:
                    logger.info("IMAP IDLE 收到新邮件推送，秒级唤醒同步: source=%s", spec.source_id)
                    await sync_to_async(_enqueue_fast_sync)(spec.source_id)
        except asyncio.CancelledError:
            return
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            logger.warning(
                "邮件监听连接中断，%ds 后重连: source=%s(%s) error=%s",
                backoff,
                spec.source_id,
                spec.display_name,
                exc,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=float(backoff))
            except TimeoutError:
                pass
            backoff = min(backoff * 2, 300)
        finally:
            if writer is not None:
                try:
                    writer.close()
                    await writer.wait_closed()
                except OSError:
                    pass


async def _watch_ews_fast_poll(spec: _SourceSpec, stop_event: asyncio.Event) -> None:
    """Exchange EWS 来源轻量轮询协程（SyncFolderItems 增量游标本身毫秒级）。"""
    logger.info(
        "EWS 邮件监听已上线: source=%s(%s) interval=%ds", spec.source_id, spec.display_name, _FALLBACK_POLL_SECONDS
    )
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=float(_FALLBACK_POLL_SECONDS))
            break
        except TimeoutError:
            await sync_to_async(_enqueue_fast_sync)(spec.source_id)


async def _watch_court_source(
    spec: _CourtSpec,
    stop_event: asyncio.Event,
    *,
    probe_seconds: int = _COURT_PROBE_SECONDS,
    refresh_seconds: int = _COURT_TOKEN_REFRESH_SECONDS,
) -> None:
    """一张网常驻协程：18 分钟无感 token_refresh 保活 + 轻频并发变更探测。"""
    try:
        # isort 在有无 plugins 子模块的检出下对 plugins 的 first-party 归类不同，锁死本块格式。
        # isort: off
        import httpx
        from plugins.message_hub.services.court.court_session import (
            _store_token,
            _try_refresh_token_async,
            aprobe_court_changes,
            court_pooled_aclient,
        )
        # isort: on
    except ImportError:
        logger.info("未安装 plugins.message_hub，跳过一张网常驻监听: source=%s", spec.source_id)
        return

    backoff = 10
    last_probe = await sync_to_async(_load_court_probe_cursor)(spec.source_id)
    logger.info(
        "一张网监听已上线: source=%s(%s) probe=%ds refresh=%ds",
        spec.source_id,
        spec.display_name,
        probe_seconds,
        refresh_seconds,
    )

    while not stop_event.is_set():
        try:
            async with court_pooled_aclient(timeout=15.0) as client:
                loop = asyncio.get_running_loop()
                last_refresh_at = loop.time()
                active_token = ""

                while not stop_event.is_set():
                    res = await aprobe_court_changes(
                        account=spec.account,
                        password=spec.password,
                        site_name_legacy=spec.site_name,
                        last_probe=last_probe,
                        client=client,
                    )
                    active_token = str(res.get("token") or active_token)
                    snapshot = res.get("snapshot")
                    backoff = 10

                    if res.get("has_changes") and isinstance(snapshot, dict):
                        had_baseline = bool(last_probe)
                        last_probe = snapshot
                        await sync_to_async(_save_court_probe_cursor)(spec.source_id, snapshot)
                        if had_baseline:
                            logger.info(
                                "一张网探测到变更，秒级唤醒同步: source=%s snapshot=%s",
                                spec.source_id,
                                snapshot,
                            )
                            await sync_to_async(_enqueue_fast_sync)(spec.source_id)

                    # 周期性调用官方 token_refresh 原地续期，0 验证码维持热 Token
                    now_mono = loop.time()
                    if active_token and (now_mono - last_refresh_at) >= refresh_seconds:
                        refreshed = await _try_refresh_token_async(active_token, client=client)
                        if refreshed:
                            active_token = refreshed
                            await sync_to_async(_store_token)(
                                spec.account,
                                refreshed,
                                site_name_legacy=spec.site_name,
                                method="token_refresh",
                            )
                            last_refresh_at = now_mono
                            logger.info("一张网 Token 已定时续期: source=%s", spec.source_id)

                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=float(probe_seconds))
                        break
                    except TimeoutError:
                        continue
        except asyncio.CancelledError:
            return
        except (httpx.HTTPError, OSError, RuntimeError, ValueError, TimeoutError) as exc:
            logger.warning(
                "一张网监听异常，%ds 后重试: source=%s(%s) error=%s",
                backoff,
                spec.source_id,
                spec.display_name,
                exc,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=float(backoff))
            except TimeoutError:
                pass
            backoff = min(backoff * 2, 300)


async def _run_supervisor(
    stop_event: asyncio.Event,
    *,
    court_probe_seconds: int = _COURT_PROBE_SECONDS,
    court_refresh_seconds: int = _COURT_TOKEN_REFRESH_SECONDS,
    enable_court: bool = True,
) -> None:
    tasks: dict[int, tuple[_SourceSpec, asyncio.Task[Any]]] = {}
    court_tasks: dict[int, tuple[_CourtSpec, asyncio.Task[Any]]] = {}
    try:
        while not stop_event.is_set():
            specs = await sync_to_async(_load_active_mail_sources)()
            desired = {s.source_id: s for s in specs}

            # 停掉已删除或配置变更的旧邮箱协程
            for sid in list(tasks.keys()):
                old_spec, task = tasks[sid]
                if sid not in desired or desired[sid] != old_spec:
                    task.cancel()
                    tasks.pop(sid, None)

            # 启动新增或重配的邮箱监听协程
            for sid, spec in desired.items():
                if sid in tasks and not tasks[sid][1].done():
                    continue
                coro = (
                    _watch_ews_fast_poll(spec, stop_event)
                    if spec.protocol == MailProtocol.EWS
                    else _watch_imap_idle(spec, stop_event)
                )
                tasks[sid] = (spec, asyncio.create_task(coro, name=f"mail-watch-{sid}"))

            if enable_court:
                court_specs = await sync_to_async(_load_active_court_sources)()
                desired_court = {s.source_id: s for s in court_specs}

                for sid in list(court_tasks.keys()):
                    old_cspec, ctask = court_tasks[sid]
                    if sid not in desired_court or desired_court[sid] != old_cspec:
                        ctask.cancel()
                        court_tasks.pop(sid, None)

                for sid, cspec in desired_court.items():
                    if sid in court_tasks and not court_tasks[sid][1].done():
                        continue
                    court_tasks[sid] = (
                        cspec,
                        asyncio.create_task(
                            _watch_court_source(
                                cspec,
                                stop_event,
                                probe_seconds=court_probe_seconds,
                                refresh_seconds=court_refresh_seconds,
                            ),
                            name=f"court-watch-{sid}",
                        ),
                    )

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=float(_SOURCE_RELOAD_SECONDS))
            except TimeoutError:
                pass
    finally:
        all_tasks = [t for _, t in tasks.values()] + [t for _, t in court_tasks.values()]
        for task in all_tasks:
            task.cancel()
        if all_tasks:
            await asyncio.gather(*all_tasks, return_exceptions=True)


class Command(BaseCommand):
    help = "常驻实时监听全部启用的邮箱（IMAP IDLE / EWS）与一张网（Token 保活 + 轻量探测）来源。"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--court-poll-seconds",
            type=int,
            default=_COURT_PROBE_SECONDS,
            help="一张网轻量变更探测间隔（秒），默认 120 秒",
        )
        parser.add_argument(
            "--court-refresh-minutes",
            type=int,
            default=_COURT_TOKEN_REFRESH_SECONDS // 60,
            help="一张网 Token 无感续期间隔（分钟），默认 18 分钟",
        )
        parser.add_argument(
            "--no-court",
            action="store_true",
            default=False,
            help="仅监听邮箱来源，跳过一张网常驻探测",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        court_poll_seconds = max(30, int(options.get("court_poll_seconds") or _COURT_PROBE_SECONDS))
        court_refresh_seconds = max(5, int(options.get("court_refresh_minutes") or 18)) * 60
        enable_court = not bool(options.get("no_court", False))
        logger.info(
            "启动法穿消息实时监听守护进程 (mail_watcher, court=%s, court_poll=%ds, court_refresh=%dm)",
            enable_court,
            court_poll_seconds,
            court_refresh_seconds // 60,
        )

        async def _main() -> None:
            stop_event = asyncio.Event()
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(sig, stop_event.set)
                except NotImplementedError:
                    pass
            await _run_supervisor(
                stop_event,
                court_probe_seconds=court_poll_seconds,
                court_refresh_seconds=court_refresh_seconds,
                enable_court=enable_court,
            )

        asyncio.run(_main())
        logger.info("消息实时监听守护进程已优雅退出")
