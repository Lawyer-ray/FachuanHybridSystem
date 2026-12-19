"""``LLMProvider`` 解析结果的短 TTL 缓存（openai-agents / dsh 共用）。

## 为什么需要它

两个后端每轮都要把 ``LLMProvider`` 映射成「base_url + key + 模型」。这一步是
**同步 ORM 查询**，只能经 ``sync_to_async`` 丢到线程里跑：实测占掉一轮首字延迟
里约 1.3s（网关解析本身不慢，慢在「切线程 + 建连接 + 遍历 provider + 解密
``api_keys``」这一条固定开销上）。

## 红线一：用户在 Admin 里换模型 / 换 key 必须立刻生效

用户明确要求「可以换模型」。所以：

- TTL 短（默认 30s，上限 60s 见 :data:`MAX_TTL_SECONDS`）；
- ``LLMProvider`` 的 ``post_save`` / ``post_delete`` 信号直接清空缓存
  （见 ``apps/core/models/llm_provider.py`` 的信号注册）——Admin 保存那一刻
  起所有进程的下一轮就用新配置，不用等 TTL。

两条都做而不是只做一条：信号只管得到**本进程**（多 worker 部署时其他 worker
的缓存只能靠 TTL 自然过期），TTL 则保证最坏情况下 30s 内全网一致。

## 红线二：key 轮转不能被缓存固化

``_next_key`` 是一条有状态的轮转序列（``itertools.count``），缓存如果连
「选中的那一把 key」一起存，就等于把轮转冻结：所有会话永远压在同一把 key 上，
并发一高就限流。所以本模块只缓存 :class:`GatewaySettings`——**provider 的静态
配置**（base_url / 全部 key / 模型清单 / 思考开关），``_next_key`` 仍然每轮现调。

## 缓存键里必须有 model_hint

``_load(model_hint)`` 会优先挑「白名单里含该模型」的 provider，
不同 model_hint 可能解析到**不同平台**（不同 base_url、不同 key）。键里不写
model_hint 就会把 A 平台的 key 发给 B 平台的地址。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError

from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger(__name__)

#: 缓存默认存活时间（秒）。取值理由见模块 docstring：既要挡住「每轮一次同步
#: ORM」的固定开销，又要在多 worker 部署（信号覆盖不到其他进程）时把
#: 「Admin 改了但这一轮还用旧配置」的窗口压到人感知不到的量级。
DEFAULT_TTL_SECONDS = 30.0

#: TTL 硬上限。配置错误（比如有人写 3600）时按上限截断——超过一分钟的窗口已经
#: 会让「Admin 里换模型」看起来没生效，而用户对这件事的容忍度是「刷新一下就该好」。
MAX_TTL_SECONDS = 60.0
TTL_ENV = "FACHUAN_GATEWAY_CACHE_TTL"

#: 缓存里最多留多少个键。键 = ``(model_hint,)``，实际只有几个（每个模型一个），
#: 上限只是防御「model 名被用户随意输入」造成无界增长。
_MAX_ENTRIES = 64


@dataclass(frozen=True)
class GatewaySettings:
    """一个 ``LLMProvider`` 的静态配置快照（不含任何轮转/选中状态）。

    ``api_keys`` 是**明文 key 列表**，所以 :meth:`__repr__` 被覆写成只打条数：
    dataclass 的默认 repr 会把全部字段展开，而「顺手 log 一个 dataclass」是完全
    常见的写法。
    """

    #: 平台名：跨进程 Key 健康记账的一维键（``key_health`` 用它拼缓存键）。
    #: 也可以在审计/日志里回答「这一轮用的是哪个平台」。
    name: str = ""
    base_url: str = ""
    #: 每 Key 并发上限（Admin 配置值，未按进程数折算）。持有租约的路径用它判饱和。
    concurrency_per_key: int = 0
    api_keys: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    default_model: str = ""
    fallback_models: tuple[str, ...] = ()
    enable_thinking: bool = False

    def __repr__(self) -> str:
        # 覆盖默认 repr：默认实现会把 api_keys 明文打出来，而一个 dataclass
        # 很可能被顺手 log 出去（``logger.debug("%s", settings)``）。
        return (
            f"GatewaySettings(base_url={self.base_url!r}, api_keys=<{len(self.api_keys)} keys>, "
            f"models={list(self.models)!r}, default_model={self.default_model!r}, "
            f"enable_thinking={self.enable_thinking!r})"
        )


@dataclass(frozen=True)
class GatewayTarget:
    """本轮真正要用的 ``(base_url, api_key, model)`` 三元组。

    ## 为什么要有这个类型（而不是各后端自己拼元组）

    「从 ``LLMProvider`` 解出这一轮打哪里、用哪把 key、用哪个模型」是**四个后端
    共用的一件事**，而它的三条细节各写一份必然分叉：

    1. 模型分辨率（``model_hint`` → ``default_model`` → 白名单第一个）；
    2. key 轮转口径（``RunContext.api_key`` 有值就**不得**再轮转）；
    3. 「缺 base_url / key / 模型」三件事都算不可用（返回 ``None`` 而不是编一个）。

    历史上这段判定在 ``openai_agents_backend`` 与 ``dsh_config`` 里各有一份，
    接第三个后端时只能靠「照抄上一份」——这里的类型是把它们收敛成唯一权威。
    """

    base_url: str
    #: 本轮该用的 key（**明文**，不得进日志；需要标识时用
    #: ``key_scheduler.fingerprint``）。
    api_key: str
    model: str
    #: 是否经由中央 Key Broker 代理（True 时 ``api_key`` 为 Broker 令牌，后端不得把上游明文 Key 混入同 Broker 的降级链）。
    via_broker: bool = False

    def __repr__(self) -> str:
        # 与 GatewaySettings 同口径：dataclass 很可能被顺手 log 出去，key 不能跟着走。
        return (
            f"GatewayTarget(base_url={self.base_url!r}, api_key=<redacted>, "
            f"model={self.model!r}, via_broker={self.via_broker!r})"
        )


@dataclass(frozen=True)
class _Entry:
    settings: GatewaySettings | None
    expires_at: float
    #: 写入时的跨进程配置代次：Admin 保存会 bump 它，其它 worker/MCP 进程据此立刻重载，
    #: 不必等 TTL（原来 MCP 与服务路径要等 300 秒，症状是「聊天好了、检索还用旧 Key」）。
    generation: int = 0


def resolve_gateway_target(
    settings: GatewaySettings | None, model_hint: str | None, *, api_key: str | None = None
) -> GatewayTarget | None:
    """把网关快照解成本轮目标；不可用时返回 ``None``（调用方报 ``UNAVAILABLE``）。

    纯函数、不读库，所以可以在事件循环里直接调用（快照由
    :func:`get_gateway_settings` 在线程里查好）。

    **key 轮转在此现算**：缓存只存 provider 的静态配置（全部 key 的列表），不存
    「这一轮选中哪把」——否则轮转序列会被冻结在缓存有效期内（见模块 docstring
    红线二）。

    **``api_key`` 非空时直接用它、不再轮转**：编排层按轮次给每一栏分配了互不
    相同的 key（``key_scheduler``），这里再轮转等于把分配结果覆盖掉——两栏撞回
    同一把 key 时不报错，只表现为「某一栏卡 60 秒」（网关 429 +
    ``retry-after: 60``）。见 ``base.py`` 的 ``RunContext.api_key``。

    **模型分辨率**：``model_hint``（用户本轮显式选的）→ ``default_model`` →
    白名单第一个。**绝不写死模型名**——写死等于让 Admin 里「换模型」在后端静默
    失效。显式指定但不在白名单里照用：白名单表达「有哪些可选」，不是硬闸门
    （与 ``dsh_config.build_config`` 同口径，否则同一个模型 pi 能用、这栏不能用）。
    """
    if settings is None:
        return None
    if not settings.base_url:
        return None
    from apps.core.llm.provider_endpoint import KEYLESS_API_KEY, is_local_or_private_url

    keyless = not settings.api_keys and is_local_or_private_url(settings.base_url)
    if not settings.api_keys and not keyless:
        return None
    model = (model_hint or "").strip() or settings.default_model or (settings.models[0] if settings.models else "")
    if not model:
        return None
    from apps.core.llm.broker import broker_token
    from apps.core.llm.broker_health import effective_broker_url

    # 中央 Key Broker 模式：外部后端统一经 Broker 走 Redis 原子租约，不持有上游明文 Key。
    # 判定走 ``effective_broker_url()``（带进程级探活熔断）而不是裸 ``broker_url()``：
    # Broker 挂了这里返回空串，函数落到下面「没配 Broker」那条直连 + Key 轮转的路径。
    if central_broker := effective_broker_url():
        return GatewayTarget(
            base_url=central_broker,
            api_key=broker_token() or "broker-local",
            model=model,
            via_broker=True,
        )
    if (api_key or "").strip():
        chosen = (api_key or "").strip()
    elif keyless:
        # 本机/内网免鉴权平台：各子进程配置要求 apiKey 非空，给占位符；
        # 真正发请求的代码（loopback 代理 / SDK 客户端）识别占位符后省略认证头。
        chosen = KEYLESS_API_KEY
    else:
        # 延迟 import：pi.model_config 会连带拉起 pi 的 rpc / 池依赖，而本模块
        # 在 AppConfig 阶段就可能被 import（同 ``_load`` 的处理）。
        from ..pi.model_config import _next_key

        chosen = _next_key(list(settings.api_keys), provider=getattr(settings, "name", ""))
    return GatewayTarget(base_url=settings.base_url, api_key=chosen, model=model)


def model_supports_thinking(model: str, provider: Any | None = None) -> bool:
    """该模型是否属于「可开关思考模式」的推理模型。

    ``provider`` 给得出时直接问它（``LLMProvider.supports_thinking``，同步上下文
    里已是实列）；走缓存路径拿不到实列时用 :mod:`apps.core.llm.gateway_profile`
    的同一份特征表——两处各写一套会让同一个模型在「传了 provider」与「走缓存」
    两条路径上判出不同结果，表现是同一平台的思考开关时灵时不灵。

    ⚠️ **不能反向 import ``apps.core.models.llm_provider``**：Agent 层依赖 Model
    层是层次倒挂，且特征表一旦分叉就会重现「kimi-k2 在一个入口思考、另一个入口
    不思考」的分叉。
    """
    method = getattr(provider, "supports_thinking", None) if provider is not None else None
    if callable(method):
        return bool(method(model))

    # 延迟 import：``apps.core.llm`` 是重包，而本模块在 AppConfig 阶段就可能被 import
    # （同 ``_load`` 的处理）。
    from apps.core.llm import gateway_profile

    return gateway_profile.model_supports_thinking(model)


_lock = threading.Lock()
_cache: dict[str, _Entry] = {}
#: 全局代数。每次 :func:`invalidate_gateway_cache` 加一：信号触发时我们无法
#: 逐个进程清缓存（多 worker），而本进程内清了就够——代数只用于测试断言
#: 「信号真的清了」，不参与命中判定。
_generation = 0


def ttl_seconds() -> float:
    """当前生效的 TTL（秒）。环境变量解析失败时回落到默认值并 warning。"""
    raw = os.environ.get(TTL_ENV, "").strip()
    if not raw:
        return DEFAULT_TTL_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning("网关缓存 TTL 配置无法解析（%s=%r），使用默认 %ss", TTL_ENV, raw, DEFAULT_TTL_SECONDS)
        return DEFAULT_TTL_SECONDS
    if value <= 0:
        # 0 / 负数 = 关掉缓存：每次现查，行为与优化前完全一致（便于排障与回滚）。
        return 0.0
    return min(value, MAX_TTL_SECONDS)


def _cache_key(model_hint: str | None) -> str:
    """缓存键：只含 model_hint（**区分大小写原样保留**）。

    为什么不把「当前启用的 provider 列表」也算进键里：那要把 provider 查一遍
    才能算键，等于取消缓存的意义。信号失效 + 短 TTL 覆盖「provider 列表变了」
    这类变更。
    """
    return (model_hint or "").strip()


def settings_from_provider(provider: Any) -> GatewaySettings:
    """把 ``LLMProvider``（或同形状的桩）取成 :class:`GatewaySettings`。

    ``_provider_keys_and_models`` / ``_provider_models`` 复用 pi 的实现：``api_keys``
    的 ``key|model1,model2`` 格式、``extra_models`` 的混写分隔符各写一份必然分叉
    （见 ``openai_agents_backend.resolve_gateway`` 的注释）。
    """
    from apps.core.llm.gateway_profile import fallback_chain

    from ..pi.model_config import _provider_keys_and_models, _provider_models

    keys, _scopes = _provider_keys_and_models(provider)
    default_model = str(getattr(provider, "default_model", "") or "").strip()
    raw_fallback = str(getattr(provider, "fallback_models", "") or "").strip()
    fallbacks = (
        tuple(m for m in fallback_chain(default_model, raw_fallback) if m != default_model) if raw_fallback else ()
    )
    return GatewaySettings(
        name=str(getattr(provider, "name", "") or "").strip(),
        concurrency_per_key=int(getattr(provider, "concurrency_per_key", 0) or 0),
        base_url=str(getattr(provider, "base_url", "") or "").strip(),
        api_keys=tuple(keys),
        models=tuple(_provider_models(provider)),
        default_model=default_model,
        fallback_models=fallbacks,
        enable_thinking=bool(getattr(provider, "enable_thinking", False)),
    )


def _load(model_hint: str | None) -> GatewaySettings | None:
    """真正读库的那一步（同步 ORM；调用方负责 ``sync_to_async``）。

    不调用 ``pi.model_config._load_provider``：那一层把查询异常吞成 warning 并返回
    ``None``，与「没有可用 provider」不可区分，一次 DB 抖动就会被写成 TTL 负缓存
    （审计 B023-319）。这里让读库异常上抛，由 :func:`get_gateway_settings` 决定不写缓存。
    """
    from apps.core.models.llm_provider import LLMProvider

    from ..pi.model_config import _provider_models

    hint = model_hint or ""
    providers = list(LLMProvider.objects.filter(enabled=True).order_by("priority", "name"))
    for provider in providers:
        models = _provider_models(provider)
        if not hint or hint in models or not models:
            return settings_from_provider(provider)
    if not providers:
        return None
    return settings_from_provider(providers[0])


def get_gateway_settings(model_hint: str | None) -> GatewaySettings | None:
    """取该 model_hint 的网关配置（**同步**，命中缓存时不动数据库）。

    调用方必须用 ``sync_to_async(..., thread_sensitive=True)`` 包一层：本函数
    未命中时会读同步 ORM，直接在事件循环里调用会抛 ``SynchronousOnlyOperation``。

    未命中且确实没有可用 provider 时**缓存 ``None`` 一小段时间是刻意的**：这种情况
    通常是管理员还没配好，期间每轮都去查库只会把首字延迟继续拖长，而真正配好后
    ``post_save`` 信号会立刻清掉这条负缓存。**读库失败不写缓存**（与
    ``llm_provider_service`` 的 P1-7 同口径）：否则一次 DB 抖动会把该 model_hint
    判死整个 TTL。

    返回的对象是**不可变快照**，调用方可以放心在多个协程间共享；``api_key``
    的轮转由调用方用 ``_next_key(settings.api_keys)`` 每轮现算。
    """
    ttl = ttl_seconds()
    if ttl <= 0:
        try:
            return _load(model_hint)
        except (DatabaseError, ImproperlyConfigured, RuntimeError, ImportError):
            logger.warning("查询 LLMProvider 失败，本轮网关不可用", exc_info=True)
            return None

    key = _cache_key(model_hint)
    now = time.monotonic()
    generation = _config_generation()
    with _lock:
        entry = _cache.get(key)
    if entry is not None and entry.expires_at > now and entry.generation == generation:
        return entry.settings

    try:
        settings = _load(model_hint)
    except (DatabaseError, ImproperlyConfigured, RuntimeError, ImportError):
        logger.warning("查询 LLMProvider 失败，本轮网关不可用且不写缓存", exc_info=True)
        return None
    with _lock:
        if len(_cache) >= _MAX_ENTRIES and key not in _cache:
            _cache.clear()
        _cache[key] = _Entry(settings=settings, expires_at=time.monotonic() + ttl, generation=generation)
    return settings


def _config_generation() -> int:
    try:
        from apps.core.llm.key_health import config_generation

        return config_generation()
    except CACHE_ERRORS:  # pragma: no cover - 缓存/Django 不可用时只靠 TTL
        return 0


def invalidate_gateway_cache(**_kwargs: object) -> None:
    """清空缓存（``LLMProvider`` 保存/删除时由信号调用；测试收尾也用它）。

    ``**_kwargs`` 不是摆设：本函数被直接 ``connect`` 到 ``post_save`` /
    ``post_delete``，Django 调用 receiver 时**总是**带 ``sender=`` 以及
    ``instance=`` / ``created=`` 等关键字参数。签名里不收就会在第一次保存
    ``LLMProvider`` 时抛 ``ValueError: Signal receivers must accept keyword
    arguments``——而那个异常发生在 Admin 保存路径上，表现为「点保存报错」，
    与缓存毫无字面关联，排查方向会被带偏（实测踩过：整个 agent 测试套件
    在 django.setup() 阶段就崩了）。
    """
    global _generation
    with _lock:
        _cache.clear()
    # 同时递增跨进程代次：其它 worker / 共享 MCP 进程的缓存据此立刻失效
    try:
        from apps.core.llm.key_health import bump_config_generation

        bump_config_generation()
    except CACHE_ERRORS:  # pragma: no cover - 缓存不可用时只清本进程
        logger.debug("递增配置代次失败，仅本进程缓存生效", exc_info=True)
        _generation += 1


def cache_generation() -> int:
    """当前失效代数（每次 :func:`invalidate_gateway_cache` 加一）。"""
    return _generation


def cached_entry_count() -> int:
    """当前缓存条目数（诊断与测试用）。"""
    with _lock:
        return len(_cache)


async def load_api_keys(model_hint: str | None) -> tuple[str, ...]:
    """本轮可用的网关 key 池（``LLMProvider.api_keys``）；拿不到时返回空元组。

    ## 为什么放在这里（而不是各调用方自己查库）

    「哪些 key 可用于本轮」与「网关怎么配」是同一件事，而网关配置的唯一来源
    就是本模块的缓存。两处各写一遍 ``sync_to_async(_load_provider)`` 迟早会漂移
    （一处带了 ``model_hint``、另一处没带 → 解析到不同平台 → 拿错 key 池发到
    另一个 base_url，且不报错）。

    ## 绝不抛异常

    key 分配是「别撞上网关每 key 并发上限」的**优化**，不是鉴权。读配置失败时
    返回空元组，调用方于是退回后端自己的 ``_next_key`` 轮转——那正是引入轮次级
    分配之前的行为。律师不该因为运维把 provider 配坏而**提问失败**。

    Args:
        model_hint: 本轮的模型名。不同 hint 可能解析到**不同 provider**（不同的
            base_url / key 池），所以它是缓存键的一部分，不能省。

    Returns:
        key 元组；无可用 provider / 读失败时为空元组。
    """
    from asgiref.sync import sync_to_async

    try:
        settings = await sync_to_async(get_gateway_settings, thread_sensitive=True)(model_hint)
    except (DatabaseError, ImproperlyConfigured, RuntimeError):
        logger.warning("读取网关配置失败，本轮沿用后端自己的 key 轮转", exc_info=True)
        return ()
    if settings is None:
        return ()
    # 读侧过滤别的进程判定冷却中的 Key（审计 S4）：多答/压缩两条路径拿到的
    # key 池里不该包含刚被 401/429 判死的那些。读不到健康状态时不过滤（fail-open）。
    try:
        from apps.core.llm.key_health import cooling_map

        cooling = cooling_map(settings.name, list(settings.api_keys)) if settings.name else {}
    except CACHE_ERRORS:  # pragma: no cover
        cooling = {}
    if cooling:
        survivors = tuple(key for key in settings.api_keys if key not in cooling)
        if survivors:
            logger.info(
                "本轮 key 池跳过 %d 把冷却中的 Key（平台 %s）", len(settings.api_keys) - len(survivors), settings.name
            )
            return survivors
    return tuple(settings.api_keys)
