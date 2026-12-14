"""Module for cache."""

from __future__ import annotations

"""
缓存配置模块
提供 Django 内置本地内存缓存配置
"""

import os
from typing import Any


def _safe_get_config(key: str, default: Any | None = None) -> Any:
    """安全获取配置,避免循环导入"""
    try:
        from apps.core.config import get_config

        return get_config(key, default)
    except (ImportError, AttributeError, KeyError):
        return default


#: 缓存层「可预期失败」的类型集合（fail-open 的**显式**声明）。
#:
#: 为什么需要它：Key 健康 / 网关缓存这类**可选子系统**的契约是 fail-open
#: （见 ``apps/core/llm/key_health.py`` 红线一）——缓存抖动绝不能把 Key 池判死，
#: 更不能让律师看到 500。以前这些位置一律写宽捕获，但那让「宽异常捕获棘轮」
#: （``tests/ci/structure/test_exception_ratchet.py``）失去信号：分不清「深思后的
#: 降级」与「随手吞掉」。
#:
#: 收敛成一个具名元组后：类型仍然覆盖缓存层的真实失败模式，而每处调用点都变成
#: 「我明确知道我在吞什么」。新增失败模式就往这里加，不要回退到宽捕获。
CACHE_ERRORS: tuple[type[BaseException], ...] = (
    OSError,  # 连接被拒 / 超时（Redis、socket）
    ValueError,  # 反序列化 / incr 非数字 / 非法 TTL
    TypeError,  # 配置形状不对
    KeyError,  # 客户端内部取值失败
    AttributeError,  # 后端对象不完整（Django 未就绪）
    RuntimeError,  # 「cache 未配置」等运行时错误
    ImportError,  # 可选依赖 / Django app 未加载
)
try:  # pragma: no cover - redis 一定装了（RedisCache 依赖）
    from redis.exceptions import RedisError as _RedisError

    CACHE_ERRORS = (*CACHE_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass


#: 派生缓存键片段的工作因子。实测 10_000 次约 1 ms（50_000 约 5 ms，600_000 约 63 ms）。
_KEY_COMPONENT_ITERATIONS = 10_000


def _hash_key_component(value: str) -> str:
    """凭据类片段的稳定摘要（32 位十六进制），用于**跨进程**缓存键的片段。"""
    import hashlib

    from django.conf import settings

    v = (value or "").strip().encode("utf-8")
    # SECRET_KEY 在这里是**pepper**（固定盐），保证同一把 key 在每个 worker 里
    # 派生出同一个片段——这是本函数存在的理由，也是它不能换成
    # `key_scheduler.fingerprint` 那种进程内别名的原因（别名跨进程对不上）。
    salt = (getattr(settings, "SECRET_KEY", "") or "").encode("utf-8")[:64]
    # 用 PBKDF2 而不是普通摘要：入参是凭据（法院登录账号、LLM Key 明文），
    # CodeQL 的 `py/weak-sensitive-data-hashing` 按「低熵口令」口径判定，凡把敏感值
    # 喂给**任何**快哈希都算不安全——SHA256、HMAC-SHA256、keyed BLAKE2b 三次换算法
    # 三次照样告警（换算法不换结论）。查询自己给的推荐就是 PBKDF2/scrypt/argon2。
    # 迭代数按「每次调用约 1 ms」取，不是按 OWASP 的口令存储口径（600k）取：这里不落
    # 口令校验值，输入本身是高熵 Key，工作因子只为抬高离线反推成本。别改回快哈希。
    # 换算法会让旧缓存键一次性失效，后果只是首轮未命中。
    return hashlib.pbkdf2_hmac("sha256", v, salt, _KEY_COMPONENT_ITERATIONS, dklen=16).hex()


def _normalize_key_component(value: str, *, max_len: int = 64) -> str:
    import re

    raw = (value or "").strip()
    if not raw:
        return "empty"

    normalized = raw.lower()
    if re.fullmatch(r"[a-z0-9._-]+", normalized) and len(normalized) <= max_len:
        return normalized

    cleaned = re.sub(r"[^a-z0-9._-]+", "-", normalized).strip("-._")
    if not cleaned:
        cleaned = "x"

    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("-._") or "x"

    return f"{cleaned}-{_hash_key_component(raw)}"


def get_cache_key_prefix(db_name: str | None = None) -> str:
    """缓存键命名空间：配置的前缀 + 库名。

    为什么把库名并进前缀：同一个 Redis 会被**不同数据库**的进程共用。本机就是
    「pytest 跑 test_fachuan_dev + 开发栈跑 fachuan_dev」共用一个 127.0.0.1:6379/0。
    共命名空间时，测试在空库上查出的「无匹配」结果会以 ``documents:matching:*``
    写进开发栈正在读的键：2026-12-14 实测合同详情页「匹配的模板」全部变成无匹配、
    「生成文件夹」按钮变灰，事后要等 1 小时缓存过期才自愈。库名各不相同，并入前缀后
    两边键互不可见；同一套栈的 uvicorn / qcluster / mcp_server / broker 用同一个
    DB_NAME，键仍完全一致，不影响任何跨进程协作。

    Args:
        db_name: 当前连接的数据库名；为空时退化为 ``default`` 命名空间。

    Returns:
        形如 ``lawfirm:fachuan_dev`` 的键前缀。
    """
    prefix = str(_safe_get_config("performance.cache.key_prefix", "lawfirm") or "lawfirm")
    return f"{prefix}:{_normalize_key_component(str(db_name or ''))}"


def get_cache_config(db_name: str | None = None) -> dict[str, Any]:
    """
    获取缓存配置

    优先使用 Redis（通过 REDIS_URL 或 DJANGO_CACHE_REDIS_URL 配置），
    未配置则回退到 Django 内置的本地内存缓存。

    Args:
        db_name: 当前连接的数据库名，用于隔离缓存命名空间（见 ``get_cache_key_prefix``）。

    Returns:
        Django CACHES 配置字典
    """
    default_timeout = _safe_get_config("performance.cache.default_timeout", 300)
    key_prefix = get_cache_key_prefix(db_name)

    from apps.core.config.django_runtime import resolve_cache_redis_url

    redis_url = resolve_cache_redis_url()
    if redis_url:
        return {
            "default": {
                "BACKEND": "django.core.cache.backends.redis.RedisCache",
                "LOCATION": redis_url,
                "KEY_PREFIX": key_prefix,
                "TIMEOUT": default_timeout,
            }
        }

    return {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "unique-lawfirm-cache",
            "OPTIONS": {
                "MAX_ENTRIES": 1000,
            },
            "KEY_PREFIX": key_prefix,
            "TIMEOUT": default_timeout,
        }
    }


# 缓存 key 常量
class CacheKeys:
    """缓存 key 定义"""

    # 用户相关
    USER_ORG_ACCESS = "user:org_access:{user_id}"  # 用户组织访问权限
    USER_TEAMS = "user:teams:{user_id}"  # 用户团队列表

    # 案件相关
    CASE_ACCESS_GRANTS = "case:access_grants:{user_id}"  # 用户案件访问授权

    # 自动化相关
    AUTOMATION_COURT_SMS_RECOVERY_SCHEDULED = "automation:court_sms_recovery_scheduled"

    # 配置相关
    CASE_STAGES_CONFIG = "config:case_stages"  # 案件阶段配置
    LEGAL_STATUS_CONFIG = "config:legal_status"  # 诉讼地位配置
    SYSTEM_CONFIG = "system_config:{key}"

    # 法院系统 Token 相关
    COURT_TOKEN = "court_token:{site_name}:{account}"  # 法院系统 Token
    # 自动化 Token 性能监控
    AUTOMATION_TOKEN_PERF_ACQUISITION = "automation:token:perf:acquisition:{acquisition_id}"
    AUTOMATION_TOKEN_PERF_CONCURRENT = "automation:token:perf:concurrent:{site_name}"
    AUTOMATION_TOKEN_PERF_COUNTER = "automation:token:perf:counter:{date}:{site_name}:{metric}"

    # Prompt 相关
    PROMPT_TEMPLATE = "prompt_template:{name}"
    PROMPT_VERSION_ACTIVE = "prompt_version:active:{name}"

    # Documents 模板匹配相关(包含版本号以便模板变更自动失效)
    DOCUMENTS_MATCH_CONTRACT_TEMPLATES = "documents:matching:contract_templates:{case_type}:{version}"
    DOCUMENTS_MATCH_FOLDER_TEMPLATES = "documents:matching:folder_templates:{template_type}:{case_type}:{version}"
    DOCUMENTS_MATCH_CASE_FILE_TEMPLATES = (
        "documents:matching:case_file_templates:{case_type}:{case_stage}:{institutions}:{version}"
    )
    DOCUMENTS_MATCHING_VERSION_DOCUMENT_TEMPLATES = "documents:matching:version:document_templates"
    DOCUMENTS_MATCHING_VERSION_FOLDER_TEMPLATES = "documents:matching:version:folder_templates"

    @classmethod
    def user_org_access(cls, user_id: int) -> str:
        return cls.USER_ORG_ACCESS.format(user_id=user_id)

    @classmethod
    def user_teams(cls, user_id: int) -> str:
        return cls.USER_TEAMS.format(user_id=user_id)

    @classmethod
    def case_access_grants(cls, user_id: int) -> str:
        return cls.CASE_ACCESS_GRANTS.format(user_id=user_id)

    @classmethod
    def automation_court_sms_recovery_scheduled(cls) -> str:
        return cls.AUTOMATION_COURT_SMS_RECOVERY_SCHEDULED

    @classmethod
    def court_token(cls, site_name: str, account: str) -> str:
        return cls.COURT_TOKEN.format(
            site_name=_normalize_key_component(site_name, max_len=64),
            account=_hash_key_component(account),
        )

    @classmethod
    def automation_token_perf_acquisition(cls, acquisition_id: str) -> str:
        return cls.AUTOMATION_TOKEN_PERF_ACQUISITION.format(acquisition_id=acquisition_id)

    @classmethod
    def automation_token_perf_concurrent(cls, *, site_name: str = "all") -> str:
        return cls.AUTOMATION_TOKEN_PERF_CONCURRENT.format(site_name=site_name or "all")

    @classmethod
    def automation_token_perf_counter(cls, *, date: str, site_name: str, metric: str) -> str:
        return cls.AUTOMATION_TOKEN_PERF_COUNTER.format(date=date, site_name=site_name or "all", metric=metric)

    @classmethod
    def prompt_template(cls, name: str) -> str:
        return cls.PROMPT_TEMPLATE.format(name=name)

    @classmethod
    def prompt_version_active(cls, name: str) -> str:
        return cls.PROMPT_VERSION_ACTIVE.format(name=name)

    @classmethod
    def system_config(cls, key: str) -> str:
        return cls.SYSTEM_CONFIG.format(key=key)

    @classmethod
    def documents_matching_contract_templates(cls, *, case_type: str, version: int) -> str:
        return cls.DOCUMENTS_MATCH_CONTRACT_TEMPLATES.format(case_type=case_type or "", version=version or 1)

    @classmethod
    def documents_matching_folder_templates(cls, *, template_type: str, case_type: str, version: int) -> str:
        return cls.DOCUMENTS_MATCH_FOLDER_TEMPLATES.format(
            template_type=template_type or "",
            case_type=case_type or "",
            version=version or 1,
        )

    @classmethod
    def documents_matching_case_file_templates(
        cls, *, case_type: str, case_stage: str, institutions: str = "", version: int
    ) -> str:
        return cls.DOCUMENTS_MATCH_CASE_FILE_TEMPLATES.format(
            case_type=case_type or "",
            case_stage=case_stage or "",
            institutions=institutions or "all",
            version=version or 1,
        )

    @classmethod
    def documents_matching_version_document_templates(cls) -> str:
        return cls.DOCUMENTS_MATCHING_VERSION_DOCUMENT_TEMPLATES

    @classmethod
    def documents_matching_version_folder_templates(cls) -> str:
        return cls.DOCUMENTS_MATCHING_VERSION_FOLDER_TEMPLATES


# 缓存超时时间(秒)
_DEFAULT_TIMEOUTS: dict[str, int] = {
    "SHORT": 60,
    "MEDIUM": 300,
    "LONG": 3600,
    "DAY": 86400,
}


class _CacheTimeoutMeta(type):
    _cache: dict[str, int] = {}

    def __getattribute__(cls, name: str) -> int:
        if name in _DEFAULT_TIMEOUTS:
            cached = cls._cache.get(name)
            if cached is not None:
                return cached
            config_key = f"performance.cache.timeout_{name.lower()}"
            value = int(_safe_get_config(config_key, _DEFAULT_TIMEOUTS[name]))
            cls._cache[name] = value
            return value
        return super().__getattribute__(name)  # type: ignore[no-any-return]  # metaclass __getattribute__ 返回 Any


class CacheTimeout(metaclass=_CacheTimeoutMeta):
    """缓存超时时间定义"""

    @classmethod
    def get_short(cls) -> int:
        """短期缓存(1分钟)"""
        return int(cls.SHORT)

    @classmethod
    def get_medium(cls) -> int:
        """中期缓存(5分钟)"""
        return int(cls.MEDIUM)

    @classmethod
    def get_long(cls) -> int:
        """长期缓存(1小时)"""
        return int(cls.LONG)

    @classmethod
    def get_day(cls) -> int:
        """日缓存(1天)"""
        return int(cls.DAY)

    @classmethod
    def until_end_of_day(cls, *, now: Any | None = None, buffer_seconds: int = 3600) -> int:
        from datetime import datetime, time, timedelta

        from django.utils import timezone

        if now is None:
            now = timezone.now()

        if timezone.is_naive(now):
            now = timezone.make_aware(now, timezone.get_current_timezone())

        end = timezone.make_aware(
            datetime.combine(now.date() + timedelta(days=1), time.min),
            timezone.get_current_timezone(),
        )
        seconds = int((end - now).total_seconds()) + int(buffer_seconds or 0)
        return max(1, seconds)

    # 保持向后兼容的常量
    SHORT = 60
    MEDIUM = 300
    LONG = 3600
    DAY = 86400


def invalidate_user_access_context(user_id: int, *, org_access: bool = True, case_grants: bool = True) -> None:
    from django.core.cache import cache

    keys: list[Any] = []
    if org_access:
        keys.append(CacheKeys.user_org_access(user_id))
    if case_grants:
        keys.append(CacheKeys.case_access_grants(user_id))
    if keys:
        cache.delete_many(keys)


def invalidate_users_access_context(user_ids: list[int], *, org_access: bool = True, case_grants: bool = True) -> None:
    from django.core.cache import cache

    keys: list[str] = []
    for user_id in user_ids or []:
        if org_access:
            keys.append(CacheKeys.user_org_access(user_id))
        if case_grants:
            keys.append(CacheKeys.case_access_grants(user_id))
    if keys:
        cache.delete_many(keys)


_version_bump_lock: Any = None


def _get_version_bump_lock() -> Any:
    global _version_bump_lock
    if _version_bump_lock is None:
        import threading

        _version_bump_lock = threading.Lock()
    return _version_bump_lock


def bump_cache_version(key: str, *, timeout: int) -> int:
    from django.core.cache import cache

    cache.add(key, 1, timeout=timeout)
    try:
        return int(cache.incr(key))
    except (ConnectionError, TimeoutError, OSError, ValueError, TypeError):
        with _get_version_bump_lock():
            current = int(cache.get(key) or 1)
            new_val = current + 1
            cache.set(key, new_val, timeout=timeout)
            return new_val


def delete_cache_key(key: str) -> None:
    from django.core.cache import cache

    cache.delete(key)


import logging

logger = logging.getLogger(__name__)
