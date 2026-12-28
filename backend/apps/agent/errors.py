"""Agent 错误码：typed error → SSE ``error`` 帧的**唯一**投影点。

## 为什么需要它

``ErrorEvent`` 原来只有 ``message: str``，前端 ``domain/error.ts`` 只能对中文
文案做 ``includes`` 归类——后端改一个字（「当前使用人数较多」→「当前使用的人
较多」）前端就静默退回「未知错误」，而且「服务端知道但没说」的东西（哪个后端、
哪个模型、还能等几秒、是哪把 key）前端一个都拿不到，律师也没法把问题描述清楚
去求助（只能截屏）。

## 形状：typed error + 边缘投影（不是全局错误码枚举表）

照 magpie ``internal/gui/api.go:3774`` 的 ``fail()``：那里**没有**一个集中的
错误码枚举，而是每个 domain 定义 typed error 结构体（``RuntimeUnavailableError``
/ ``NoModelsError`` / ``ShareError`` …），HTTP 边缘用 ``errors.As`` 把它们投影成
``code`` + 若干「人能拿去修」的字段。这样做的好处是：错误**发生时**才知道的
上下文（哪个后端、哪个模型、还能等几秒）留在抛出点，边缘只做纯粹的翻译，不
需要回头去猜。

本模块就是那个边缘：:func:`project` 是异常 → 线路帧的唯一出口。**不要在其它
地方手写 ``{"type": "error", ...}``**：手写一次就多一份 code 拼写，而 code 是
前端分支的依据。

## 红线：``code`` 一旦发出就不能改语义

前端按 ``code`` 决定图标 / 是否可重发 / 该找谁（律师、管理员、还是上游网关）。
改一个已发布 code 的含义，等于让线上旧前端对着一份新字典做事——而且不会有
任何报错。要表达新情况就**新增** code，不复用旧 code。

## 与 ``_record_run`` 的 ``error_kind`` 的关系

``AgentRun.error_kind`` 是**历史账本**（DB 里的短串，如 ``queue_timeout``），
改名等于历史数据对不上；``code`` 是**线路契约**。两者刻意分开：前者可以继续
按运维口径演进，后者向前端承诺稳定。
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from .backends.base import BackendError, BackendErrorKind
from .sse_types import ErrorScope

#: ``detail["reason"]`` 的长度上限。技术原文只用于排障，不该把整段 traceback /
#: 上游 HTML 错误页顺着 SSE 推给浏览器。
_REASON_LIMIT = 240

#: 疑似密钥的片段（``sk-...`` / ``Bearer ...``）。``detail`` 会进前端日志与用户
#: 截图，而上游错误消息里偶尔会把 Authorization 头原样回显——这一步是兜底，
#: 不是许可：**调用方仍然不得主动把 key 放进 detail**。
_SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_\-]{4,})|(Bearer\s+[A-Za-z0-9._\-]{8,})", re.IGNORECASE)

#: 客户端可见的 ``detail["reason"]``：只放**分类结论**，绝不放异常原文。
#:
#: 异常原文（``str(exc)`` / ``exc.args``）常内嵌堆栈、上游 HTML 错误页、甚至回显的
#: Authorization 头；它顺着 SSE 推到浏览器就是 CodeQL 的 py/stack-trace-exposure
#: （error 级，本仓库门禁阈值 0，实测拦过两次）。原文由各调用点的 ``logger.exception``
#: 留档（配 ``run_id`` / ``trace_id`` 检索），客户端只需要「哪一类错、能不能重试」。
REASON_UPSTREAM = "upstream_error"
REASON_PI_UNAVAILABLE = "pi_unavailable"
REASON_POOL_QUEUE_TIMEOUT = "pool_queue_timeout"
REASON_UNKNOWN_BACKEND = "unknown_backend"
REASON_UNCLASSIFIED = "unclassified"

#: 网关 429 的 ``retry-after``（pi / SDK 常把它拼进异常消息）。
_RETRY_AFTER_RE = re.compile(r"retry[-_ ]?after[\"'=:\s]+(\d+)", re.IGNORECASE)


class AgentError(RuntimeError):
    """所有可投影错误的基类。

    ``code`` / ``scope`` 是**类级常量**：同一类错误在任何路径下必须给出同一个
    code，否则前端映射表又要退化成猜。上下文用 ``detail`` 带（实例级）。
    """

    #: 稳定线路错误码（snake_case，英文机器串，不是给人读的句子）。
    code: ClassVar[str] = "unknown"
    #: 谁来修：``account``（律师/账号）、``model``（后端或模型侧）、
    #: ``request``（这次请求本身）、``tool``（工具调用参数）、``unknown``。
    scope: ClassVar[ErrorScope] = "unknown"
    #: 兜底文案（中文，面向律师）。抛出时可用构造参数覆盖成更具体的说法。
    default_message: ClassVar[str] = "Agent 运行失败，请稍后重试"

    def __init__(self, message: str = "", **detail: Any) -> None:
        super().__init__(message or self.default_message)
        # 空值不占位：前端拿到 ``{"model": ""}`` 只会多一次无意义判断。
        # 字符串值一律过 ``_clip``（脱敏 + 截断）：``detail`` 会进前端日志与
        # 用户截图，抛错点未必意识到原文里可能有 key 或整段 traceback。
        self._detail: dict[str, Any] = {
            key: _clip(value) if isinstance(value, str) else value
            for key, value in detail.items()
            if value not in (None, "")
        }

    def detail(self) -> dict[str, Any]:
        """「人能拿去修」的参数（哪个后端 / 哪个模型 / 还能等几秒 / 哪把 key）。"""
        return dict(self._detail)


class RateLimitedError(AgentError):
    """上游限流（网关 429 / 每 key 并发上限）。

    ``scope="account"`` 而不是 ``model``：这不是「模型坏了」，而是「这个账号
    这一刻用得太快」——换一把 key 或退避几十秒就能过，律师自己能等。
    """

    code: ClassVar[str] = "rate_limited"
    scope: ClassVar[ErrorScope] = "account"
    default_message: ClassVar[str] = "模型网关限流，请稍后重试"


class QuotaExceededError(AgentError):
    """本地或租户级闸门已满（进程池排队超时 / 对比栏席位满）。

    与 :class:`RateLimitedError` 分开：那个是**上游**说「你太快」，这个是**我们
    自己**说「现在没有执行位」。前者要退避，后者只需等到有人跑完。
    """

    code: ClassVar[str] = "quota_exceeded"
    scope: ClassVar[ErrorScope] = "account"
    default_message: ClassVar[str] = "当前使用人数较多，请稍后重试"


class BackendUnavailableError(AgentError):
    """后端根本跑不起来（可执行文件缺失、runtime 未启动、网关未配置）。"""

    code: ClassVar[str] = "backend_unavailable"
    scope: ClassVar[ErrorScope] = "model"
    default_message: ClassVar[str] = "Agent 运行时不可用，请联系管理员（详见服务端日志）"


class CapabilityUnsupportedError(AgentError):
    """请求的能力这个后端没有（未知 agent kind、能力位为 ``False``）。"""

    code: ClassVar[str] = "capability_unsupported"
    scope: ClassVar[ErrorScope] = "request"
    default_message: ClassVar[str] = "当前后端不支持该能力，请换一栏或改用支持的后端"


class ContextOverflowError(AgentError):
    """上下文超出模型窗口。重试无用——必须压缩上下文或新开会话。"""

    code: ClassVar[str] = "context_overflow"
    scope: ClassVar[ErrorScope] = "request"
    default_message: ClassVar[str] = "上下文已超出模型窗口，请先压缩上下文或新开会话"


class UpstreamTimeoutError(AgentError):
    """上游超时（模型网关/推理服务没在时限内回应）。"""

    code: ClassVar[str] = "upstream_timeout"
    scope: ClassVar[ErrorScope] = "model"
    default_message: ClassVar[str] = "上游模型响应超时，请稍后重试"


class ToolArgumentsError(AgentError):
    """工具参数不合法（模型生成的参数过不了工具自己的校验）。

    当前没有线路发射点：工具参数错误先回给**模型**让它改（``tool_result
    .is_error``），并不直接给律师看。保留它是为了让工具边缘将来能直接投影，
    而不必临时发明一个 code。
    """

    code: ClassVar[str] = "tool_args_invalid"
    scope: ClassVar[ErrorScope] = "tool"
    default_message: ClassVar[str] = "工具调用参数不合法，已回给模型重试"


class AuthFailedError(AgentError):
    """身份/凭证问题（铸不出律师凭证、上游 401/403）。重试无用，要重新登录或找管理员。"""

    code: ClassVar[str] = "auth_failed"
    scope: ClassVar[ErrorScope] = "account"
    default_message: ClassVar[str] = "无法为当前用户签发工具访问凭证，请联系管理员"


class SessionNotFoundError(AgentError):
    """会话不存在或不属于当前用户（两者同一文案：不向试探者泄露归属）。"""

    code: ClassVar[str] = "session_not_found"
    scope: ClassVar[ErrorScope] = "request"
    default_message: ClassVar[str] = "会话不存在"


class TooManyAgentsError(AgentError):
    """一次选了太多栏（超过 ``multi.MAX_ANSWERS``）。"""

    code: ClassVar[str] = "too_many_agents"
    scope: ClassVar[ErrorScope] = "request"
    default_message: ClassVar[str] = "一次同时问的 agent 太多"


class DuplicateMessageError(AgentError):
    """这条用户消息已经提交过了（幂等键命中），本轮不再执行。

    它不是故障，是**去重的结论**：前端据此提示「已提交过」并拉一次历史，而不是
    弹「重试」——重试只会拿到同一条结论。``scope="request"``：换一次操作（新的
    键）就能过，不需要等也不需要找管理员。

    文案刻意带上「如未看到结果请稍后刷新本会话」：重复提交多半发生在「上一条的
    回答还在跑 / 刚断线重连」，律师真正需要知道的是「等结果」而不是「再试一次」。
    """

    code: ClassVar[str] = "duplicate_message"
    scope: ClassVar[ErrorScope] = "request"
    default_message: ClassVar[str] = "这条消息已经提交过了，不会重复执行；如未看到结果请稍后刷新本会话"


class TurnStillRunningError(AgentError):
    """同一会话的上一轮还在跑（断线后转后台续跑，未释放 live session）。

    为什么单独一个 code 而不是复用 ``quota_exceeded`` / ``backend_unavailable``：
    它不是「系统忙」也不是「后端坏了」，而是**有一个明确的、正在进行的任务**占着
    这个会话——律师看到「运行失败」只会以为出了故障，转而重发或去报障，而真相是
    他要等的那份答案正在写。同一句话在别处（``duplicate_message``）也是「等结果」，
    但那是幂等键命中、根本没跑这一轮，两者不能共用一个 code。

    文案必须可执行：此前这条路径落到兜底的「Agent 运行失败，请稍后重试」，用户看完
    既不知道该等多久也不知道答案还在。
    """

    code: ClassVar[str] = "turn_still_running"
    scope: ClassVar[ErrorScope] = "request"
    default_message: ClassVar[str] = "上一轮仍在后台继续跑，请稍候再发；也可以刷新本会话，答案写完后会直接出现"


#: 全部错误类型（顺序 = 文档顺序）。新增错误必须登记：``ERROR_CODES`` 与
#: ``test_agent_error_codes`` 都从这里取，漏登记 = 它没有稳定 code。
ERROR_TYPES: tuple[type[AgentError], ...] = (
    RateLimitedError,
    QuotaExceededError,
    BackendUnavailableError,
    CapabilityUnsupportedError,
    ContextOverflowError,
    UpstreamTimeoutError,
    ToolArgumentsError,
    AuthFailedError,
    SessionNotFoundError,
    TooManyAgentsError,
    DuplicateMessageError,
    TurnStillRunningError,
    AgentError,  # unknown：兜底，排最后
)

#: 已发布的全部 code（前端可据此做穷举映射）。
ERROR_CODES: frozenset[str] = frozenset(cls.code for cls in ERROR_TYPES)

#: 每个 code「人能拿去修」的 ``detail`` 键集合（任一出现即满足）。
#:
#: 为什么要把这张表写进**生产代码**而不是测试里：``code`` 是前端分支的唯一依据，
#: 而「切到哪个分支」往往需要一个可执行参数（等几秒？哪把 key？最多几栏？）。
#: 新增 code 时忘了带 detail，前端只能把律师推回「未知错误」那一屏——
#: 错误依旧是错的，只是现在看起来像坏的。表放在 code 定义旁边，改的人一眼看到；
#: ``test_error_code_registry`` 把它钉住（每个 code 必须登记，每条真实投影必须命中）。
#:
#: 空集 = **显式声明无需 detail**（例如纯粹的状态陈述），不是「忘了填」。
ERROR_DETAIL_KEYS: dict[str, frozenset[str]] = {
    # 限流：必须能告诉律师「等几秒」或「换哪把 key / 哪个模型」。
    "rate_limited": frozenset({"retry_after_seconds", "reason", "backend", "model"}),
    # 本地闸门：要能区分「池子满」与「对比席位满」。
    "quota_exceeded": frozenset({"limit", "reason"}),
    "backend_unavailable": frozenset({"reason"}),
    "capability_unsupported": frozenset({"reason"}),
    "context_overflow": frozenset({"reason"}),
    "upstream_timeout": frozenset({"reason"}),
    "tool_args_invalid": frozenset({"reason"}),
    "auth_failed": frozenset({"reason"}),
    # 会话不存在要带上是哪个会话：前端能据此刷新列表并挑下一个。
    "session_not_found": frozenset({"session_id", "reason"}),
    # 栏数超限要带上「选了几个 / 最多几个」：前端直接提示而不抠中文文案。
    "too_many_agents": frozenset({"requested", "max", "reason"}),
    # 重复提交：**显式声明无需 detail**。律师要做的动作只有「等结果 / 刷新会话」，
    # 没有任何参数可调；额外塞一个键只会让前端多一次无意义判断。
    "duplicate_message": frozenset(),
    # 上一轮仍在跑：同样**显式声明无需 detail**。这里刻意不发 ``retry_after_seconds``
    # ——``SessionBusyError`` 只带会话 id 一句话，抛出点并不知道那一轮还要跑多久
    # （长任务上限 1800s，编一个「等 30 秒」等于骗用户反复撞同一面墙）。
    "turn_still_running": frozenset(),
    "unknown": frozenset({"reason", "exc_type"}),
}

#: ``BackendErrorKind`` → ``(code, scope)``。
#:
#: 后端在边界处已经把自家异常收敛成 :class:`BackendError`（见 ``base.py`` 的
#: 映射表），这里再把它的粗分类翻成线路 code——两跳而不是一跳，是因为
#: ``BackendErrorKind`` 服务于「编排层选哪句文案」，它的取值可以随运维口径变，
#: 而 code 是向前端承诺过的稳定契约。两者混成一个枚举会让其中一方被迫冻结。
_BACKEND_KIND_CODES: dict[BackendErrorKind, tuple[str, ErrorScope]] = {
    BackendErrorKind.UNAVAILABLE: (BackendUnavailableError.code, BackendUnavailableError.scope),
    BackendErrorKind.BUSY: (QuotaExceededError.code, QuotaExceededError.scope),
    BackendErrorKind.AUTH: (AuthFailedError.code, AuthFailedError.scope),
    BackendErrorKind.RATE_LIMITED: (RateLimitedError.code, RateLimitedError.scope),
    BackendErrorKind.CONTEXT_OVERFLOW: (ContextOverflowError.code, ContextOverflowError.scope),
    BackendErrorKind.UNKNOWN: (AgentError.code, AgentError.scope),
}

#: ``PiError`` 只能看消息（pi 把子进程的失败原因包成同一个类型，见 ``base.py``
#: 的映射表说明）。顺序即优先级：429 的原文里常同时出现 ``timeout`` 的说明，
#: 先认限流才不会把「等 60 秒」讲成「上游超时」。
_PI_MESSAGE_RULES: tuple[tuple[re.Pattern[str], type[AgentError]], ...] = (
    (re.compile(r"retry[-_ ]?after|\b429\b|rate.?limit|too many requests", re.IGNORECASE), RateLimitedError),
    (re.compile(r"\b401\b|\b403\b|unauthor|forbidden|invalid.?api.?key", re.IGNORECASE), AuthFailedError),
    (
        re.compile(r"context.?length|context.?window|maximum context|too many tokens", re.IGNORECASE),
        ContextOverflowError,
    ),
    (re.compile(r"timed?\s?out|\btimeout\b", re.IGNORECASE), UpstreamTimeoutError),
)


#: 判断「上游那句话是写给人看的吗」：含中文就基本是（网关/运行时给中国用户写的
#: 提示语都是中文），纯英文/堆栈则是给运维看的。
_CJK_RE = re.compile(r"[\u4e00-\u9fa5]")


def _clip(text: str) -> str:
    """技术原文脱敏 + 截断（见 ``_SECRET_RE`` / ``_REASON_LIMIT`` 的理由）。"""
    cleaned = _SECRET_RE.sub("***", text or "").strip()
    return cleaned[:_REASON_LIMIT]


def _retry_after_seconds(text: str) -> int | None:
    """从上游原文里取 ``retry-after`` 秒数；取不到返回 ``None``（不编造）。"""
    match = _RETRY_AFTER_RE.search(text or "")
    if match is None:
        return None
    value = int(match.group(1))
    return value if 0 < value <= 3600 else None


def default_message_for(code: str) -> str:
    """code 的兜底中文文案（新增 code 忘了登记时退回最泛的一句）。"""
    for cls in ERROR_TYPES:
        if cls.code == code:
            return cls.default_message
    return AgentError.default_message


def _classify(exc: BaseException) -> tuple[str, ErrorScope, dict[str, Any], str]:
    """异常 → ``(code, scope, detail, message)``。

    每段 ``isinstance`` 对应一类来源，不是 ``switch``：一个异常只会命中第一个
    （``BackendError`` / pi 异常 / ``SessionBusyError`` 都是 ``RuntimeError`` 的子类，
    但彼此不继承，所以先后顺序只影响「先问谁」，不影响结论）。
    """
    if isinstance(exc, AgentError):
        # 不用 ``str(exc)``：抛错点可能把上游原文塞进构造参数（见 stream.py 历史），
        # 一旦进 message 就顺 SSE 外泄。类级 default_message 是策划过的中文文案。
        return exc.code, exc.scope, exc.detail(), exc.default_message

    if isinstance(exc, BackendError):
        code, scope = _BACKEND_KIND_CODES.get(exc.kind, (AgentError.code, AgentError.scope))
        detail: dict[str, Any] = {"reason": REASON_UPSTREAM, "retryable": exc.retryable}
        # 后端边界可附带结构化上下文（如 ``undelivered_queued``：本轮失败时已排队但未
        # 送达的插话/追问条数，N-R6-03）。字符串仍过 ``_clip``（脱敏 + 截断）。
        for key, value in getattr(exc, "detail", {}).items():
            detail.setdefault(key, _clip(value) if isinstance(value, str) else value)
        retry_after = _retry_after_seconds(exc.message)
        if retry_after is not None:
            detail["retry_after_seconds"] = retry_after
        return code, scope, detail, default_message_for(code)

    # 同会话上一轮仍在跑（断线后转后台续跑期间用户又发了一句）：``SessionBusyError``
    # 只是 ``RuntimeError``，不接这一支就会落到最后的 unknown 兜底，用户看到的是一句
    # 假故障。放在 pi 的延迟导入**之前**：这条路径完全不碰 pi 包（``live_sessions`` 只
    # 依赖 httpx），已知答案就不该为它把子进程依赖拉起来。
    from .services.live_sessions import SessionBusyError

    if isinstance(exc, SessionBusyError):
        # 不含 ``retry_after_seconds``：抛错点不知道那一轮还剩多久（见
        # ``ERROR_DETAIL_KEYS`` 里该 code 的登记理由），编个秒数只会让前端做出
        # 一个到点仍然失败的重试按钮。
        detail = {"reason": TurnStillRunningError.code}
        return (
            TurnStillRunningError.code,
            TurnStillRunningError.scope,
            detail,
            TurnStillRunningError.default_message,
        )

    # pi 的两个专用异常排在他的父类前面（``PiNotAvailableError`` 是 ``PiError``
    # 的子类，顺序反了会被父类分支吞掉，用户看到的是「运行失败」而不是「不可用」）。
    # 延迟导入：``errors`` 会被 API 层与测试直接 import，而 pi 包会连带拉起
    # 子进程相关依赖（``pool`` / ``shared_mcp``）。这里只在真的要翻译时才用。
    from .pi.pool import PoolQueueTimeoutError
    from .pi.rpc_client import PiError, PiNotAvailableError

    if isinstance(exc, PiNotAvailableError):
        # 文案逐字保留：「pi 运行时不可用」是律师与运维都已经认得的说法
        # （集成测试也断言这一句），换措辞要同时改三处，收益不如稳定。
        detail = {"reason": REASON_PI_UNAVAILABLE}
        message = "pi 运行时不可用，请联系管理员（详见服务端日志）"
        return BackendUnavailableError.code, BackendUnavailableError.scope, detail, message

    if isinstance(exc, PoolQueueTimeoutError):
        detail = {"reason": REASON_POOL_QUEUE_TIMEOUT, "limit": "agent_pool"}
        return QuotaExceededError.code, QuotaExceededError.scope, detail, "当前使用人数较多，请稍后重试"

    if isinstance(exc, PiError):
        text = str(exc)
        error_type: type[AgentError] = AgentError
        for pattern, candidate in _PI_MESSAGE_RULES:
            if pattern.search(text):
                error_type = candidate
                break
        # 分类结论代替原文；原文只进 logger（调用点已有 logger.exception）
        detail = {"reason": error_type.code}
        retry_after = _retry_after_seconds(text)
        if retry_after is not None:
            detail["retry_after_seconds"] = retry_after
        # 除限流/鉴权/上下文/超时以外，仍是 pi 的通用失败文案（与引入 code 前一致）。
        message = "pi 运行失败，请稍后重试（详见服务端日志）"
        if error_type is RateLimitedError:
            message = error_type.default_message
        return error_type.code, error_type.scope, detail, message

    if isinstance(exc, LookupError):
        # ``get_backend`` 对未知 kind 抛 LookupError（见 ``multi.py`` 的失败矩阵：
        # 不在这里把整轮拒掉，只让那一栏报「这个后端不认识」）。
        detail = {"reason": REASON_UNKNOWN_BACKEND}
        return (
            CapabilityUnsupportedError.code,
            CapabilityUnsupportedError.scope,
            detail,
            CapabilityUnsupportedError.default_message,
        )

    return (
        AgentError.code,
        AgentError.scope,
        {"reason": REASON_UNCLASSIFIED, "exc_type": type(exc).__name__},
        (AgentError.default_message),
    )


def project_message(
    text: str,
    *,
    agent: str = "",
    run_id: str = "",
    message: str | None = None,
    fallback_message: str | None = None,
) -> dict[str, Any]:
    """上游**只给了一句话**时的投影（pi 的 ``error`` 事件 / dsh 的 ``turn/end`` 失败）。

    这两条路径以前各自手写 ``{"type": "error", "message": <上游原文>}``：
    律师看到的是一句英文或一整个堆栈片段，前端拿不到 ``code`` 只能归到「未知
    错误」；而同一个 429 在别的路径上明明是 ``rate_limited``（可以「等 60 秒」）。
    **同一件事在不同入口给出不同结论**，这是最伤信任的一类不一致。

    分类复用 :data:`_PI_MESSAGE_RULES`（429 / 401 / context / timeout）——它们
    本来就是「从一句话里认出错误类型」的规则，与具体后端无关。

    Args:
        text: 上游原文（会进 ``detail["reason"]``，经脱敏 + 截断）。
        agent: 产出这帧的后端 kind；空串不写该键（同 :func:`project`）。
        run_id: 本轮寻址键；空串不写。
        message: 覆盖文案（调用方知道比默认更准确的说法时用）。
        fallback_message: 上游原文**不是给人看的**（纯英文/堆栈）时用它的替代
            文案；不传则用 code 的默认中文文案。

    Returns:
        可直接 ``yield`` 的 dict，字段与 ``sse_types.ErrorEvent`` 一一对应。
    """
    raw = _clip(text or "")
    error_type: type[AgentError] = AgentError
    for pattern, candidate in _PI_MESSAGE_RULES:
        if pattern.search(raw):
            error_type = candidate
            break
    # 上游连一句话都没给时也至少留一个可追查的键：空 ``detail`` 会让前端/运维
    # 只看到「未知错误」，而「上游没给任何文本」本身就是一个确定的结论。
    if not raw:
        exc = error_type(exc_type="upstream_error_no_message")
    else:
        detail: dict[str, Any] = {"reason": raw}
        # 429 的「等几秒」就在同一句话里（网关常把 retry-after 拼进消息）：不取出来
        # 的话前端只能干说「限流」，而它能做到的是把倒计时直接摆在按钮上。
        retry_after = _retry_after_seconds(raw)
        if retry_after is not None:
            detail["retry_after_seconds"] = retry_after
        exc = error_type(**detail)
    # 含中文的上游句子原样保留：它已经是写给用户的中文提示，换成兜底文案等于
    # 把唯一的具体信息（哪个超时、哪个会话）也一起换掉。
    shown = message or (raw if raw and _CJK_RE.search(raw) else fallback_message)
    return project(exc, agent=agent, run_id=run_id, message=shown)


def frame_for(
    error_type: type[AgentError],
    *,
    message: str | None = None,
    detail: dict[str, Any] | None = None,
    agent: str = "",
    run_id: str = "",
) -> dict[str, Any]:
    """按错误**类型**直接产出一帧 ``error`` 事件（**不**构造异常对象）。

    为什么需要它与 :func:`project` 并存：``project(exc)`` 必须传一个异常实例，而
    CodeQL 的 ``py/stack-trace-exposure`` 把「异常对象 → 响应体」判成堆栈泄露
    （error 级；本仓库在 ``chat_api`` 的 send_message / regenerate 两条路径上各被拦
    一次）。这里的 code / scope / 兜底文案全部取自**类级常量**，既不构造异常，也不
    碰 traceback，帧形状与 :func:`project` 完全一致（前端不用改）。

    抛错点自己 ``raise`` 的那种路径仍然走 :func:`project`——那里真的需要异常上下文。
    """
    frame: dict[str, Any] = {
        "type": "error",
        "message": message or error_type.default_message,
        "code": error_type.code,
        "scope": error_type.scope,
        "detail": {
            key: _clip(value) if isinstance(value, str) else value
            for key, value in (detail or {}).items()
            if value not in (None, "")
        },
    }
    if agent:
        frame["agent"] = agent
    if run_id:
        frame["run_id"] = run_id
    return frame


def project(
    exc: BaseException,
    *,
    agent: str = "",
    run_id: str = "",
    message: str | None = None,
) -> dict[str, Any]:
    """异常 → 一帧 ``error`` 事件（**唯一**投影点）。

    Args:
        exc: 任意异常（``AgentError`` / ``BackendError`` / pi 异常 / 其它）。
        agent: 产出这帧的后端 kind。空串时不写该键——多答路径的
            ``_tag`` 会按栏补，写个空串反而会让它 ``setdefault`` 失效。
        run_id: 本轮寻址键；同上，空串不写。
        message: 覆盖文案（**只**在调用方知道比默认更准确的说法时用）。

    Returns:
        可直接 ``yield`` 的 dict；字段与 ``sse_types.ErrorEvent`` 一一对应。
    """
    code, scope, detail, text = _classify(exc)
    frame: dict[str, Any] = {
        "type": "error",
        "message": message or text,
        "code": code,
        "scope": scope,
        "detail": detail,
    }
    if agent:
        frame["agent"] = agent
    if run_id:
        frame["run_id"] = run_id
    return frame


__all__ = [
    "ERROR_CODES",
    "ERROR_DETAIL_KEYS",
    "ERROR_TYPES",
    "frame_for",
    "AgentError",
    "AuthFailedError",
    "BackendUnavailableError",
    "CapabilityUnsupportedError",
    "ContextOverflowError",
    "DuplicateMessageError",
    "QuotaExceededError",
    "RateLimitedError",
    "SessionNotFoundError",
    "ToolArgumentsError",
    "TooManyAgentsError",
    "TurnStillRunningError",
    "UpstreamTimeoutError",
    "default_message_for",
    "project",
    "project_message",
]
