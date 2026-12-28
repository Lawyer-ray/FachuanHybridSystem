"""pi 进程闸门 —— 限制并发、按请求造进程。

## 为什么每请求一个进程（不复用）

两个硬约束决定了复用不可行：

1. **审批路由靠环境变量**：审批 extension 在 pi 进程启动时读取
   ``FACHUAN_SESSION_ID`` / ``FACHUAN_USER_ID``，同一进程无法服务第二个会话
   （否则审批弹窗会推给错误的前端）。
2. **pi 的会话是进程内状态**：复用进程会把上一个用户的对话残留给下一个用户。

MCP 已经共享为一份常驻（见 ``shared_mcp.py``），进程本身的造价可接受；
「池」的作用退化为**限制并发数 + 统一进程构造**（配置渲染、临时目录、env 清洗）。

## 全机并发闸门（ZSET 租约）

Redis 可用时容量是**跨 worker 共享**的（ZSET 租约：member=lease_id，score=过期时间戳），
不可用时降级为进程内信号量、容量按进程数折算。

- ``FACHUAN_AGENT_POOL_LEASE_TTL_S``：租约 TTL（默认 3600s，必须盖住 detached 任务上限）；
- ``FACHUAN_AGENT_PROCESS_COUNT`` / ``FACHUAN_LLM_PROCESS_COUNT``：降级路径的折算进程数（默认 1）。

## 生命周期

每次 ``acquire()``：解析稳定目录（``session_store.layout``）→ 渲染 pi 配置
（models.json 从数据库读）→ 以 ``--session-dir/--session-id`` 启动进程 →
交给调用方 → 退出时关闭进程。

cwd 与 ``--session-id`` 对应的会话目录保持稳定：稳定的 cwd 是多轮记忆的前提。
配置目录则**按请求独立**（临时根目录，目录 0700、models.json 由 ``write_models_json``
以 0600 原子创建，本轮结束即删除）：里面有本轮 model 与编排层按轮分配的 api_key，
写全局共享目录会被并发请求后写覆盖先写。

**隔离运行**（``acquire(isolated=True)``，综合结论这类一次性任务）更进一步：
cwd、配置目录与 session 文件都落在一次性的临时根目录里、用临时 session id，本轮结束即
整体删除——不读也不写真实会话的 pi 历史。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .rpc_client import PiError, PiRpcSession
from .session_store import layout
from .shared_mcp import YUANDIAN_API_KEY_ENV, McpEndpoint, build_external_mcp_entries, write_pi_config

logger = logging.getLogger(__name__)


def _yuandian_env() -> dict[str, str]:
    """元典 MCP 的 Bearer key → pi 子进程 env；总开关关闭或没配 key 时返回空字典。

    同步函数：内部读 SystemConfig（同步 ORM），调用方必须用
    ``sync_to_async(..., thread_sensitive=True)`` 包住。

    **每个 pi 进程一把 key**：多把 key 时按进程内轮转（:func:`pick_api_key`），
    每次 ``acquire`` 拉起的新进程拿下一把。做不到按调用换 key——``mcp.json`` 里的
    ``Bearer ${...}`` 在 pi 启动时静态展开，同一进程内某把 key 被元典 429 了也换不了，
    只能等下一个进程。

    没 key 时**不写空串**：``Bearer ${...}`` 展开成 ``Bearer `` 只会换来一条看不懂的
    401；而且此时 :func:`shared_mcp._build_yuandian_server_entries` 也不会挂元典 server。
    """
    from apps.core.services.yuandian_settings import load_yuandian_settings, pick_api_key, yuandian_mcp_enabled

    if not yuandian_mcp_enabled():
        return {}
    api_keys = load_yuandian_settings().api_keys
    if not api_keys:
        return {}
    return {YUANDIAN_API_KEY_ENV: pick_api_key(api_keys)}


#: 隔离运行的临时根目录放在稳定根目录（``layout()`` 的父目录）下的这个子目录里。
ISOLATED_DIR_NAME = "isolated"

#: 非隔离运行的每请求配置目录放在稳定根目录下的这个子目录里（本轮 model 与 api_key
#: 不能与其他请求共用一份配置，见 :func:`_make_run_config_dir`）。
RUN_CONFIG_DIR_NAME = "run-config"

#: 超过这个时长的临时目录视为进程崩溃残留（正常一轮早已结束并删除），建新目录时顺手清掉。
ISOLATED_STALE_SECONDS = 6 * 3600


def _make_isolated_root(stable_work_dir: Path) -> Path:
    """为一次隔离运行建临时根目录（``work/`` + ``config/`` + ``sessions/``，0700）。

    放在稳定根目录下而不是系统 ``/tmp``：里面会写含真实 key 的 models.json，
    与常规配置同一处、同一权限口径；``mkdtemp`` 本身就以 0700 创建。
    """
    base = Path(stable_work_dir).parent / ISOLATED_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    _sweep_stale_temp_roots(base)
    root = Path(tempfile.mkdtemp(prefix="run-", dir=str(base)))
    for name in ("work", "config", "sessions"):
        (root / name).mkdir(mode=0o700, exist_ok=True)
    return root


def _make_run_config_dir(stable_work_dir: Path) -> Path:
    """为一次非隔离运行建独立配置目录（0700，本轮结束即删）。

    放在稳定根目录下而不是系统 ``/tmp``：里面会写含真实 key 的 models.json，
    与常规配置同一处、同一权限口径；``mkdtemp`` 本身就以 0700 创建。
    """
    base = Path(stable_work_dir).parent / RUN_CONFIG_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    _sweep_stale_temp_roots(base)
    return Path(tempfile.mkdtemp(prefix="run-", dir=str(base)))


def _sweep_stale_temp_roots(base: Path) -> None:
    """删掉进程崩溃时没来得及清理的临时目录（里面有 key 与对话内容，不能长期留盘）。"""
    deadline = time.time() - ISOLATED_STALE_SECONDS
    for child in base.iterdir():
        try:
            stale = child.is_dir() and child.stat().st_mtime < deadline
        except OSError:
            continue
        if stale:
            _remove_temp_root(child)


def _remove_temp_root(root: Path) -> None:
    """删临时运行目录（隔离整根 / 每请求配置目录）；失败只告警（含 key 等敏感内容，必须留痕）。"""

    def _warn(func: Callable[..., Any], path: str, exc: BaseException) -> None:
        logger.warning("pi 临时目录清理失败 path=%s（含 key 等敏感内容）: %s", path, exc)

    shutil.rmtree(root, onexc=_warn)


class PoolQueueTimeoutError(RuntimeError):
    """排队超时：池容量被占满且等待过久。

    不无限排队的原因：用户盯着转圈 5 分钟比直接告诉他「系统忙」更糟，
    也会把 HTTP 连接和 SSE 都拖住，最终两头超时且查不到原因。
    """


@dataclass(slots=True)
class PoolConfig:
    """池的容量与进程参数。"""

    size: int = 4
    model: str | None = None
    provider: str | None = None
    extension_path: str | None = None
    extra_env: dict[str, str] = field(default_factory=dict)
    mcp_endpoint: McpEndpoint | None = None
    #: 排队最长等待（秒）。0 表示不限（仅测试 / 内部批量场景使用）。
    queue_timeout: float = 60.0
    #: 排队期间的回调：收到「前面还有几位」。由 chat_service 转成 queued 事件。
    on_queued: Callable[[int], None] | None = None


class PiProcessPool:
    """并发受限的 pi 进程工厂（进程不回收，用完即毁）。"""

    def __init__(self, config: PoolConfig | None = None) -> None:
        self._config = config or PoolConfig()
        # 进程内信号量只在**降级路径**（Redis 不可用 / 闸门报错）生效，容量要按
        # 进程数折算：2 个 worker 各开 ``size`` 个等于把全机容量翻倍（见 degraded_capacity）。
        self._degraded_size = degraded_capacity(self._config.size)
        self._semaphore = asyncio.Semaphore(self._degraded_size)
        self._closed = False
        #: 正在排队的请求数（用于告诉前端「前方 N 人」）
        self._waiting = 0
        self._waiting_lock = asyncio.Lock()
        #: 本进程当前持有的 Redis 租约数（Redis 路径上「本进程已占满」的可见性来源）
        self._active_leases = 0
        #: 最近一次 Redis 占位是否撞到满员（跨 worker 容量满的零 RTT 信号，见 :meth:`saturated`）
        self._lease_gate_full = False

    @property
    def size(self) -> int:
        """全机并发容量（跨 worker 共享的总数，Redis 路径由 ZSET 执行）。"""
        return max(1, self._config.size)

    @property
    def waiting(self) -> int:
        """当前排队中的请求数（不含正在跑的）。"""
        return self._waiting

    @property
    def saturated(self) -> bool:
        """执行位是否已全部占满（新请求会排队）。

        三个来源取或，缺一个 Redis 路径就会恒为 False（旧实现只看进程内信号量）：

        - 进程内信号量已锁：降级路径的真实占满；
        - 本进程已占满全部 Redis 租约（``_active_leases``）；
        - 最近一次 Redis 占位撞到满员（``_lease_gate_full``）——别的 worker 占着容量时
          本进程无从零代价得知，只能记「上次占位被拒」这个乐观记忆，成功占位/释放时清掉。
        """
        return self._semaphore.locked() or self._lease_gate_full or self._active_leases >= self.size

    @contextlib.asynccontextmanager
    async def _slot(self) -> AsyncIterator[None]:
        """取一个执行位；满员时带排队超时，不无限挂死。

        全机并发闸门：Redis 可用时走分布式 ZSET 租约（跨 worker 共享容量），
        不可用（或闸门操作本身失败）退化为进程内 asyncio.Semaphore。

        Raises:
            PoolQueueTimeoutError: 排队超过 ``queue_timeout``。
        """
        # Redis 分布式租约路径。占位/释放/续期都是同步网络 IO，必须放线程里跑，
        # 否则每次闸门操作都阻塞整个事件循环（所有 SSE 一起卡）。
        redis_gate = _try_redis_slot(self.size)
        if redis_gate is not None and await self._acquire_redis_slot(redis_gate):
            heartbeat = asyncio.create_task(self._renew_lease_loop(redis_gate))
            try:
                yield
            finally:
                # 先停心跳再归还：放心跳继续跑会在槽位已释放后 ZADD 回来（不复活已 ZREM
                # 的成员，但会白发一次 RTT）。
                heartbeat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await heartbeat
                self._active_leases = max(0, self._active_leases - 1)
                # to_thread 的线程不受 await 取消影响，release 必然执行完（同原同步语义）
                await asyncio.to_thread(redis_gate.release)
                # 释放后乐观地认为「又有空位了」；真满的话下次占位立刻再置回 True。
                self._lease_gate_full = False
            return

        # 进程内信号量路径：本来就没有 Redis，或闸门刚刚报错降级（见 _acquire_redis_slot）
        timeout = self._config.queue_timeout
        queued = self._semaphore.locked()
        if queued:
            await self._announce_queue()
        try:
            if timeout <= 0:
                async with self._semaphore:
                    yield
                return
            try:
                await asyncio.wait_for(self._semaphore.acquire(), timeout=timeout)
            except TimeoutError as exc:
                raise PoolQueueTimeoutError(f"agent 执行位已满，排队超过 {timeout:.0f} 秒（容量 {self.size}）") from exc
            try:
                yield
            finally:
                self._semaphore.release()
        finally:
            if queued:
                await self._leave_queue()

    async def _acquire_redis_slot(self, redis_gate: _RedisGate) -> bool:
        """在分布式租约闸门上等到一个执行位。

        Returns:
            ``True`` = 已拿到租约（调用方必须在退出时 ``release``）；
            ``False`` = 闸门不可用，调用方改走进程内信号量。

        Raises:
            PoolQueueTimeoutError: 等到 ``queue_timeout`` 仍无空位（真容量满）。

        满员时如实登记排队（:meth:`_announce_queue`）并置 ``_lease_gate_full``：
        Redis 路径下「前方 N 人」与 ``saturated`` 才不会恒为 0/False。

        S37-09（2026-11-23 二轮审计）：原实现把 ``try_acquire`` 的两个失败面
        （Redis 报错 / 容量满）当同一个 ``False``，每 0.2 秒重试一次直到
        ``queue_timeout``（默认 60 秒）——Redis 一抖（重启/超时/OOM/ACL 变更），
        全机所有对话就统一报「执行位已满（全机容量 4）」，与真容量满文案一模一样，
        且 ``try_acquire`` 的 except 分支一行日志都没有，日志里查不到 Redis 故障痕迹。
        现在闸门操作失败抛 :class:`_RedisGateUnavailable`：本 worker 立即降级为
        进程内信号量（仍限流），并留一条 warning；只有真的排满才抛
        ``PoolQueueTimeoutError``。
        """
        timeout = self._config.queue_timeout
        deadline = asyncio.get_event_loop().time() + (timeout if timeout > 0 else 3600)
        queued = False
        try:
            while True:
                try:
                    if await asyncio.to_thread(redis_gate.try_acquire):
                        self._active_leases += 1
                        self._lease_gate_full = False
                        return True
                except _RedisGateUnavailable:
                    self._lease_gate_full = False
                    logger.warning(
                        "Redis 执行位闸门不可用，本次降级为进程内信号量（容量 %s）",
                        self._degraded_size,
                        exc_info=True,
                    )
                    return False
                self._lease_gate_full = True
                if not queued:
                    queued = True
                    await self._announce_queue()
                if timeout > 0 and asyncio.get_event_loop().time() >= deadline:
                    raise PoolQueueTimeoutError(f"agent 执行位已满，排队超过 {timeout:.0f} 秒（全机容量 {self.size}）")
                await asyncio.sleep(_POOL_POLL_INTERVAL_SECONDS)
        finally:
            if queued:
                await self._leave_queue()

    async def _renew_lease_loop(self, redis_gate: _RedisGate) -> None:
        """持有期间的心跳：每 :data:`_POOL_LEASE_HEARTBEAT_SECONDS` 秒 renew 一次。

        为什么不心跳不行：普通任务几百秒就结束，但 detached 任务上限 1800s
        （``services/chat/detached.py``）。没有心跳就只能把租约 TTL 设得比任务上限长，
        那么进程被 SIGKILL 后残留的槽位要等 TTL 才回收；有心跳后 TTL 只是
        「心跳停止多久算死」，容量在进程猝死后一个 TTL 内自愈。
        """
        while True:
            await asyncio.sleep(_POOL_LEASE_HEARTBEAT_SECONDS)
            try:
                renewed = await asyncio.to_thread(redis_gate.renew)
            except _RedisGateUnavailable:
                logger.warning("Redis 执行位租约续期失败 lease=%s（下次心跳重试）", redis_gate.lease_id, exc_info=True)
                continue
            if not renewed:
                # 自己的 member 已不在 ZSET（租约过期被回收 / 键被清空）：再续也续不回来
                # （renew 只更新已存在的 member），停心跳并留痕——此时全机容量已不再
                # 把这轮算进去，但正在进行的对话不该被强行打断。
                logger.warning("Redis 执行位租约已失效 lease=%s（停止续期）", redis_gate.lease_id)
                return

    async def _announce_queue(self) -> None:
        """登记排队并回调前端可见的排队位置。"""
        callback = self._config.on_queued
        async with self._waiting_lock:
            self._waiting += 1
            position = self._waiting
        if callback is None:
            return
        try:
            callback(position)
        except Exception:
            logger.debug("排队回调失败（忽略）", exc_info=True)

    async def _leave_queue(self) -> None:
        async with self._waiting_lock:
            self._waiting = max(0, self._waiting - 1)

    @contextlib.asynccontextmanager
    async def acquire(
        self,
        session_env: dict[str, str] | None = None,
        model: str | None = None,
        session_id: str | None = None,
        tool_selection: str | None = None,
        tool_exclude: frozenset[str] | None = None,
        skill_paths: list[str] | None = None,
        append_system_prompt: str | None = None,
        api_key: str | None = None,
        thinking_level: str | None = None,
        isolated: bool = False,
        system_prompt: str | None = None,
        user_id: int | None = None,
    ) -> AsyncIterator[PiRpcSession]:
        """构造一个 pi 会话，退出时销毁进程并清理临时目录。

        Args:
            session_env: 会话级环境变量（审批回调需要 session_id / user_id）。
            model: 本请求使用的模型；缺省用池配置里的模型。按请求传入使
                Admin 修改 LLMProvider 默认模型后立即生效（``--model`` 与
                models.json 同源，不会失配）。
            skill_paths: 本会话注入的 Agent Skills 目录（``--skill``）。
                ``None`` 表示不注入任何技能（配合 rpc_client 恒定的
                ``--no-skills``，宿主机用户级技能不会混进来）。方案 A 之后生产
                恒传 ``[]``（技能不落盘），保留参数仅为兼容旧单测与手工调试。
            append_system_prompt: 本轮技能索引块（``RunContext.skill_block`` /
                ``skill_block_override``），原样转给 ``PiRpcSession`` → pi 的
                ``--append-system-prompt``。``None`` / 空串 = 不加 addendum，
                启动参数与引入本参数前逐字一致。
            api_key: 本轮编排层指定的网关 key（``RunContext.api_key``），原样转交
                ``write_pi_config`` 写进 models.json；``None`` 时仍由写函数按
                ``_next_key`` 轮转（旧行为）。
            thinking_level: 本轮显式指定的思考档位（``RunContext.thinking_level``），
                原样转交 ``write_pi_config`` → ``settings.json`` 的
                ``modelThinkingLevels``；``None`` = 平台默认（旧行为）。
            isolated: 隔离运行（``RunContext.isolated``）。为 ``True`` 时本轮用一次性
                临时根目录（cwd / ``PI_CODING_AGENT_DIR`` / session 文件都在里面）与
                临时 pi session id，**不读不写** ``session_id`` 对应的会话历史；本轮结束
                （含异常 / 取消）后整个目录删除；也不加载记忆注入 extension（律师个人
                记忆不进综合这类一次性任务）。``session_env`` 照旧注入，审批卡仍投到
                真实会话。
            system_prompt: 替换本轮的 ``AGENTS.md``（法穿给 pi 注入人格的唯一挂载点）。
                只在 ``isolated=True`` 时支持：非隔离路径沿用稳定会话的全局人格契约，
                不能为一轮替换。非隔离时传入直接抛 ``PiError``，不静默忽略。

        三条纪律：

        - **排队可见**：池满时先登记排队并回调排队位置（前端显示「前方 N 人」），
          再等执行位；不无限挂死，超过 ``queue_timeout`` 抛 PoolQueueTimeoutError。
        - **取消时真中止**：用户点停止 / 客户端断开时先 clear_queue + abort 再关，
          否则模型会在服务端跑完继续烧 token。
        - **会话目录稳定**：cwd 与 ``--session-dir`` 必须稳定（``--session-id`` 按 cwd
          隔离会话，换目录会让同一会话丢失记忆）；配置目录按请求独立（含本轮
          model 与 api_key，0700，models.json 0600），用完即删。
        """
        if self._closed:
            raise RuntimeError("进程池已关闭")
        if system_prompt is not None and not isolated:
            raise PiError("pi 只在隔离运行时支持替换 system prompt（非隔离路径沿用全局人格契约）")
        effective_model = model or self._config.model
        # 稳定布局：work（cwd）/ config（PI_CODING_AGENT_DIR）/ sessions
        cwd, config_dir, sessions_root = layout()
        session_dir = str(Path(sessions_root) / session_id) if session_id else None
        pi_session_id = session_id
        isolated_root: Path | None = None
        run_config_dir: Path | None = None
        session: PiRpcSession | None = None
        aborted = False
        try:
            async with self._slot():
                try:
                    if isolated:
                        # 拿到执行位后才建目录：排队期间不占磁盘、不留含 key 的文件。
                        isolated_root = _make_isolated_root(Path(cwd))
                        pi_session_id = uuid.uuid4().hex
                        cwd = isolated_root / "work"
                        config_dir = isolated_root / "config"
                        session_dir = str(isolated_root / "sessions" / pi_session_id)
                    else:
                        # 每请求独立配置目录：models.json/settings.json 带本轮 model 与
                        # api_key，写共享目录会被并发请求后写覆盖先写；cwd 与 session_dir
                        # 保持稳定（多轮历史靠 --session-dir/--session-id 续写）。
                        run_config_dir = _make_run_config_dir(Path(cwd))
                        config_dir = run_config_dir
                    # 自愈共享 MCP：原实现只在进程池首次创建时拉一次，
                    # 之后 MCP 崩了就「所有会话无工具直到 Django 重启」。
                    # 每次拿到执行位都 ensure 一把（幂等，端口在就秒回）；
                    # 新拉实例等到 ready 再放行 pi 连接（冷启动 ~6s）。
                    # ensure 失败只降级（无工具但能对话），下次 acquire 重试。
                    if self._config.mcp_endpoint is not None:
                        from asgiref.sync import sync_to_async

                        from .shared_mcp import ensure_shared_server

                        with contextlib.suppress(OSError):
                            await sync_to_async(ensure_shared_server, thread_sensitive=False)(
                                self._config.mcp_endpoint, wait_ready=True
                            )
                    # write_pi_config 会读数据库（LLMProvider），放线程里跑，
                    # 否则 async 上下文抛 SynchronousOnlyOperation。
                    from asgiref.sync import sync_to_async

                    # 只有本轮显式给了档位才传 ``thinking_level``：``None`` 时调用
                    # 形状与引入本参数前逐字一致（老调用方/桩的签名无需变更）。
                    external_mcp_env: dict[str, str] = {}
                    write_kwargs: dict[str, Any] = {"model_hint": effective_model or "", "api_key": api_key}
                    if thinking_level is not None:
                        write_kwargs["thinking_level"] = thinking_level
                    if user_id and not isolated:
                        from ..services.mcp_servers import resolve_runtime_servers

                        ext_specs = await sync_to_async(resolve_runtime_servers, thread_sensitive=True)(user_id)
                        if ext_specs:
                            ext_entries, external_mcp_env = build_external_mcp_entries(ext_specs)
                            write_kwargs["external_mcp_entries"] = ext_entries
                    await sync_to_async(write_pi_config, thread_sensitive=True)(
                        config_dir, self._config.mcp_endpoint, **write_kwargs
                    )
                    if system_prompt is not None:
                        # 只会落到隔离目录（上面已拦住非隔离）：覆盖 write_pi_config 刚写的
                        # 法穿默认 AGENTS.md，本轮的人格与规则就是调用方给的这一份。
                        (Path(config_dir) / "AGENTS.md").write_text(system_prompt, encoding="utf-8")
                    # 思考等级由 write_pi_config 一并写入隔离目录的 settings.json
                    # （pi 官方开关是 modelThinkingLevels，不是 CLI 参数也不是
                    # models.json 的 reasoning 字段）。
                    #
                    # 元典 key 只经 env 进 pi：mcp.json 里写的是
                    # ``Bearer ${FACHUAN_YUANDIAN_API_KEY}`` 占位，这里注入真值。
                    # 与 write_pi_config 各自读一次库（get_value 有 300s 缓存，代价是
                    # 一次缓存命中），换来 write_pi_config 返回值仍是 Path——改成
                    # ``(path, env)`` 会波及拿它当路径用的调用点与既有断言。
                    yuandian_env = await sync_to_async(_yuandian_env, thread_sensitive=True)()
                    env = {
                        **(self._config.extra_env or {}),
                        "PI_CODING_AGENT_DIR": str(config_dir),
                        **yuandian_env,
                        **external_mcp_env,
                    }
                    env.update(session_env or {})
                    session = PiRpcSession(
                        cwd=str(cwd),
                        model=effective_model,
                        provider=self._config.provider,
                        extension_path=self._config.extension_path,
                        extra_env=env,
                        session_dir=session_dir,
                        session_id=pi_session_id,
                        tool_selection=tool_selection,
                        exclude_tools=tool_exclude,
                        skill_paths=skill_paths,
                        append_system_prompt=append_system_prompt,
                        memory_injection=not isolated,
                    )
                    await session.start()
                    yield session
                except (GeneratorExit, asyncio.CancelledError):
                    # 取消路径：当前任务已处于取消中，await 会立即重新抛
                    # CancelledError，所以关闭动作必须屏蔽外层取消，
                    # 否则 abort 根本发不出去。
                    aborted = True
                    if session is not None:
                        with contextlib.suppress(Exception):
                            await asyncio.shield(session.close(abort_running=True))
                    raise
                finally:
                    if session is not None and not aborted:
                        try:
                            await session.close()
                        except Exception:
                            logger.warning("pi 进程关闭异常（忽略）", exc_info=True)
        finally:
            if isolated_root is not None:
                _remove_temp_root(isolated_root)
            if run_config_dir is not None:
                _remove_temp_root(run_config_dir)

    async def close(self) -> None:
        """停用闸门（在途请求各自收尾，本类不再持有长期资源）。"""
        self._closed = True

    async def __aenter__(self) -> PiProcessPool:
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.close()


# ── 全机并发闸门（Redis ZSET 租约）────────────────────────────────────────────

#: 跨 worker 共享的执行位租约 ZSET：``member = lease_id``（uuid），``score = 过期时间戳(ms)``。
_LEASE_KEY = "agent:pool:global_leases"

#: 租约 TTL（秒）环境变量。默认 3600 秒，必须盖住 detached 任务上限
#: （``services/chat/detached.py`` 的 ``DETACHED_TIMEOUT_S`` = 1800s）：TTL 比任务上限
#: 短时，长任务还在跑租约已过期，槽位被别的 worker 回收走 → 全机容量超发。
LEASE_TTL_ENV = "FACHUAN_AGENT_POOL_LEASE_TTL_S"
DEFAULT_LEASE_TTL_SECONDS = 3600.0

#: 持有期间的心跳间隔（秒）：远小于 TTL，一次续期失败还有多次重试机会。
_POOL_LEASE_HEARTBEAT_SECONDS = 60.0

#: 满员时的重试间隔（秒）。
_POOL_POLL_INTERVAL_SECONDS = 0.2

#: 降级（无 Redis）路径按进程数折算容量时读的进程数环境变量。
#: 优先 ``FACHUAN_AGENT_PROCESS_COUNT``，没配时沿用 LLM 侧同口径的
#: ``FACHUAN_LLM_PROCESS_COUNT``（生产两处进程数相同，不必配两遍）。
PROCESS_COUNT_ENV = "FACHUAN_AGENT_PROCESS_COUNT"
FALLBACK_PROCESS_COUNT_ENV = "FACHUAN_LLM_PROCESS_COUNT"

#: 占位脚本（原子）：先清过期成员 → ZCARD 判满 → ZADD 自己 → 只在 TTL 变短时才 PEXPIRE。
#:
#: - 清理必须排在判满之前：进程被 SIGKILL 后没人续期的残留成员，靠这一步回收，
#:   否则「容量永远满」；
#: - ``PTTL < ttl_ms`` 才 PEXPIRE（同 ``redis_lease`` 的「只延长不缩短」）：短 TTL 的
#:   占位若把整把键改到更早到期，长租约连同成员会一起蒸发，并发上限静默失守。
#: ARGV: now_ms / ttl_ms / size / lease_id；返回 1=占到，0=满员。
_GATE_ACQUIRE_SCRIPT = """
local now = tonumber(ARGV[1])
local ttl_ms = tonumber(ARGV[2])
local size = tonumber(ARGV[3])
local lease_id = ARGV[4]
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if redis.call('ZCARD', KEYS[1]) >= size then
    return 0
end
redis.call('ZADD', KEYS[1], now + ttl_ms, lease_id)
local ttl_left = redis.call('PTTL', KEYS[1])
if ttl_left < ttl_ms then
    redis.call('PEXPIRE', KEYS[1], ttl_ms)
end
return 1
"""

#: 释放脚本：只 ZREM 自己的 member（重复释放 / 迟到释放都不会误伤兄弟槽位）。
#: ARGV: lease_id；返回被删掉的成员数（0 表示自己的租约早已被回收）。
_GATE_RELEASE_SCRIPT = """
return redis.call('ZREM', KEYS[1], ARGV[1])
"""

#: 续期脚本：只更新**自己**那条 member 的 score（member 不在就返回 0，
#: 不复活已被回收的租约——否则一次迟到的续期就把别人占走的容量又塞回来）。
#: ARGV: lease_id / expire_at_ms / ttl_ms。
_GATE_RENEW_SCRIPT = """
local lease_id = ARGV[1]
local expire_at = tonumber(ARGV[2])
local ttl_ms = tonumber(ARGV[3])
if not redis.call('ZSCORE', KEYS[1], lease_id) then
    return 0
end
redis.call('ZADD', KEYS[1], expire_at, lease_id)
local ttl_left = redis.call('PTTL', KEYS[1])
if ttl_left < ttl_ms then
    redis.call('PEXPIRE', KEYS[1], ttl_ms)
end
return 1
"""

#: 闸门操作可能抛的具体异常（连接断 / 超时 / ACL 变更 / 协议错）。
#:
#: 不用裸宽捕获：异常棘轮禁止新增，而这里失败就该降级，
#: 用一个具名元组反而更诚实（与 ``event_bus._CACHE_ERRORS`` 同口径）。
_GATE_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError, RuntimeError)
try:  # pragma: no cover - redis 随 RedisCache 一起装，这里只为类型收敛
    from redis.exceptions import RedisError as _RedisError

    _GATE_ERRORS = (*_GATE_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass


def resolve_lease_ttl() -> float:
    """租约 TTL（秒）：``FACHUAN_AGENT_POOL_LEASE_TTL_S``，缺省/非法时用 3600。"""
    raw = (os.environ.get(LEASE_TTL_ENV, "") or "").strip()
    if not raw:
        return DEFAULT_LEASE_TTL_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r 不是数字，按默认 %s 秒处理", LEASE_TTL_ENV, raw, DEFAULT_LEASE_TTL_SECONDS)
        return DEFAULT_LEASE_TTL_SECONDS
    if value <= 0:
        logger.warning("%s=%r 不是正数，按默认 %s 秒处理", LEASE_TTL_ENV, raw, DEFAULT_LEASE_TTL_SECONDS)
        return DEFAULT_LEASE_TTL_SECONDS
    return value


def process_count() -> int:
    """本机进程数（口径同 ``key_pool.process_count``）：未配 / 非法时按 1 个进程处理。"""
    for name in (PROCESS_COUNT_ENV, FALLBACK_PROCESS_COUNT_ENV):
        raw = (os.environ.get(name) or "").strip()
        if not raw:
            continue
        try:
            return max(1, min(int(raw), 32))
        except ValueError:
            logger.warning("%s=%r 不是整数，按 1 个进程处理", name, raw)
            return 1
    return 1


def degraded_capacity(size: int) -> int:
    """降级路径（无 Redis）的进程内并发上限：全局容量按进程数折算，至少 1。

    为什么要折算：Redis 不可用时容量只能在进程内按 ``size`` 各自计数，
    3 个进程各开 ``size`` 个就等于把全机容量放大三倍。
    """
    return max(1, int(size) // process_count())


class _RedisGateUnavailable(Exception):
    """闸门操作失败（Redis 连不上 / 报错）。

    与「执行位已满」是两回事：满员是**正常排队的结论**，闸门不可用是**降级信号**
    （见 ``PiProcessPool._acquire_redis_slot``）。
    """


def _redis_sync_client() -> Any:
    """原生 Redis 客户端（同步；与 event_bus 同源判定）。"""
    from ..services.event_bus import raw_redis_client

    return raw_redis_client()


class _RedisGate:
    """跨 worker 共享执行位的 ZSET 租约闸门（自包含实现，不依赖 ``redis_lease``）。

    为什么不再是固定计数 INCR/DECR：计数没有身份。进程被 ``kill -9`` 后那个 +1 只能等
    键 TTL（旧值 300s，比 detached 任务上限 1800s 还短）整块归零，期间全机容量凭空少一格；
    而迟到的一次 DECR 又会把别的 worker 的占位抹掉。改成带身份的 ZSET 租约后：

    - 占位：清过期成员 → ZCARD 判满 → ZADD 自己，全在一段 Lua 里原子完成；
    - 释放：``ZREM`` 只删自己的 member，重复 / 迟到释放不误伤兄弟槽位；
    - 续期：只更新自己 member 的 score；member 已不在时返回 0，不复活被回收的租约；
    - 自愈：进程猝死后没人续期，成员到 TTL 自动被下一次占位清掉，容量自己回来。

    不是可重入锁——只做跨 worker 共享容量。
    """

    def __init__(
        self,
        key: str,
        size: int,
        *,
        lease_ttl_s: float | None = None,
        lease_id: str | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._key = key
        self._size = max(1, int(size))
        self._ttl_ms = int(max(1.0, lease_ttl_s if lease_ttl_s is not None else resolve_lease_ttl()) * 1000)
        self._lease_id = lease_id or uuid.uuid4().hex
        # 注入时钟只为一件事：把「租约过期 / 续期后不再过期」写成确定性单测。
        self._clock = clock or time.time
        self._acquired = False

    @property
    def lease_id(self) -> str:
        """本租约的身份（ZSET member）；日志与排障只打它，不带业务信息。"""
        return self._lease_id

    @property
    def ttl_ms(self) -> int:
        return self._ttl_ms

    def try_acquire(self) -> bool:
        """试着占一个执行位。

        Returns:
            ``True`` = 占到了；``False`` = 容量已满（**正常排队信号**）。

        Raises:
            _RedisGateUnavailable: Redis 连不上或占位脚本报错（**降级信号**）。

        S37-09（2026-11-23 二轮审计）：原实现是裸 except + return False——
        把「Redis 故障」和「容量满」混成同一个返回值，且一行日志都不留。

        EVAL 只发一次且整段原子：脚本报错时不知道 ZADD 有没有落地，所以不盲补 ZREM
        （补错了会少算一个在跑的 worker，反而放开超额）；真落地了也带 TTL，
        一个 TTL 后自愈。这比「永久泄漏」和「超额放行」两者都轻。
        """
        client = _redis_sync_client()
        if client is None:
            raise _RedisGateUnavailable("Redis 客户端不可用")
        now_ms = int(self._clock() * 1000)
        try:
            granted = int(
                client.eval(_GATE_ACQUIRE_SCRIPT, 1, self._key, now_ms, self._ttl_ms, self._size, self._lease_id)
            )
        except _GATE_ERRORS as exc:
            raise _RedisGateUnavailable(str(exc)) from exc
        if granted != 1:
            return False
        self._acquired = True
        return True

    def renew(self) -> bool:
        """续期自己那条租约（score 推到 now+TTL，并把键 TTL 一起延长）。

        Returns:
            ``True`` = 续期成功；``False`` = 自己的 member 已不在 ZSET 里
            （租约被 TTL 回收 / 键被清空），本进程已不再占位。

        Raises:
            _RedisGateUnavailable: Redis 连不上或续期脚本报错。
        """
        if not self._acquired:
            return False
        client = _redis_sync_client()
        if client is None:
            raise _RedisGateUnavailable("Redis 客户端不可用")
        expire_at = int(self._clock() * 1000) + self._ttl_ms
        try:
            renewed = int(client.eval(_GATE_RENEW_SCRIPT, 1, self._key, self._lease_id, expire_at, self._ttl_ms))
        except _GATE_ERRORS as exc:
            raise _RedisGateUnavailable(str(exc)) from exc
        return renewed == 1

    def release(self) -> None:
        """归还执行位：只 ZREM 自己的 member（幂等，重复调用不发第二次）。"""
        if not self._acquired:
            return
        self._acquired = False
        client = _redis_sync_client()
        if client is None:
            return
        try:
            client.eval(_GATE_RELEASE_SCRIPT, 1, self._key, self._lease_id)
        except _GATE_ERRORS:
            # best-effort 释放并发槽位：Redis 抖动不应中断调用方，
            # 但要留痕——否则槽位泄漏表现为「后面全部排队超时」，无从查起。
            logger.warning("释放并发槽位失败 key=%s lease=%s", self._key, self._lease_id, exc_info=True)


def _try_redis_slot(size: int) -> _RedisGate | None:
    """Redis 可用返回分布式租约闸门；不可用返回 None（走进程内路径）。"""
    if _redis_sync_client() is None:
        return None
    return _RedisGate(_LEASE_KEY, size)
