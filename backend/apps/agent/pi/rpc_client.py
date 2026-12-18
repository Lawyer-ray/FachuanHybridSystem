"""pi RPC 客户端 —— Django 侧驱动 pi 子进程。

依据 pi 1.3.0 ``docs/rpc.md`` 的实现要点：

1. **JSONL 严格框定**：每条记录一个 JSON + LF。不能用通用 line reader——
   Node 的 ``readline`` 会把 U+2028/U+2029 当换行，而它们在 JSON 字符串里合法。
   这里用二进制读 pipe 再按 ``b"\\n"`` 切分。
2. **命令按 id 关联**：命令处理是异步的，不能假设响应顺序。
3. **运行结束用 ``agent_settled``**：``agent_end`` 之后还可能有重试 / 压缩 / steering。
4. **stdout 只放协议**：诊断信息在 stderr，不解析 stderr。
5. **session 归属**：默认按会话给 ``--session-dir`` + ``--session-id``，让 pi
   自己管上下文与 compaction（见 ``session_store.py``）；只在没有 session_id
   （脚本 / 单测）时才用 ``--no-session``。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import tempfile
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..backends.process_group import terminate_process_group
from ..backends.toolface import tool_prefix

logger = logging.getLogger(__name__)

PI_BIN_ENV = "FACHUAN_PI_BIN"
APPROVAL_EXTENSION_ENV = "FACHUAN_PI_APPROVAL_EXTENSION"
#: 记忆注入 extension（可选）。文件缺失时只告警不阻断——记忆是增强能力，
#: 与审批网关的 fail-closed 策略刻意不同。
MEMORY_EXTENSION_ENV = "FACHUAN_PI_MEMORY_EXTENSION"
#: 工具结果守卫 extension（可选）。剥离内部字段 / 出参敏感号码兜底脱敏 /
#: 不可见字符扫描。缺失时只告警不阻断——它是质量增强，不是安全闸门
#: （真正的安全闸门是审批 extension，那个 fail-closed）。
TOOL_RESULT_GUARD_ENV = "FACHUAN_PI_TOOL_RESULT_GUARD_EXTENSION"
#: 压缩接管 extension（可选）：把 pi 的 LLM 自由摘要换成确定性编译，
#: 保住案号/当事人/金额/期限/引用台账。缺失时回退 pi 默认摘要——压缩是
#: 增强能力，不能因为文件缺失就让会话不可用。
COMPACTION_EXTENSION_ENV = "FACHUAN_PI_COMPACTION_EXTENSION"
#: 只向模型声明法穿 MCP 工具。pi 默认还带 read/bash/edit/write 四个内置工具，
#: 它们能以 Django 进程的权限读写文件、执行命令，且不在审批清单内——
#: 一段藏在工具输出里的提示注入就能免审批执行 bash。按 cli.md，``--tools``
#: 以 ``mcp__`` 开头的条目会整体替换工具选择，内置工具不再声明。
#:
#: **为什么现在多了 ``tool_search``**：工具面分层后（见
#: ``mcp_server/tool_tiers.py``）大部分业务工具是 ``deferred`` 暴露——不声明
#: 给模型，只能由 ``tool_search`` 按需加载。而 ``--tools`` 是**白名单**：
#: 不显式列出 ``tool_search``，那 350+ 个 deferred 工具就**永远不可达**
#: （模型说「我去查」，但没有 search 工具，只能用可见的 70 个）。
#: 按 cli.md：「只有 ``tool_search``，如果列出，才能加载它」。
#:
#: **安全边界仍然在**：``tool_search`` 只能发现/加载 MCP 工具（它不提供
#: 任何文件系统或 shell 能力），而加载后的每个调用照旧过 ``tool_call``
#: 钩子 → 四级审批。列它进来不会打开任何新攻击面。
#: 前缀取值由 ``toolface.tool_prefix()`` 拼出；``tool_search`` 是 pi 内置元工具
#: （不带 MCP 前缀）。TS 侧无法 import Python 常量，
#: ``approval-gate.ts`` / ``tool-result-guard.ts`` 的前缀文本由
#: ``tests/ci/unit/agent/test_toolface.py`` 做跨语言不变量比对。
TOOL_SELECTION = f"{tool_prefix()}*,tool_search"
_READ_CHUNK = 65536
_SHUTDOWN_TIMEOUT = 5.0
_STDERR_LINE_LIMIT = 500
#: 关闭前写 abort 的 drain 超时（写不进去就算了，后面还有 kill 兜底）
_ABORT_DRAIN_TIMEOUT = 1.0
#: compact 命令的等待上限。压缩在 pi 侧可能要跑一次完整 LLM 摘要
#: （压缩接管 extension 生效时是确定性编译，秒回；回退默认摘要时是一次
#: 真实 LLM 调用），默认 30 秒命令超时会在半路掐断它。
_COMPACT_TIMEOUT = 300.0


class PiError(RuntimeError):
    """pi 子进程或协议层错误。"""


class PiNotAvailableError(PiError):
    """pi 可执行文件缺失或版本不可用。"""


def _int_or_none(value: Any) -> int | None:
    """pi 数值字段容错转换：非数字（含 None / bool）返回 None，不编造 0。"""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def parse_context_usage(stats: dict[str, Any]) -> tuple[int | None, int | None]:
    """从 ``get_session_stats`` 的返回里取 ``(已用 token, 上下文窗口)``。

    水位是事实陈述：拿不到就返回 None，编造 0 会把「不知道」伪装成
    「上下文是空的」——前者要查链路，后者说明一切正常，运营信号完全不同。
    """
    usage = stats.get("contextUsage")
    if not isinstance(usage, dict):
        return None, None
    return _int_or_none(usage.get("tokens")), _int_or_none(usage.get("contextWindow"))


@dataclass(slots=True)
class PiEvent:
    """pi 推上来的一条记录。"""

    kind: str  # "response" | "event" | "extension_ui"
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def event_type(self) -> str:
        return str(self.raw.get("type") or "")


def resolve_pi_bin() -> str:
    """定位 pi 可执行文件；缺失时抛错而不是静默降级。"""
    configured = os.environ.get(PI_BIN_ENV, "").strip()
    if configured:
        if not Path(configured).exists():
            raise PiNotAvailableError(f"{PI_BIN_ENV} 指向的文件不存在: {configured}")
        return configured
    found = shutil.which("pi")
    if not found:
        raise PiNotAvailableError(
            f"未找到 pi 可执行文件。请安装 @earendil-works/pi-coding-agent，或通过环境变量 {PI_BIN_ENV} 指定路径。"
        )
    return found


def default_approval_extension() -> str:
    """本 app 内置的审批 extension 路径。"""
    configured = os.environ.get(APPROVAL_EXTENSION_ENV, "").strip()
    if configured:
        return configured
    return str(Path(__file__).resolve().parent / "approval-gate.ts")


def default_memory_extension() -> str:
    """本 app 内置的记忆注入 extension 路径。"""
    configured = os.environ.get(MEMORY_EXTENSION_ENV, "").strip()
    if configured:
        return configured
    return str(Path(__file__).resolve().parent / "memory-inject.ts")


def default_compaction_extension() -> str:
    """本 app 内置的压缩接管 extension 路径。"""
    configured = os.environ.get(COMPACTION_EXTENSION_ENV, "").strip()
    if configured:
        return configured
    return str(Path(__file__).resolve().parent / "compaction-takeover.ts")


def default_tool_result_guard_extension() -> str:
    """本 app 内置的工具结果守卫 extension 路径。"""
    configured = os.environ.get(TOOL_RESULT_GUARD_ENV, "").strip()
    if configured:
        return configured
    return str(Path(__file__).resolve().parent / "tool-result-guard.ts")


def resolve_extensions(primary: str | None = None, *, memory_injection: bool = True) -> list[str]:
    """要加载的 extension 列表（审批在前，其余按注入顺序）。

    审批 extension 必须永远存在（工具调用的人工闸门）；记忆注入与结果守卫
    是可选的——文件缺失时只告警不阻断，因为它们是增强能力，缺了对话仍可
    正常进行。这与审批的 fail-closed 策略刻意不同：不能把「没有记忆」或
    「没有结果守卫」当成致命故障。

    ``memory_injection=False`` 时不加载记忆注入（隔离运行用：综合结论是对几栏
    回答的客观合并，不该带上律师的个人记忆）。审批永远加载，不受此开关影响。
    """
    extensions = [primary or default_approval_extension()]
    optional = (
        ("记忆注入", default_memory_extension() if memory_injection else ""),
        ("工具结果守卫", default_tool_result_guard_extension()),
        ("压缩接管", default_compaction_extension()),
    )
    for label, path in optional:
        if not path:
            continue
        if path in extensions:
            continue
        if not Path(path).exists():
            logger.warning("%s extension 不存在，本次会话不加载: %s", label, path)
            continue
        extensions.append(path)
    return extensions


def _clean_env() -> dict[str, str]:
    """构造子进程环境，剔除会干扰模型选择的继承变量。

    若 Django 本身跑在一个 pi 会话里（例如开发时用 pi 启动服务），
    ``PI_PROVIDER`` / ``PI_MODEL`` / ``PI_SESSION_*`` 会被子进程继承，
    覆盖我们生成的 models.json，导致 pi 去连完全无关的 provider
    （实际表现为每次请求都 ``Connection error`` 并重试 3 次）。
    这些变量一律不传给 agent 子进程。
    """
    noisy_prefixes = (
        "PI_PROVIDER",
        "PI_MODEL",
        "PI_SESSION",
        "PI_MCP",
        "PI_THINKING",
        "PI_REASONING",
        # 注意：不剔 PI_CODING_AGENT_DIR——那正是我们用来指定隔离配置目录的
        # 变量，剔掉后 pi 会回落到用户级 ~/.pi/agent，我们写的 models.json
        # （含 fachuan provider）被完全忽略，报 Unknown provider "fachuan"。
    )
    # 代理会阻断内网 LLM 网关：开发机的 HTTP(S)_PROXY 指向本地代理，
    # 而 NO_PROXY 往往只含 localhost，pi 连内网网关时会走代理绕一圈，
    # 表现为 ``Connection error`` 并重试 3 次。agent 只连内网服务，不需要代理。
    proxy_keys = {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    }
    return {
        key: value for key, value in os.environ.items() if not key.startswith(noisy_prefixes) and key not in proxy_keys
    }


class PiRpcSession:
    """一条 pi RPC 子进程的生命周期封装。"""

    def __init__(
        self,
        *,
        cwd: str,
        model: str | None = None,
        provider: str | None = None,
        extension_path: str | None = None,
        extra_env: dict[str, str] | None = None,
        command_timeout: float = 30.0,
        session_dir: str | None = None,
        session_id: str | None = None,
        tool_selection: str | None = None,
        exclude_tools: frozenset[str] | None = None,
        skill_paths: list[str] | None = None,
        append_system_prompt: str | None = None,
        memory_injection: bool = True,
    ) -> None:
        self._cwd = cwd
        self._session_dir = session_dir
        self._session_id = session_id
        self._model = model
        self._provider = provider
        #: 工具面选择（``--tools``）。``None`` 用全量业务工具；
        #: 子 agent 传只读白名单（见 services/subtask.readonly_tool_selection）。
        #: 作为构造参数而不是全局常量：子 agent 与主会话必须能在同一进程内
        #: 并发存在，全局常量会让两边互相覆盖。
        self._tool_selection = tool_selection or TOOL_SELECTION
        #: 要从工具面**摘除**的工具（``--exclude-tools``）。为什么不能靠
        #: ``--tools`` 表达排除：它是正向白名单，条目只做 ``^pattern$`` 匹配，
        #: 且 ``-name`` 修饰符不许与通配符混用（pi 1.6.0 cli.md / parseArgs）。
        #: 空集合 = 一个都不摘，``_build_args`` 与引入本参数前逐字一致。
        self._exclude_tools: frozenset[str] = frozenset(exclude_tools or ())
        #: Agent Skills 注入面（``--skill``，可重复）。空列表表示本次不注入
        #: 任何技能——配合恒定的 ``--no-skills``（见 :meth:`_build_args`），
        #: 宿主机的用户级技能目录永远不会混进律师的生产会话。
        #:
        #: **仅兼容旧路径**：方案 A 之后技能不再落盘，生产每轮恒传 ``[]``；
        #: 保留这个参数只为让既有单测与「手工塞目录调试」仍可用。
        self._skill_paths: list[str] = list(skill_paths) if skill_paths else []
        #: 追加到系统提示末尾的技能索引块（``--append-system-prompt``）。
        #:
        #: 为什么是「追加」而不是替换：pi 的系统提示是运行时拼出来的（工具说明、
        #: 项目指令、addendum 各成一段），键在 ``--system-prompt`` 上会整段顶掉
        #: 工具说明，模型就不知道 ``tool_search`` 该怎么用。``--append-system-prompt``
        #: 走 ``<addendum>`` 段，与 pi 自己的分段互不干扰（1.6.0 实测）。
        #: 块首必须是 markdown 标题，不能是路径形态——pi 会先按「这兴许是个文件」
        #: 去 ``existsSync``（见 ``prompt_block.BLOCK_HEADING``）。
        self._append_system_prompt = append_system_prompt
        #: 是否加载记忆注入 extension（见 :func:`resolve_extensions`）。
        self._memory_injection = memory_injection
        self._extension = extension_path if extension_path is not None else default_approval_extension()
        self._extra_env = extra_env or {}
        self._command_timeout = command_timeout
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._events: asyncio.Queue[PiEvent | None] = asyncio.Queue()
        # 双索引：pi 的 response 只回显 `command`（不回 id），两种键都要能命中。
        # 同命令并发必须 FIFO 取首个未完成者，否则后者覆盖前者、先到者白等到超时（F4）。
        self._pending_by_id: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_by_command: dict[str, deque[asyncio.Future[dict[str, Any]]]] = {}
        self._next_id = 0
        #: 本进程已开始的模型轮次数（pi 的 ``turn_start`` 事件计数）。pi 没有
        #: max-turns 开关，轮数上限由调用方据此判定并 ``abort``（见 ``pi_backend``）。
        self._turns_started = 0

    # ── 生命周期 ────────────────────────────────────────────────────────────

    def _build_args(self, pi_bin: str) -> list[str]:
        """拼 pi 启动参数（抽成独立方法：单测要断言技能参数的顺序与存在性，
        不想为此真拉一个子进程）。"""
        # --approve：RPC 模式无法弹交互式信任提示，项目级 .pi/mcp.json 会被忽略。
        # 工作目录是本 app 自己创建的临时目录（内容由我们控制），可直接信任。
        args: list[str] = [
            pi_bin,
            "--mode",
            "rpc",
            "--approve",
            "--tools",
            self._tool_selection,
        ]
        if self._exclude_tools:
            args.extend(["--exclude-tools", ",".join(sorted(self._exclude_tools))])
        # 多个 --extension：审批网关 + 记忆注入（可关）+ 结果守卫 + 压缩接管。pi 支持重复传该参数。
        for extension in resolve_extensions(self._extension, memory_injection=self._memory_injection):
            args.extend(["--extension", extension])
        # 上下文管理交给 pi：每会话一个 session 文件，pi 负责裁剪与自动 compaction。
        # 没有 session_id 时退回 --no-session（脚本/测试场景）。
        if self._session_dir and self._session_id:
            args.extend(["--session-dir", self._session_dir, "--session-id", self._session_id])
        else:
            args.append("--no-session")
        # 技能面必须「先全关、再显式开」：pi 默认会自动发现 ~/.agents/skills 与
        # ~/.pi 下的用户级技能——那是宿主机环境，内容不受本仓库管控（可能是
        # 开发者自装的无关技能，甚至是与法穿操作规范冲突的指引），律师的生产
        # 会话绝不能加载它们。--no-skills 关掉全部自动发现后，再逐个注入本会话
        # 显式选择的技能；pi 的 updateSkillsFromPaths 在两者并存时只认显式列表
        # （noSkills 且无显式路径才是「零技能」）。
        args.append("--no-skills")
        # 仅兼容旧路径：生产不再传技能目录（技能不落盘），这里恒为空；保留循环
        # 只为让既有单测与手工调试仍能显式挂目录。
        for skill_path in self._skill_paths:
            args.extend(["--skill", skill_path])
        if self._append_system_prompt:
            # 技能索引进系统提示：--no-skills + 零路径关死宿主机技能面，索引块是
            # 模型知道「还有哪些技能可用」的唯一来源（pi 无 read/bash 工具时
            # 自己**不生成** <available_skills>，见系统提示源码）。
            args.extend(["--append-system-prompt", self._append_system_prompt])
        if self._provider:
            args.extend(["--provider", self._provider])
        if self._model:
            args.extend(["--model", self._model])
        return args

    async def start(self) -> None:
        if self._proc is not None:
            return
        # 审批 extension 是工具调用的唯一人工闸门。文件缺失时若只告警继续，
        # 等于所有高危工具裸奔（服务端清单只过滤「到达的回调」，没回调就没拦截），
        # 所以这里 fail-closed：拒绝启动。放在定位 pi 之前，便于无 pi 环境也能测到。
        if not self._extension or not Path(self._extension).exists():
            raise PiError(f"审批 extension 不存在，拒绝启动 pi（避免工具调用失去审批约束）: {self._extension}")
        pi_bin = resolve_pi_bin()
        args = self._build_args(pi_bin)

        env = {**_clean_env(), **self._extra_env}
        self._proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=self._cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            # 自成进程组：pi 自己 spawn 的 extension / 工具子进程随之可被整组回收。
            start_new_session=True,
        )
        self._reader_task = asyncio.create_task(self._read_stdout())
        # stderr 必须有人消费：pi 的诊断全走 stderr，管道缓冲（约 64KB）写满后
        # pi 会阻塞在写端，表现为整个请求卡死。这里顺手把内容记进日志，
        # extension 加载失败一类的问题才有迹可循。
        self._stderr_task = asyncio.create_task(self._drain_stderr())
        logger.info(
            "pi RPC 已启动 pid=%s cwd=%s model=%s",
            self._proc.pid,
            self._cwd,
            self._model,
        )

    async def close(self, *, abort_running: bool = False) -> None:
        """关闭 stdin 请求优雅退出；超时则强杀。

        Args:
            abort_running: 关闭前先中止在途运行。用户主动停止 / 客户端断开时
                传 ``True``，让 provider 侧请求尽快结束（省钱）。正常跑完的路径
                保持 ``False``——那时已无在途运行，多发一条 abort 只会多一次握手。
        """
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if abort_running and proc.returncode is None:
            # 进程已摘出 self._proc，_send() 会因「未启动」失败；直接写 stdin。
            await self._abort_before_close(proc)
        for attr in ("_reader_task", "_stderr_task"):
            task = getattr(self, attr)
            if task is not None:
                task.cancel()
                # return_exceptions=True：取消产生的 CancelledError 作为结果装箱，不向上抛。
                # 返回值是有意丢弃的（收尾阶段不关心协程结果），显式赋值避免误判为无效语句。
                _ = await asyncio.gather(task, return_exceptions=True)
                setattr(self, attr, None)
        try:
            if proc.stdin is not None and not proc.stdin.is_closing():
                proc.stdin.close()
            await asyncio.wait_for(proc.wait(), timeout=_SHUTDOWN_TIMEOUT)
        except (TimeoutError, ProcessLookupError):
            with contextlib.suppress(Exception):
                await terminate_process_group(proc)
        finally:
            self._events.put_nowait(None)
            for fut in list(self._pending_by_id.values()):
                if not fut.done():
                    fut.set_exception(PiError("pi 进程已关闭"))
            self._pending_by_id.clear()
            self._pending_by_command.clear()

    async def __aenter__(self) -> PiRpcSession:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def turns_started(self) -> int:
        """已开始的模型轮次数（每次 LLM 调用一轮）。"""
        return self._turns_started

    async def _abort_before_close(self, proc: asyncio.subprocess.Process) -> None:
        """关闭前的最后一搏：直接往 stdin 写 clear_queue + abort。

        不复用 ``_send()``：它要等 response，而此刻读协程即将被取消，等不到。
        """
        if proc.stdin is None or proc.stdin.is_closing():
            return
        payloads = ({"type": "clear_queue", "id": "close-clear"}, {"type": "abort", "id": "close-abort"})
        try:
            for payload in payloads:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            await asyncio.wait_for(proc.stdin.drain(), timeout=_ABORT_DRAIN_TIMEOUT)
        except (TimeoutError, ConnectionResetError, BrokenPipeError, RuntimeError):
            logger.debug("关闭前 abort 写入失败（进程可能已退出）", exc_info=True)

    # ── stdout 读取（二进制按 LF 切分） ─────────────────────────────────────

    async def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        buffer = bytearray()
        try:
            while True:
                chunk = await proc.stdout.read(_READ_CHUNK)
                if not chunk:
                    break
                buffer.extend(chunk)
                while (idx := buffer.find(b"\n")) >= 0:
                    line = bytes(buffer[:idx]).rstrip(b"\r")
                    del buffer[: idx + 1]
                    if line:
                        self._dispatch_line(line)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("pi stdout 读取失败")
        finally:
            self._events.put_nowait(None)

    async def _drain_stderr(self) -> None:
        """持续消费 stderr 并记日志（防管道写满卡死；诊断信息可查）。"""
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        buffer = bytearray()
        try:
            while True:
                chunk = await proc.stderr.read(_READ_CHUNK)
                if not chunk:
                    break
                buffer.extend(chunk)
                while (idx := buffer.find(b"\n")) >= 0:
                    line = bytes(buffer[:idx]).decode("utf-8", "replace").strip()
                    del buffer[: idx + 1]
                    if line:
                        logger.info("pi stderr: %s", line[:_STDERR_LINE_LIMIT])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("pi stderr 读取结束", exc_info=True)

    def _dispatch_line(self, line: bytes) -> None:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("pi 输出非 JSON 行，已忽略: %s", line[:200])
            return
        if not isinstance(record, dict):
            return

        rtype = record.get("type")
        if rtype == "response":
            # pi 的 response 不带我们发过去的 ``id``（回显的是 ``command``），
            # 按 id 匹配会永远落空 → prompt() 等到超时，前端表现为「(无内容)」。
            # 优先按 id 匹配，退化按 command 匹配。
            cmd_id = record.get("id")
            fut = self._pending_by_id.pop(str(cmd_id), None) if cmd_id is not None else None
            if fut is None:
                command = record.get("command")
                if command is not None:
                    fut = self._pop_next_for_command(str(command))
            if fut is not None and not fut.done():
                fut.set_result(record)
            else:
                self._events.put_nowait(PiEvent("response", record))
            return

        if rtype == "extension_ui_request":
            self._events.put_nowait(PiEvent("extension_ui", record))
            return

        if rtype == "turn_start":
            self._turns_started += 1
        self._events.put_nowait(PiEvent("event", record))

    # ── 命令 ────────────────────────────────────────────────────────────────

    def _pop_next_for_command(self, command: str) -> asyncio.Future[dict[str, Any]] | None:
        """按 command 取**首个未完成**的 future（FIFO），并把它的 id 索引一并清掉。"""
        queue = self._pending_by_command.get(command)
        if not queue:
            return None
        while queue:
            fut = queue.popleft()
            if fut.done():
                continue
            for cmd_id, candidate in list(self._pending_by_id.items()):
                if candidate is fut:
                    self._pending_by_id.pop(cmd_id, None)
                    break
            if not queue:
                self._pending_by_command.pop(command, None)
            return fut
        self._pending_by_command.pop(command, None)
        return None

    async def _send(self, payload: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
        """发一条 RPC 命令并等响应。

        ``timeout`` 缺省用构造时的 ``command_timeout``；只有耗时不可预估的
        命令（如 compact，要等一次 LLM 摘要）才需要单独放宽。
        """
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise PiError("pi 进程未启动")
        self._next_id += 1
        cmd_id = str(self._next_id)
        payload["id"] = cmd_id
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_by_id[cmd_id] = fut
        # pi 的 response 只回 command，不回 id；command 键用 FIFO 队列，支持同命令并发
        command = payload.get("type")
        if isinstance(command, str):
            self._pending_by_command.setdefault(command, deque()).append(fut)
        try:
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
                await proc.stdin.drain()
            except (OSError, RuntimeError) as exc:
                # 管道已断（BrokenPipe/ConnectionReset 等）：翻译成 PiError，与同文件
                # abort/clear_queue 只认 PiError 的口径一致；登记由外层 finally 清掉。
                raise PiError(f"写入 pi 命令失败: {exc}") from exc
            effective_timeout = self._command_timeout if timeout is None else timeout
            return await asyncio.wait_for(fut, timeout=effective_timeout)
        finally:
            self._pending_by_id.pop(cmd_id, None)
            if isinstance(command, str):
                queue = self._pending_by_command.get(command)
                if queue is not None:
                    with contextlib.suppress(ValueError):
                        queue.remove(fut)
                    if not queue:
                        self._pending_by_command.pop(command, None)

    async def prompt(self, message: str) -> None:
        """发送一条 prompt。返回只代表「已接受」，不代表跑完。"""
        resp = await self._send({"type": "prompt", "message": message})
        if resp.get("success") is not True:
            raise PiError(f"prompt 被拒绝: {resp.get('error')}")

    async def steer(self, message: str) -> str:
        """运行中插话：当前 assistant turn 的工具调用跑完、下次 LLM 调用前生效。

        Returns:
            pi 的 ``data.disposition``（``queued`` / ``handled``）。

        Raises:
            PiError: 命令被拒（典型：当前没在跑）。
        """
        return await self._queue_message("steer", message)

    async def follow_up(self, message: str) -> str:
        """追加一轮：agent 干完当前所有活（无工具调用、无 steering）后再跑。

        Returns:
            pi 的 ``data.disposition``。

        Raises:
            PiError: 命令被拒。
        """
        return await self._queue_message("follow_up", message)

    async def _queue_message(self, command: str, message: str) -> str:
        """steer / follow_up 共用的投递逻辑（两者协议形状一致）。"""
        resp = await self._send({"type": command, "message": message})
        if resp.get("success") is not True:
            raise PiError(f"{command} 被拒绝: {resp.get('error')}")
        data = resp.get("data")
        if isinstance(data, dict):
            return str(data.get("disposition") or "queued")
        return "queued"

    async def get_session_stats(self) -> dict[str, Any]:
        """取会话统计（token 计数 / 成本 / 上下文水位）。

        返回 pi 的 ``data``，形状::

            {"tokens": {...}, "cost": ..., "contextUsage": {"tokens", "contextWindow", "percent"}}

        水位解析见 :func:`parse_context_usage`。这里**不校验 success**：统计是
        尽力而为的增强数据，调用方（chat_service）本来就按「拿不到就算了」
        容错，抛 PiError 与返回空 dict 对它是等价的，少一条分支。
        """
        resp = await self._send({"type": "get_session_stats"})
        data = resp.get("data")
        return data if isinstance(data, dict) else {}

    async def compact(self) -> dict[str, Any]:
        """同步执行一次上下文压缩（等压缩完成后才返回）。

        与 ``get_session_stats`` 刻意不同：**必须**校验 success——静默吞掉
        失败会让调用方以为压缩成功，前端水位条不降、下一轮照旧贵，
        用户完全没有渠道发现。超时放宽见 ``_COMPACT_TIMEOUT``。
        """
        resp = await self._send({"type": "compact"}, timeout=_COMPACT_TIMEOUT)
        if resp.get("success") is not True:
            raise PiError(f"compact 被拒绝: {resp.get('error')}")
        data = resp.get("data")
        return data if isinstance(data, dict) else {}

    async def abort(self) -> bool:
        """中止当前运行；返回是否成功送达。

        调用时机是「用户点了停止」——此时前端已断开，但 pi 子进程仍在跑，
        provider 侧请求已发出。不发 abort 直接关进程，模型会在服务端跑完
        （继续烧 token），只是结果没人接收。

        按 ``rpc-commands.md`` 的交互式 Esc 语义，abort 后排队消息仍会继续；
        用户按停止的意思是「全停」，所以先 ``clear_queue`` 再 ``abort``。
        """
        cleared = await self.clear_queue()
        if cleared:
            logger.info("pi 运行中止前撤回排队消息 %s 条", len(cleared))
        try:
            resp = await self._send({"type": "abort"})
        except (PiError, TimeoutError):
            logger.warning("abort 发送失败（进程可能已退出）", exc_info=True)
            return False
        return resp.get("success") is True

    async def clear_queue(self) -> list[str]:
        """撤回排队的 steering / follow-up 消息，返回被撤回的文本。

        不是所有版本都支持该命令；失败按「无排队消息」处理，不阻断中止流程。
        """
        try:
            resp = await self._send({"type": "clear_queue"})
        except (PiError, TimeoutError):
            return []
        data = resp.get("data")
        if not isinstance(data, dict):
            return []
        texts: list[str] = []
        for key in ("steering", "followUp"):
            values = data.get(key)
            if isinstance(values, list):
                texts.extend(str(value) for value in values)
        return texts

    def drain_events(self) -> AsyncIterator[PiEvent]:
        """消费事件流；进程结束时迭代器自然结束。"""
        return self._iter_events()

    async def _iter_events(self) -> AsyncIterator[PiEvent]:
        while True:
            item = await self._events.get()
            if item is None:
                return
            yield item


def make_temp_workdir(prefix: str = "fachuan-agent-") -> str:
    """为一次会话准备隔离工作目录。"""
    return tempfile.mkdtemp(prefix=prefix)
