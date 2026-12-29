"""Module for django runtime."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

_TRUE_VALUES = ("true", "1", "yes", "y", "on")

# Tailscale MagicDNS 域名统一以 .ts.net 结尾，开启 LAN 访问时一并放行，避免每台 Tailnet 设备都需手写进 DJANGO_LAN_ALLOWED_HOSTS
_LAN_TAILNET_HOST_SUFFIXES = (".ts.net",)


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    if not value:
        return default
    return value.lower() in _TRUE_VALUES


def _split_csv(value: str) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


@dataclass(frozen=True)
class DjangoSecurityConfig:
    is_production: bool
    debug: bool
    allow_lan: bool
    secret_key: str
    allowed_hosts: list[str]
    credential_encryption_key: str
    scraper_encryption_key: str


def _resolve_secret_key(is_production: bool, dev_secret_key: str) -> str:
    """解析 SECRET_KEY"""
    env_secret_key = os.environ.get("DJANGO_SECRET_KEY", "")
    if not is_production:
        return env_secret_key if env_secret_key else dev_secret_key
    if (
        not env_secret_key
        or env_secret_key in ("change-me-in-production", dev_secret_key)
        or env_secret_key.startswith("django-insecure-")
        or len(env_secret_key) < 50
    ):
        raise RuntimeError("生产环境必须设置安全的 DJANGO_SECRET_KEY")
    return env_secret_key


def _validate_fernet_key(key: str, env_name: str) -> None:
    """验证 Fernet 密钥有效性"""
    try:
        Fernet(key.encode())
    except Exception as e:
        raise RuntimeError(f"{env_name} 无效(必须是 Fernet key)") from e


def _resolve_encryption_keys(is_production: bool) -> tuple[str, str]:
    """解析加密密钥"""
    env_credential_key = (os.environ.get("CREDENTIAL_ENCRYPTION_KEY", "") or "").strip()
    env_scraper_key = (os.environ.get("SCRAPER_ENCRYPTION_KEY", "") or "").strip()

    if is_production:
        if not env_credential_key:
            raise RuntimeError("生产环境必须设置 CREDENTIAL_ENCRYPTION_KEY(Fernet 密钥)")
        _validate_fernet_key(env_credential_key, "CREDENTIAL_ENCRYPTION_KEY")
        credential_key = env_credential_key
        if env_scraper_key:
            _validate_fernet_key(env_scraper_key, "SCRAPER_ENCRYPTION_KEY")
            scraper_key = env_scraper_key
        else:
            scraper_key = credential_key
    else:
        _dev_fallback_key = Fernet.generate_key().decode()
        credential_key = env_credential_key if env_credential_key else _dev_fallback_key
        scraper_key = env_scraper_key if env_scraper_key else credential_key
    return credential_key, scraper_key


def resolve_security_config(
    *,
    dev_secret_key: str,
    default_allowed_hosts_dev: Sequence[str],
    default_allowed_hosts_prod: Sequence[str],
) -> DjangoSecurityConfig:
    # 安全审计 D-01：DEBUG 缺省关闭（fail-closed）——忘设环境变量时按生产口径启动，
    # 开发环境需显式 DJANGO_DEBUG=true。
    is_production = not _env_bool("DJANGO_DEBUG", False)
    allow_lan = _env_bool("DJANGO_ALLOW_LAN", False)
    lan_allowed_hosts_env = os.environ.get("DJANGO_LAN_ALLOWED_HOSTS", "").strip()

    secret_key = _resolve_secret_key(is_production, dev_secret_key)
    credential_key, scraper_key = _resolve_encryption_keys(is_production)

    allowed_hosts_env = os.environ.get("DJANGO_ALLOWED_HOSTS", "")
    if allowed_hosts_env:
        allowed_hosts = _split_csv(allowed_hosts_env)
    elif is_production:
        allowed_hosts = list(default_allowed_hosts_prod)
    else:
        allowed_hosts = list(default_allowed_hosts_dev)

    if allow_lan:
        if is_production:
            raise RuntimeError("生产环境禁止启用 DJANGO_ALLOW_LAN")
        if not lan_allowed_hosts_env:
            raise RuntimeError("启用 DJANGO_ALLOW_LAN 必须同时设置 DJANGO_LAN_ALLOWED_HOSTS(逗号分隔)")
        lan_hosts = _split_csv(lan_allowed_hosts_env)
        allowed_hosts = sorted(
            set([h for h in allowed_hosts if h != "*"] + lan_hosts + list(_LAN_TAILNET_HOST_SUFFIXES))
        )

    return DjangoSecurityConfig(
        is_production=is_production,
        debug=not is_production,
        allow_lan=allow_lan,
        secret_key=secret_key,
        allowed_hosts=allowed_hosts,
        credential_encryption_key=credential_key,
        scraper_encryption_key=scraper_key,
    )


def resolve_cors_and_csrf(
    *,
    debug: bool,
    allow_lan: bool,
    safe_cors_origins: Sequence[str],
) -> dict[str, object]:
    if allow_lan:
        csrf_origins = os.environ.get("CSRF_TRUSTED_ORIGINS", "")
        cors_origins = os.environ.get("CORS_ALLOWED_ORIGINS", "")
        if not cors_origins or not csrf_origins:
            raise RuntimeError("启用 DJANGO_ALLOW_LAN 必须显式设置 CORS_ALLOWED_ORIGINS 与 CSRF_TRUSTED_ORIGINS")
        return {
            "CORS_ALLOWED_ORIGINS": _split_csv(cors_origins),
            "CSRF_TRUSTED_ORIGINS": _split_csv(csrf_origins),
        }

    if debug:
        return {
            "CORS_ALLOW_ALL_ORIGINS": False,
            "CORS_ALLOWED_ORIGINS": list[Any](safe_cors_origins),
            "CSRF_TRUSTED_ORIGINS": list[Any](safe_cors_origins),
        }

    cors_origins = os.environ.get("CORS_ALLOWED_ORIGINS", "")
    csrf_origins = os.environ.get("CSRF_TRUSTED_ORIGINS", "")
    if not cors_origins or not csrf_origins:
        raise RuntimeError("生产环境必须显式设置 CORS_ALLOWED_ORIGINS 与 CSRF_TRUSTED_ORIGINS")
    return {
        "CORS_ALLOWED_ORIGINS": _split_csv(cors_origins),
        "CSRF_TRUSTED_ORIGINS": _split_csv(csrf_origins),
    }


def resolve_perm_open_access(*, is_production: bool) -> bool:
    env_value = os.environ.get("PERM_OPEN_ACCESS", "").strip()
    enabled = env_value.lower() in _TRUE_VALUES
    if is_production:
        if enabled:
            raise RuntimeError("生产环境禁止启用 PERM_OPEN_ACCESS")
        return False
    return enabled if env_value else False


def resolve_rate_limit() -> dict[str, int]:
    """限流阈值。

    ## 为何 upload/export/task/ocr 的阈值放得很宽

    本系统是**本地/内网部署、同一个律所自用**，不存在对外暴露的刷接口场景。
    原来的 20 次/分钟上传阈值反而误伤了正常业务：材料包归案是一次性传
    几十个附件（实测 164 页卷宗拆成 36 段 → 36 次上传），第 21 次开始全部
    429，而且前端静默 continue —— 律师看到「已归案」，实际材料成批缺失。

    所以这几个“天然批量”的端点放到 600/分钟（足够 5 个 100 段级材料包并发），
    保留其存在只为防止真正的死循环（比如前端 bug 导致的无限重试），
    不再是业务约束。

    **认证接口保持严格**（5 次/分钟）：那是唯一一个“猜密码”有意义的入口，
    即使内网也不该放开。
    """
    return {
        "DEFAULT_REQUESTS": 600,
        "DEFAULT_WINDOW": 60,
        # 登录/注册：唯一保留严格限流的入口（防暴力猜密码，内网也适用）
        "AUTH_REQUESTS": 5,
        "AUTH_WINDOW": 60,
        # 以下四项是天然批量操作：材料包归案 / 批量导出 / 批量建任务 / 多页 OCR
        "UPLOAD_REQUESTS": 600,
        "UPLOAD_WINDOW": 60,
        "EXPORT_REQUESTS": 600,
        "EXPORT_WINDOW": 60,
        "OCR_REQUESTS": 600,
        "OCR_WINDOW": 60,
        "TASK_REQUESTS": 600,
        "TASK_WINDOW": 60,
        "LLM_REQUESTS": 120,
        "LLM_WINDOW": 60,
        "LLM_HISTORY_REQUESTS": 300,
        "LLM_HISTORY_WINDOW": 60,
        "ADMIN_REQUESTS": 300,
        "ADMIN_WINDOW": 60,
    }


def resolve_redis_url() -> str:
    """
    统一解析 Redis URL。

    优先级：专用环境变量 > REDIS_URL 基础变量 > 空字符串

    - REDIS_URL: 基础变量，一处配置即可覆盖 cache / channel / q_cluster
    - DJANGO_CACHE_REDIS_URL: 专门覆盖 cache（优先于 REDIS_URL）
    - DJANGO_CHANNEL_REDIS_URL: 专门覆盖 channel layer（优先于 REDIS_URL）

    Returns:
        Redis URL 字符串，未配置则返回空字符串
    """
    # 通用基础变量
    base_url = (os.environ.get("REDIS_URL", "") or "").strip()
    return base_url


def resolve_cache_redis_url() -> str:
    """解析 cache 专用 Redis URL（DJANGO_CACHE_REDIS_URL 优先于 REDIS_URL）"""
    dedicated = (os.environ.get("DJANGO_CACHE_REDIS_URL", "") or "").strip()
    if dedicated:
        return dedicated
    return resolve_redis_url()


def resolve_channel_redis_url() -> str:
    """解析 channel layer 专用 Redis URL（DJANGO_CHANNEL_REDIS_URL 优先于 REDIS_URL）"""
    dedicated = (os.environ.get("DJANGO_CHANNEL_REDIS_URL", "") or "").strip()
    if dedicated:
        return dedicated
    return resolve_redis_url()


def resolve_channel_layers() -> dict[str, object]:
    redis_url = resolve_channel_redis_url()
    if redis_url:
        return {
            "default": {
                "BACKEND": "channels_redis.core.RedisChannelLayer",
                "CONFIG": {"hosts": [redis_url]},
            }
        }
    return {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}


def _q_cluster_name(secret_key: str) -> str:
    """按 SECRET_KEY 指纹派生集群名，实现队列按密钥纪元隔离。

    Django-Q 用 SECRET_KEY 签名任务，Redis broker 的队列 key 却只含集群名
    （django_q:{name}:q）。key 轮换后，旧进程（--reload/watchfiles 重启时
    被孤儿化的 qcluster 残树）仍会 BLPOP 同一队列，把新 key 签的任务以
    BadSignature 静默丢弃。队列 key 带上 key 指纹后，不同密钥纪元的进程
    天然读写不同队列，跨纪元互偷任务在结构上不再可能。
    """
    env_name = os.environ.get("DJANGO_Q_CLUSTER_NAME", "").strip()
    if env_name:
        return env_name
    if not secret_key:
        return "default"
    digest = hashlib.sha256(secret_key.encode()).hexdigest()[:8]
    return f"default-{digest}"


#: 长任务分池在 ALT_CLUSTERS 里的键；fachuan-qcluster-long.service 用
#: Q_CLUSTER_NAME=long 消费它，长任务提交点用 submission.long_cluster_name() 路由。
LONG_CLUSTER_NAME = "long"


def _resolve_q_alt_clusters() -> dict[str, dict[str, object]]:
    """解析 ALT_CLUSTERS（备用队列池）。

    无论是否启用长任务池，Q_CLUSTER 都必须**始终带 ALT_CLUSTERS 键**：
    django_q.conf 在 Q_CLUSTER_NAME 环境变量生效时用 ``conf.pop("ALT_CLUSTERS")``
    —— **没有默认值**，缺键直接 KeyError，长任务 qcluster 起不来。未启用时给 {}。

    长任务池只在 DJANGO_Q_ENABLE_LONG_CLUSTER 为真时存在（仅生产 systemd 的
    fachuan-qcluster-long.service 需要它）；本地/单进程部署不设该变量，
    长任务与之相关的提交全部走默认队列，行为完全不变。

    池内 retry 必须 > timeout：django-q 的 retry 是「等 worker ack 的秒数」，
    不短于 timeout 时任务会在被 worker 判超时杀掉前先被重投一遍（django-q 只在
    Conf 载入时告警、不阻止启动，所以默认值取 7500 > 7200）。
    """
    if not _env_bool("DJANGO_Q_ENABLE_LONG_CLUSTER", False):
        return {}
    return {
        LONG_CLUSTER_NAME: {
            # 长任务占着 worker 就是几十分钟（OCR/云解析），worker 越多内存峰值越高，默认 2
            "workers": int(os.environ.get("DJANGO_Q_LONG_WORKERS", "2") or "2"),
            "timeout": int(os.environ.get("DJANGO_Q_LONG_TIMEOUT", "7200") or "7200"),
            "retry": int(os.environ.get("DJANGO_Q_LONG_RETRY", "7500") or "7500"),
            "queue_limit": int(os.environ.get("DJANGO_Q_LONG_QUEUE_LIMIT", "20") or "20"),
            "bulk": 10,
            # 长任务重跑一次就是几十块钱的云端调用，不自动重试；失败由业务侧显式重提
            "max_attempts": 1,
        }
    }


def resolve_q_cluster(secret_key: str = "") -> dict[str, object]:
    """
    解析 Django-Q 集群配置。

    当 REDIS_URL 存在时使用 Redis broker（性能优于 ORM broker），
    否则回退到 ORM broker（仅适合开发/单进程）。

    集群名默认由 SECRET_KEY 指纹派生（见 _q_cluster_name），可用
    DJANGO_Q_CLUSTER_NAME 显式覆盖。

    ALT_CLUSTERS 始终存在（见 _resolve_q_alt_clusters）：启用长任务池时含 "long"，
    否则为 {}。平台字段（redis/orm/poll 等）不放进去——django-q 把 ALT_CLUSTERS[name]
    叠加在 Q_CLUSTER 之上，broker 配置继承自 Q_CLUSTER。
    """
    base: dict[str, object] = {
        "name": _q_cluster_name(secret_key),
        "workers": int(os.environ.get("DJANGO_Q_WORKERS", "4") or "4"),
        "recycle": int(os.environ.get("DJANGO_Q_RECYCLE", "100") or "100"),
        "timeout": int(os.environ.get("DJANGO_Q_TIMEOUT", "600") or "600"),
        "retry": int(os.environ.get("DJANGO_Q_RETRY", "1200") or "1200"),
        "queue_limit": int(os.environ.get("DJANGO_Q_QUEUE_LIMIT", "50") or "50"),
        "bulk": int(os.environ.get("DJANGO_Q_BULK", "10") or "10"),
        "max_attempts": int(os.environ.get("DJANGO_Q_MAX_ATTEMPTS", "3") or "3"),
        "catch_up": (os.environ.get("DJANGO_Q_CATCH_UP", "False") or "").lower() in _TRUE_VALUES,
        "ALT_CLUSTERS": _resolve_q_alt_clusters(),
    }

    redis_url = resolve_redis_url()
    if redis_url:
        # Redis broker：入队/出队更快，与 cache/channel 共享同一 Redis 实例
        base["redis"] = redis_url
    else:
        # ORM broker：任务队列存在 PostgreSQL，仅适合开发/单进程
        base["orm"] = os.environ.get("DJANGO_Q_ORM", "default") or "default"
        base["poll"] = float(os.environ.get("DJANGO_Q_POLL", "0.5") or "0.5")

    return base


def resolve_contract_folder_browse_roots() -> list[str]:
    env_value = os.environ.get("CONTRACT_FOLDER_BROWSE_ROOTS", "").strip()
    if env_value:
        return [p.strip() for p in env_value.replace(";", ",").split(",") if p.strip()]

    if sys.platform == "darwin":
        return ["/Users", "/Volumes"]
    if sys.platform.startswith("win"):
        return ["C:\\"]
    # Linux 浏览根只看运行用户自己的 home 与挂载点，不再放行整个 /home：
    # 多用户/多服务共机的 Ubuntu 上 /home 下还有别人的家目录，浏览与绑定端点
    # 一旦以 /home 为根即可枚举其他账户目录名；收窄到 Path.home() 后默认只能
    # 触达本服务账号的家目录与 /mnt（需要更大范围时用 CONTRACT_FOLDER_BROWSE_ROOTS）。
    return [str(Path.home().resolve()), "/mnt"]


def resolve_web_worker_count() -> int:
    """归一 web 进程数（守卫盲区修正：合并所有已知 worker 信号取最大值）。

    - WEB_CONCURRENCY: 社区惯例显式声明
    - UVICORN_WORKERS: docker-entrypoint.sh 实际消费的变量（容器内缺省 4）
    - GUNICORN_WORKERS: 兼容 gunicorn 部署脚本
    旧守卫只看 WEB_CONCURRENCY（缺省 1），标准 Docker 部署下永远不触发。
    """
    counts: list[int] = []
    for name in ("WEB_CONCURRENCY", "UVICORN_WORKERS", "GUNICORN_WORKERS"):
        raw = (os.environ.get(name, "") or "").strip()
        if not raw:
            continue
        try:
            counts.append(max(int(raw), 1))
        except ValueError:
            continue
    return max(counts) if counts else 1


#: CSP nonce 占位符：``SecurityHeadersMiddleware`` 每请求生成随机 nonce 并替换此占位符；
#: 旧落地页 ``/index/`` 的内联 ``<script nonce="{{ request.csp_nonce }}">`` 据此放行。
#: 显式 env 策略也可写 ``'nonce-{csp_nonce}'`` 使用同一机制。
CSP_NONCE_PLACEHOLDER = "{csp_nonce}"

#: 默认 CSP 策略（Text/JS 页）：安全审计 B-INJ-16。
#:
#: - 非 DEBUG **默认强制执行**（写入 ``CONTENT_SECURITY_POLICY``，不是 Report-Only）；
#:   需要退回观察态时显式设 ``CONTENT_SECURITY_POLICY_ENFORCE=0``；
#: - ``script-src`` **不放 ``'unsafe-inline'``**：内联脚本一旦允许，XSS 可直接执行；
#:   内联 ``<script>`` 走每请求 nonce，旧落地页 ``/index/`` 的 14 个 ``onclick=`` 已改为
#:   ``addEventListener``；
#: - ``https://cdnjs.cloudflare.com``：旧落地页外链 GSAP / ScrollTrigger / three.js（带 SRI），
#:   留在白名单里避免把静态库打进仓库；
#: - ``style-src`` 仍保留 ``'unsafe-inline'``：React / 第三方组件大量使用 inline style 属性，
#:   去掉会大面积破坏样式；之后可随 nonce/hash 方案再收紧；
#: - 后台使用独立策略，只约束基址与嵌入来源，保留 Django admin 的内联脚本行为。
DEFAULT_CSP_POLICY = (
    "default-src 'self' data: blob:; "
    "img-src 'self' data: blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' https://cdnjs.cloudflare.com 'nonce-{csp_nonce}'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "object-src 'none'; "
    "base-uri 'self'"
)

#: 默认 API 响应 CSP 策略：API 只返回 JSON，不允许任何子资源。
DEFAULT_CSP_API_POLICY = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'"
)

DEFAULT_CSP_ADMIN_POLICY = "base-uri 'self'; frame-ancestors 'self'"

_CSP_ENV_KEYS = (
    "CONTENT_SECURITY_POLICY",
    "CONTENT_SECURITY_POLICY_REPORT_ONLY",
    "CONTENT_SECURITY_POLICY_API",
    "CONTENT_SECURITY_POLICY_API_REPORT_ONLY",
    "CONTENT_SECURITY_POLICY_ADMIN",
    "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY",
)


def resolve_content_security_policy(*, debug: bool) -> dict[str, str]:
    """解析浏览器安全策略（CSP）的 6 个 settings 值（安全审计 B-INJ-16）。

    语义：
    1. 6 个 ``CONTENT_SECURITY_POLICY*`` 环境变量原样透传（strip）；
    2. **仅非 DEBUG** 才填默认值（DEBUG 下不套默认 CSP，避免开发热重载被拦）；
    3. 非 DEBUG **默认强制执行**：默认策略写入 ``CONTENT_SECURITY_POLICY`` /
       ``CONTENT_SECURITY_POLICY_API``，两个 Report-Only 键默认空；
    4. ``CONTENT_SECURITY_POLICY_ENFORCE=0``（或 false/no/off）显式退回 Report-Only 观察：
       默认策略进 Report-Only，强制键留空；
    5. 显式环境变量始终优先：已配强制键就保留；只配 Report-Only 时保持旧优先级语义
       （强制模式下把 Report-Only 搬去强制键，观察模式下原样保留）；
    6. 默认策略的 ``script-src`` 不含 ``'unsafe-inline'``，内联脚本用每请求 nonce
       （``CSP_NONCE_PLACEHOLDER``，由中间件替换）；后台显式配置原样保留，两键皆空时使用独立默认值。
    """
    values = {key: (os.environ.get(key, "") or "").strip() for key in _CSP_ENV_KEYS}
    if debug:
        return values

    raw_enforce = (os.environ.get("CONTENT_SECURITY_POLICY_ENFORCE", "") or "").lower().strip()
    enforce = raw_enforce not in ("0", "false", "no", "off")
    if not values["CONTENT_SECURITY_POLICY_ADMIN"] and not values["CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY"]:
        admin_key = "CONTENT_SECURITY_POLICY_ADMIN" if enforce else "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY"
        values[admin_key] = DEFAULT_CSP_ADMIN_POLICY
    if enforce:
        if not values["CONTENT_SECURITY_POLICY"]:
            if values["CONTENT_SECURITY_POLICY_REPORT_ONLY"]:
                values["CONTENT_SECURITY_POLICY"] = values["CONTENT_SECURITY_POLICY_REPORT_ONLY"]
                values["CONTENT_SECURITY_POLICY_REPORT_ONLY"] = ""
            else:
                values["CONTENT_SECURITY_POLICY"] = DEFAULT_CSP_POLICY
        if not values["CONTENT_SECURITY_POLICY_API"]:
            if values["CONTENT_SECURITY_POLICY_API_REPORT_ONLY"]:
                values["CONTENT_SECURITY_POLICY_API"] = values["CONTENT_SECURITY_POLICY_API_REPORT_ONLY"]
                values["CONTENT_SECURITY_POLICY_API_REPORT_ONLY"] = ""
            else:
                values["CONTENT_SECURITY_POLICY_API"] = DEFAULT_CSP_API_POLICY
    else:
        if not values["CONTENT_SECURITY_POLICY_REPORT_ONLY"] and not values["CONTENT_SECURITY_POLICY"]:
            values["CONTENT_SECURITY_POLICY_REPORT_ONLY"] = DEFAULT_CSP_POLICY
        if not values["CONTENT_SECURITY_POLICY_API_REPORT_ONLY"] and not values["CONTENT_SECURITY_POLICY_API"]:
            values["CONTENT_SECURITY_POLICY_API_REPORT_ONLY"] = DEFAULT_CSP_API_POLICY
    return values


def validate_runtime_topology(
    *,
    debug: bool,
    web_workers: int,
    q_workers: int,
    cache_backend: str,
    channel_backend: str,
    redis_cache_configured: bool,
    redis_channel_configured: bool,
) -> list[str]:
    """启动期缓存/通道拓扑校验（fail-fast + 引导式 WARNING）。

    - 生产多进程 + 进程本地后端：RuntimeError（可用 DJANGO_ALLOW_LOCMEM_CACHE=true
      显式豁免，豁免后降级为 WARNING，把决定权交给部署者）。
    - 生产单进程 + 无 Redis：WARNING 引导配置（不 fail，保护最小单机部署）。

    Returns: 需要打印的 WARNING 文案列表。
    """
    if debug:
        return []
    allow_local = _env_bool("DJANGO_ALLOW_LOCMEM_CACHE", False)
    multiprocess = web_workers > 1 or q_workers > 1
    warnings: list[str] = []
    topology = f"web_workers={web_workers}, q_workers={q_workers}"

    if not redis_cache_configured and cache_backend.endswith("LocMemCache"):
        hint = "设置 REDIS_URL（或 DJANGO_CACHE_REDIS_URL）"
        if multiprocess and not allow_local:
            raise RuntimeError(
                f"生产多进程拓扑（{topology}）使用 LocMemCache：限流计数与缓存按进程分裂。"
                f"请 {hint}；确知风险的自担场景可设 DJANGO_ALLOW_LOCMEM_CACHE=true 显式豁免。"
            )
        if multiprocess:
            warnings.append(f"DJANGO_ALLOW_LOCMEM_CACHE=true 已放行 LocMemCache（{topology}）；建议尽快 {hint}")
        else:
            warnings.append(f"生产环境未配置 Redis，cache 使用 LocMemCache（单进程拓扑自洽）；建议 {hint}")

    if not redis_channel_configured and channel_backend.endswith("InMemoryChannelLayer"):
        hint = "设置 REDIS_URL（或 DJANGO_CHANNEL_REDIS_URL）"
        if multiprocess and not allow_local:
            raise RuntimeError(
                f"生产多进程拓扑（{topology}）使用 InMemoryChannelLayer：跨进程 WebSocket 推送不可达。"
                f"请 {hint}；或设 DJANGO_ALLOW_LOCMEM_CACHE=true 显式豁免。"
            )
        if multiprocess:
            warnings.append(f"InMemoryChannelLayer 已被显式豁免（{topology}）；建议尽快 {hint}")
        else:
            warnings.append("生产环境未配置 Redis，channel layer 为进程内存实现；建议 " + hint)
    return warnings
