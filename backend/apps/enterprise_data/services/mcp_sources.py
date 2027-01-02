"""外部 MCP 数据源注册表的**唯一**读取口径。

## 为什么单拎一层出来

注册表是一张 Django 表，但读者不止 Django：共享 MCP 进程（``backend/mcp_server``）、
admin 调试工作台、转发链路都要同一份「有哪些源、前缀怎么拼、要不要 key」。各读一处
迟早读出四种理解，所以这里只交 :class:`McpSourceSpec` 这个不可变快照，谁也不许再碰 ORM。

## 读库失败一律降级成「没有数据源」

MCP 进程起不来 = 全所 AI 停摆；而少几个外部数据源只是能力缩水。所以
:func:`list_sources` / :func:`get_source` 读库失败返回空、只 warning，**不抛**。
可捕获的失败族与 ``apps/core/services/yuandian_settings.py`` 同口径：

- ``CACHE_ERRORS``：缓存层已知失败（含 ``RuntimeError``——pytest-django 拦截未授权的
  数据库访问也是这个类型）；
- ``DatabaseError``：库未迁移、连接不通；
- ``ProgrammingError``：**表不存在**（新库里 0002 没跑）时的具体形态。它是
  ``DatabaseError`` 的子类，这里单列是为了让「迁移没跑」这个失败可读。

## key 从不经过本模块的日志

``McpSourceSpec`` 只带 ``SystemConfig`` 的**键名**，key 本体由 :func:`source_api_key`
现取现用、不落日志、不进 repr。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass

from django.db import DatabaseError, ProgrammingError

from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.security.secret_codec import SecretCodec
from apps.core.services.system_config_service import SystemConfigService
from apps.enterprise_data.models import McpSource

logger = logging.getLogger(__name__)

#: 视为「读不到」的失败族。不用宽口径捕获（宽异常捕获棘轮只减不增）。
_READ_ERRORS: tuple[type[BaseException], ...] = (DatabaseError, ProgrammingError, *CACHE_ERRORS)


@dataclass(frozen=True)
class McpSourceSpec:
    """一条外部 MCP 数据源的只读快照（服务层向外只交这个，不交 Django 行对象）。"""

    name: str
    display_name: str
    family: str
    endpoint_url: str
    transport: str
    #: ``SystemConfig`` 里的键名；空串表示该源不需要 key。
    api_key_config_key: str
    #: 空串表示工具名与远端一致；非空则注册为 ``<前缀>__<远端工具名>``。
    tool_prefix: str
    enabled: bool
    risk_level: str
    timeout_seconds: int
    page_size_cap: int
    tool_allowlist: tuple[str, ...] = ()
    description: str = ""


#: 进程内缓存时长。MCP 每条工具调用都要问一次注册表，读库一次扛 30 秒足够；
#: 再长会让「admin 里刚打开开关」看起来不像生效了，再短就是每条调用一次 DB 往返。
_CACHE_TTL_SECONDS = 30.0

_cache_lock = threading.Lock()
_cached_specs: list[McpSourceSpec] | None = None
_cached_at = 0.0


def _in_pytest() -> bool:
    """pytest 运行中绕过进程内缓存：用例用 ORM 直灌数据且不走任何失效路径，
    缓存会把上一个用例（事务已回滚）的行串给下一个，制造顺序依赖的假绿/假红。
    与 ``apps/finance/services/lpr/rate_service.py`` 的 ``_in_pytest`` 同口径。
    """
    return bool(os.environ.get("PYTEST_CURRENT_TEST"))


def list_sources(*, only_enabled: bool = True, refresh: bool = False) -> list[McpSourceSpec]:
    """列出注册表里的数据源（默认只要 ``enabled`` 的）。

    ``refresh=True`` 跳过进程内缓存（admin 里改完开关想立刻验证时用）。

    读库失败一律返回 ``[]``，只 warning 不抛——理由见模块 docstring。
    """
    specs = _load_specs(refresh=refresh)
    if not only_enabled:
        return list(specs)
    return [spec for spec in specs if spec.enabled]


def get_source(name: str, *, refresh: bool = False) -> McpSourceSpec | None:
    """按 ``name`` 取一个数据源，不存在返回 ``None``。

    **不看 ``enabled``**：调用方常要先知道「有这个源但没开」。能不能用由
    :func:`source_ready` 判定。
    """
    target = (name or "").strip()
    if not target:
        return None
    for spec in _load_specs(refresh=refresh):
        if spec.name == target:
            return spec
    return None


def _split_api_keys(raw_value: str) -> tuple[str, ...]:
    """多行 key 文本 → 去空行、去重保序的元组（兼容单行 key 与 YUANDIAN_API_KEYS 多行池）。"""
    if not raw_value:
        return ()
    values: list[str] = []
    seen: set[str] = set()
    for line in raw_value.splitlines():
        normalized = line.strip()
        if not normalized or normalized in seen:
            continue
        values.append(normalized)
        seen.add(normalized)
    return tuple(values)


def source_api_keys(spec: McpSourceSpec) -> tuple[str, ...]:
    """取该源的 key 池（支持多行配置，先读 SystemConfig 再回落同名环境变量）。

    读系统配置失败或密文解密失败一律按「没有 key」处理，绝不把密文当明文 key 发往远端。
    日志只记源名与异常类型——配置键名本身不打日志（CodeQL 零阈值约束）。
    """
    config_key = (spec.api_key_config_key or "").strip()
    if not config_key:
        return ()
    raw_value = ""
    try:
        raw_value = str(SystemConfigService().get_value(config_key) or "").strip()
    except _READ_ERRORS as exc:
        logger.warning(
            "读取外部 MCP 数据源的 key 失败，按没有 key 处理",
            extra={"source": spec.name, "error_type": type(exc).__name__},
        )
        raw_value = ""
    if raw_value and SecretCodec().is_encrypted(raw_value):
        logger.warning(
            "外部 MCP 数据源的 key 解密失败（加密密钥可能已轮换），按没有 key 处理",
            extra={"source": spec.name, "error_type": "DecryptFailed"},
        )
        raw_value = ""
    keys = _split_api_keys(raw_value)
    if keys:
        return keys
    return _split_api_keys(os.environ.get(config_key, "") or "")


def source_api_key(spec: McpSourceSpec) -> str:
    """取该源的首把可用 key；不需要 key 或缺 key 时返回空串。"""
    keys = source_api_keys(spec)
    return keys[0] if keys else ""


def source_ready(spec: McpSourceSpec) -> bool:
    """这个源现在能不能用：已启用，且（若它需要 key）key 非空。"""
    if not spec.enabled:
        return False
    if not (spec.api_key_config_key or "").strip():
        return True
    return bool(source_api_keys(spec))


def resolve_tool_name(spec: McpSourceSpec, remote_tool_name: str) -> str:
    """远端工具名 → 注册进 MCP 的工具名。

    带前缀是为了让「jufa案例检索」和别的源里同名工具（``search`` 之类）在模型眼里
    是两个不同的工具——MCP 的工具名是平铺的，不加前缀就会互相覆盖。
    """
    prefix = (spec.tool_prefix or "").strip()
    if not prefix:
        return remote_tool_name
    return f"{prefix}__{remote_tool_name}"


def _load_specs(*, refresh: bool = False) -> list[McpSourceSpec]:
    """取全量 spec（含未启用的），命中缓存就直接给（pytest 中不走缓存，见 :func:`_in_pytest`）。

    读库失败返回 ``[]`` 且**不写缓存**：库一恢复，下一次调用立刻拿到真数据，
    而不是再白等一个 TTL。
    """
    global _cached_specs, _cached_at
    if _in_pytest():
        specs = _read_specs()
        return [] if specs is None else specs
    now = time.monotonic()
    with _cache_lock:
        if not refresh and _cached_specs is not None and now - _cached_at < _CACHE_TTL_SECONDS:
            return _cached_specs
        specs = _read_specs()
        if specs is None:
            return []
        _cached_specs = specs
        _cached_at = now
        return specs


def _read_specs() -> list[McpSourceSpec] | None:
    """读全表；失败返回 ``None``（区别于「库里确实一行都没有」的空列表）。"""
    try:
        rows = list(McpSource.objects.all())
    except _READ_ERRORS as exc:
        logger.warning(
            "读取外部 MCP 数据源注册表失败，按没有数据源处理；请确认迁移已应用、数据库可连",
            extra={"error_type": type(exc).__name__},
        )
        return None
    return [_to_spec(row) for row in rows]


def _to_spec(row: McpSource) -> McpSourceSpec:
    """行 → 快照。``tool_allowlist`` 是 JSONField，内容可以是任何形状，逐项挑出字符串。"""
    raw_allowlist = row.tool_allowlist
    allowlist = raw_allowlist if isinstance(raw_allowlist, list) else []
    return McpSourceSpec(
        name=row.name,
        display_name=row.display_name,
        family=row.family,
        endpoint_url=row.endpoint_url,
        transport=row.transport,
        api_key_config_key=(row.api_key_config_key or "").strip(),
        tool_prefix=(row.tool_prefix or "").strip(),
        enabled=bool(row.enabled),
        risk_level=row.risk_level,
        timeout_seconds=int(row.timeout_seconds),
        page_size_cap=int(row.page_size_cap),
        tool_allowlist=tuple(item for item in allowlist if isinstance(item, str) and item.strip()),
        description=row.description or "",
    )
