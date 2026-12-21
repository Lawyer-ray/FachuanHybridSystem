"""常驻邮件实时监听守护进程（IMAP IDLE 秒级推送 + Exchange EWS / 无 IDLE 高频轻量探测）。

运行方式：
    cd backend/apiSystem && ../.venv/bin/python manage.py mail_watcher

设计原则：
1. 单进程 asyncio 托管全部启用中的邮箱来源，内存占用 < 50MB。
2. 支持 ``IDLE`` 的 IMAP 服务器（Exchange / 腾讯企业邮 / 阿里企业邮 / QQ / Gmail）：
   建立只读 ``EXAMINE INBOX`` + ``IDLE`` 长连接，收到 ``* N EXISTS`` 在 1–3 秒内唤醒
   ``sync_source_by_id``；每 18 分钟 ``DONE`` 保活，避免被防火墙或 Exchange 29 分钟踢断。
3. Exchange EWS 或不支持 ``IDLE`` 的服务器（如网易企业邮）：自动降级为轻频轮询
   （默认 45 秒），不浪费长连接资源。
4. 断线采用指数退避（5s → 10s → 20s … 上限 300s）；每 60 秒热重载启用的来源列表，
   新增/停用邮箱无需重启进程。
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

from apps.message_hub.models import MailProtocol, MessageSource, SourceType
from apps.message_hub.services.base import DEFAULT_SYNC_WINDOW_DAYS
from apps.message_hub.services.imap.imap_fetcher import IMAP_PORT, _build_imap_host_candidates

logger = logging.getLogger("apps.message_hub.watcher")

_IDLE_REFRESH_SECONDS = 18 * 60  # 18 分钟续租，低于 Exchange / 常见 NAT 29 分钟断开线
_SOURCE_RELOAD_SECONDS = 60
_FALLBACK_POLL_SECONDS = 45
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


async def _run_supervisor(stop_event: asyncio.Event) -> None:
    tasks: dict[int, tuple[_SourceSpec, asyncio.Task[Any]]] = {}
    try:
        while not stop_event.is_set():
            specs = await sync_to_async(_load_active_mail_sources)()
            desired = {s.source_id: s for s in specs}

            # 停掉已删除或配置变更的旧协程
            for sid in list(tasks.keys()):
                old_spec, task = tasks[sid]
                if sid not in desired or desired[sid] != old_spec:
                    task.cancel()
                    tasks.pop(sid, None)

            # 启动新增或重配的监听协程
            for sid, spec in desired.items():
                if sid in tasks and not tasks[sid][1].done():
                    continue
                coro = (
                    _watch_ews_fast_poll(spec, stop_event)
                    if spec.protocol == MailProtocol.EWS
                    else _watch_imap_idle(spec, stop_event)
                )
                tasks[sid] = (spec, asyncio.create_task(coro, name=f"mail-watch-{sid}"))

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=float(_SOURCE_RELOAD_SECONDS))
            except TimeoutError:
                pass
    finally:
        for _, task in tasks.values():
            task.cancel()
        if tasks:
            await asyncio.gather(*(t for _, t in tasks.values()), return_exceptions=True)


class Command(BaseCommand):
    help = "常驻实时监听全部启用的邮箱来源（IMAP IDLE / EWS 高频增量），秒级触发收件箱同步。"

    def handle(self, *args: Any, **options: Any) -> None:
        logger.info("启动法穿邮件实时监听守护进程 (mail_watcher)")

        async def _main() -> None:
            stop_event = asyncio.Event()
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(sig, stop_event.set)
                except NotImplementedError:
                    pass
            await _run_supervisor(stop_event)

        asyncio.run(_main())
        logger.info("邮件实时监听守护进程已优雅退出")
