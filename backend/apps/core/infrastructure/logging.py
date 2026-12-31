"""
Django 日志配置模块
提供结构化日志配置

Docker 环境支持：
- 自动检测 Docker 环境
- 优先输出到 stdout/stderr（Docker 日志收集）
- 同时保留文件日志（持久化到 Volume）
"""

import contextlib
import logging
import os
import re
import sys
from collections.abc import Mapping
from typing import Any, ClassVar


def _safe_get_config(key: str, default: Any = None) -> Any:
    """安全获取配置，避免循环导入"""
    try:
        from apps.core.config import get_config

        return get_config(key, default)
    except (ImportError, AttributeError, KeyError):
        return default


def _is_docker_environment() -> bool:
    """
    检测是否在 Docker 环境中运行

    检测方法：
    1. 检查 /.dockerenv 文件
    2. 检查 /proc/1/cgroup 中是否包含 docker
    3. 检查环境变量 DOCKER_CONTAINER
    """
    # 方法1: 检查 .dockerenv 文件
    if os.path.exists("/.dockerenv"):
        return True

    # 方法2: 检查 cgroup
    try:
        with open("/proc/1/cgroup") as f:
            if "docker" in f.read():
                return True
    except (FileNotFoundError, PermissionError):
        pass

    # 方法3: 检查环境变量
    if os.environ.get("DOCKER_CONTAINER") == "true":
        return True

    # 方法4: 检查常见容器内数据库主机标识
    db_host = os.environ.get("DB_HOST", "")
    if db_host in {"postgres", "mysql", "mariadb"}:
        return True

    return False


def _argv_marks_test(argv: list[str]) -> bool:
    """可执行文件名是 pytest / py.test / ``manage.py test`` 都算测试运行。"""
    if not argv:
        return False
    if os.path.basename(argv[0] or "").startswith(("pytest", "py.test")):
        return True
    return len(argv) > 1 and argv[1] == "test"


def _modules_mark_test(modules: Any) -> bool:
    """settings 被 pytest 导入时，``pytest`` 一定已在 ``sys.modules`` 里。"""
    return "pytest" in modules or "py.test" in modules


def _is_test_run() -> bool:
    """判断当前进程是否为测试运行（pytest / ``manage.py test``）。

    为什么要判：测试进程与开发服务器**共用同一份** ``logs/error.log``，测试自己
    注入的假错误（``RuntimeError: boom`` / ``db error`` / ``test.docx``）会把真实
    错误淹掉。2026-12-08 盘点四天日志：741 条 ERROR 里约 47% 来自 pytest 运行，
    判真假只能靠 ``api.log`` 里「注册占位符服务」每分钟上百条反推启动窗口——
    那是事后猜，不是日志该有的样子。

    判据（任一命中即认定测试运行），只看进程自身形态，不碰数据库：

    - ``PYTEST_CURRENT_TEST``：pytest 执行用例期间自己设置的环境变量；
    - ``pytest`` 在 ``sys.modules`` 里（settings 被 pytest 导入时必然如此）；
    - 可执行名是 ``pytest`` / ``py.test``，或 ``manage.py test``。

    逃生舱：``DJANGO_LOG_TO_TEST_FILE=0`` 强制按生产口径落盘。
    """
    if os.environ.get("DJANGO_LOG_TO_TEST_FILE") == "0":
        return False
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    return _modules_mark_test(sys.modules) or _argv_marks_test(list(sys.argv or []))


class RequestContextFilter(logging.Filter):
    """自动注入 request_id / trace_id / span_id / task_name 到 LogRecord"""

    def filter(self, record: logging.LogRecord) -> bool:
        from apps.core.infrastructure.request_context import get_request_id, get_task_name, get_trace_ids

        record.request_id = get_request_id(fallback_generate=False) or ""
        trace_id, span_id = get_trace_ids()
        record.trace_id = trace_id or ""
        record.span_id = span_id or ""
        record.task_name = get_task_name() or ""
        return True


class VerboseFormatter(logging.Formatter):
    """安全格式化器：确保 request_id / trace_id / span_id / task_name 始终存在。

    当 RequestContextFilter 未运行时（如测试环境），为缺失字段提供默认值，
    避免 format 字符串中的 {request_id} 等字段抛出 KeyError。
    """

    _DEFAULTS: ClassVar[dict[str, str]] = {
        "request_id": "",
        "trace_id": "",
        "span_id": "",
        "task_name": "",
    }

    def format(self, record: logging.LogRecord) -> str:
        for attr, default in self._DEFAULTS.items():
            if not hasattr(record, attr):
                setattr(record, attr, default)
        return super().format(record)


class SensitiveDataFilter(logging.Filter):
    """敏感数据过滤器，自动脱敏日志中的敏感信息"""

    # 幂等闸：handler 级 filter 每个 handler 各自实例化一份，同一条 LogRecord 会被
    # console / file_api / file_error 依次过一遍 filter。脱敏是就地改写，首个 handler
    # 跑完记录已经干净，其余 handler 再跑只是白花正则（且 exc_text 会被重复 format）。
    # 标记打在 record 上（下划线开头，既不会被下面的 extra 脱敏循环扫到，也不进 JSON 顶层）。
    _SCRUBBED_ATTR = "_sensitive_scrubbed"

    # 需要完全遮蔽的字段名（归一化后精确匹配或后缀匹配，见 _is_sensitive_key）。
    # PII 类键（phone / phoneValue / id_card 等）与正文类键见 ``LOG_REDACTED_KEYS`` /
    # ``LOG_PII_KEYS``（apps.core.security.scrub），三处口径一致。
    _SENSITIVE_KEYS = frozenset(
        {
            "authorization",
            "token",
            "password",
            "passwd",
            "secret",
            "api_key",
            "apikey",
            "access_token",
            "refresh_token",
            "id_token",
            "session_token",
            "auth_token",
            "client_secret",
            "app_secret",
            "api_secret",
            "secret_key",
            "private_key",
            "access_key",
            "credential",
            "credentials",
            "phone",
            "phone_value",
            "mobile",
            "mobile_phone",
            "id_card",
            "id_number",
            "bank_card",
            "bank_account",
            "name_value",
            # 040-be-automation-3：token_preview / preview_token 含 Token 前 50 字符
            "token_preview",
            "preview_token",
        }
    )
    # `content` / `preview` / `body` 的整段遮蔽在 `_scrub_value` 里走
    # `apps.core.security.scrub.is_log_redacted_key`（与 `scrub_for_log` 同源）。
    _SENSITIVE_KEY_SUFFIXES = (
        "_token",
        "_secret",
        "_password",
        "_passwd",
        "_api_key",
        "_apikey",
        "_secret_key",
        "_private_key",
        "_access_key",
        "_token_preview",
        "_preview_token",
    )
    _CAMEL_BOUNDARY: ClassVar[re.Pattern[str]] = re.compile(r"([a-z0-9])([A-Z])")

    # 引号形态（JSON 双引号 / Python dict repr 单引号）的敏感键：保留 key 与引号，只打码值。
    # 覆盖 access_token / refresh_token / id_token / session_token / client_secret /
    # app_secret / secret_key / api_key / password / token / secret / authorization。
    _QUOTED_SENSITIVE_KEY_NAMES = (
        r"access[_-]?token|refresh[_-]?token|id[_-]?token|session[_-]?token|auth[_-]?token|"
        r"client[_-]?secret|app[_-]?secret|api[_-]?secret|secret[_-]?key|api[_-]?key|apikey|"
        r"password|passwd|authorization|token|secret"
    )

    # JWT 三段式形态（header.payload.signature，signature 可为空——未签名 token）
    _JWT_PATTERN: ClassVar[re.Pattern[str]] = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")

    # 消息中需要脱敏的正则模式
    _MSG_PATTERNS: ClassVar[list[tuple[re.Pattern[str], str]]] = [
        (re.compile(r"(Authorization:\s*Bearer\s+)\S+", re.IGNORECASE), r"\1***"),
        (re.compile(r"(token\s*=\s*)sk-\S+", re.IGNORECASE), r"\1***"),
        (re.compile(r"sk-[A-Za-z0-9]{20,}", re.IGNORECASE), "***"),
        # 安全审计：JWT 与 Bearer 凭证形态打码（token 可能以值形态出现在消息里）
        (_JWT_PATTERN, "***"),
        (re.compile(r"(Bearer\s+)\S+", re.IGNORECASE), r"\1***"),
    ]

    # 成品消息（% 格式化之后）才套用：模板里的 %s / %(token)s 不能被提前打码。
    _RENDERED_MSG_PATTERNS: ClassVar[list[tuple[re.Pattern[str], str]]] = [
        # 先处理带引号形态（JSON / dict repr / 转义 JSON），避免被下面的无引号规则截断半截
        (
            re.compile(
                rf'(?i)(["\'](?:{_QUOTED_SENSITIVE_KEY_NAMES})["\']\s*[:=]\s*)(["\'])'
                rf'((?:\\.|[^"\'\\\r\n])+?)\2'
            ),
            r"\1\2***\2",
        ),
        (
            re.compile(rf'(?i)(\\?["\'](?:{_QUOTED_SENSITIVE_KEY_NAMES})\\?["\']\s*[:=]\s*\\?")([^"\\\r\n]+)(\\?")'),
            r"\1***\3",
        ),
        (re.compile(r"(token\s*[:=]\s*)\S+", re.IGNORECASE), r"\1***"),
        (re.compile(r"(api[_-]?key\s*[:=]\s*)\S+", re.IGNORECASE), r"\1***"),
        (re.compile(r"(authorization\s*[:=]\s*)(?!Bearer\b)\S+", re.IGNORECASE), r"\1***"),
        (re.compile(r"(password\s*[:=]\s*)\S+", re.IGNORECASE), r"\1***"),
        (re.compile(r"(secret\s*[:=]\s*)\S+", re.IGNORECASE), r"\1***"),
        (re.compile(r"(account\s*[:=]\s*)[^,\s]+", re.IGNORECASE), r"\1***"),
        (re.compile(r"(账号(?:\s*[:：=]\s*|\s+))\S+"), r"\1***"),
    ]

    @classmethod
    def _is_sensitive_key(cls, key: str) -> bool:
        """key 是否敏感（支持 snake_case / kebab-case / camelCase 与常见后缀）。"""
        normalized = cls._CAMEL_BOUNDARY.sub(r"\1_\2", str(key or "")).lower().strip().replace("-", "_")
        if not normalized:
            return False
        if normalized in cls._SENSITIVE_KEYS:
            return True
        return normalized.endswith(cls._SENSITIVE_KEY_SUFFIXES)

    @staticmethod
    def _mask_email(value: str) -> str:
        """部分遮蔽邮件地址：保留首2字符和末2字符（含域名末2字符）"""
        at_pos = value.find("@")
        if at_pos > 0:
            full = value
            # 保留整体首2字符和末2字符
            if len(full) > 4:
                return full[:2] + "***" + full[-2:]
            return "***"
        # 非邮件字符串，保留首2末2
        if len(value) > 4:
            return value[:2] + "***" + value[-2:]
        return "***"

    def _scrub_value(self, key: str, value: object) -> object:
        """根据 key 决定如何脱敏 value。

        - 正文/摘录类 key（content / preview / body）：非空值整段遮蔽为 ``[REDACTED]``；
        - 敏感 key（含 access_token / client_secret / phoneValue / id_card 等）：无论值形态一律 ``***``；
        - path 类 key：``local_path`` 一律遮蔽；其余仅在值像本地绝对路径时遮蔽（不误伤 ``/api/...`` 路由）；
        - dict / list / tuple：递归到叶子；
        - 普通字符串：账号类部分遮蔽；其余走 ``scrub_text`` 识别内嵌的 JSON / key=value /
          Bearer / sk- / JWT 凭证与 PII（手机/证件/银行卡）、本地路径
          （如 ``logger.warning("... %s", json.dumps(data))``）。
        """
        try:
            from apps.core.security.scrub import is_log_path_key, is_log_redacted_key, scrub_log_path_value
        except ImportError:  # pragma: no cover - 安全模块始终存在；保底不阻断日志
            return self._scrub_value_fallback(key, value)

        if is_log_redacted_key(key):
            return "[REDACTED]" if value not in (None, "") else value
        if self._is_sensitive_key(key):
            return "***"
        if is_log_path_key(key) and isinstance(value, str):
            return scrub_log_path_value(key, value)
        return self._scrub_value_leaf(key, value)

    def _scrub_value_fallback(self, key: str, value: object) -> object:
        """scrub 模块不可导入时的退路：只遮蔽凭据键，不抛异常打断日志。"""
        if self._is_sensitive_key(key):
            return "***"
        return self._scrub_value_leaf(key, value)

    def _scrub_value_leaf(self, key: str, value: object) -> object:
        if isinstance(value, dict):
            # dict 的 key 不一定是 str（日志参数里常见 int/枚举 key），统一转字符串再查敏感键
            return {k: self._scrub_value(str(k), v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            items = [self._scrub_value(key, item) for item in value]
            return tuple(items) if isinstance(value, tuple) else items
        if isinstance(value, str):
            lower_key = key.lower()
            if lower_key in {"account", "email", "username"}:
                return self._mask_email(value)
            value = self._scrub_embedded_text(value)
            # 检查值本身是否包含敏感 token（sk- 密钥 / JWT 三段式）
            if re.search(r"sk-[A-Za-z0-9]{20,}", value, re.IGNORECASE):
                value = re.sub(r"sk-[A-Za-z0-9]{20,}", "***", value, flags=re.IGNORECASE)
            if self._JWT_PATTERN.search(value):
                value = self._JWT_PATTERN.sub("***", value)
        return value

    @staticmethod
    def _scrub_embedded_text(text: str) -> str:
        """对普通文本值套用 ``scrub_text`` 的 key=value / 带引号形态（延迟 import 避免启动期硬依赖）。"""
        try:
            from apps.core.security.scrub import scrub_text
        except ImportError:  # pragma: no cover - 安全模块始终存在；保底不阻断日志
            return text
        return scrub_text(text)

    def _scrub_message(self, msg: str) -> str:
        for pattern, replacement in self._MSG_PATTERNS:
            msg = pattern.sub(replacement, msg)
        return msg

    def _scrub_rendered(self, msg: str) -> str:
        """对已成形的消息（% 格式化完成后）脱敏：模板规则 + key=value / 带引号形态。"""
        msg = self._scrub_message(msg)
        for pattern, replacement in self._RENDERED_MSG_PATTERNS:
            msg = pattern.sub(replacement, msg)
        # 兜底复用 scrub 的统一规则（camelCase key / 转义 JSON 等长尾形态）
        return self._scrub_embedded_text(msg)

    def _scrub_args(self, args: Any) -> Any:
        """脱敏 record.args：dict 形态按 key 脱敏，tuple 形态逐项按值脱敏。"""
        if isinstance(args, Mapping):
            return {k: self._scrub_value(str(k), v) for k, v in args.items()}
        if isinstance(args, tuple):
            return tuple(self._scrub_value("", v) for v in args)
        return args

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, self._SCRUBBED_ATTR, False):
            return True

        # 先脱敏模板（只跑原规则，避免把 token=%s 这类占位符提前打码）
        record.msg = self._scrub_message(str(record.msg))

        # 脱敏 args：% 格式化发生在 filter 之后，模板干净不代表成品干净。
        # 先按值脱敏参数，再拼出成品过一遍消息规则（token=%s 的 key 在模板里、值在 args 里）。
        record.args = self._scrub_args(record.args)
        if record.args:
            try:
                record.msg = self._scrub_rendered(record.getMessage())
                record.args = None
            except (TypeError, ValueError, KeyError):
                pass
        else:
            record.msg = self._scrub_rendered(str(record.msg))

        # 脱敏异常堆栈与 stack_info（原样经 Formatter 落 console/file）
        if record.exc_info:
            record.exc_text = self._scrub_rendered(logging.Formatter().formatException(record.exc_info))
        elif record.exc_text:
            record.exc_text = self._scrub_rendered(record.exc_text)
        if record.stack_info:
            record.stack_info = self._scrub_rendered(record.stack_info)

        # 脱敏 record 上的额外属性
        for attr in list(vars(record).keys()):
            if attr.startswith("_") or attr in {
                "name",
                "msg",
                "args",
                "levelname",
                "levelno",
                "pathname",
                "filename",
                "module",
                "exc_info",
                "exc_text",
                "stack_info",
                "lineno",
                "funcName",
                "created",
                "msecs",
                "relativeCreated",
                "thread",
                "threadName",
                "processName",
                "process",
                "taskName",
            }:
                continue
            val = getattr(record, attr)
            setattr(record, attr, self._scrub_value(attr, val))

        setattr(record, self._SCRUBBED_ATTR, True)
        return True


class JsonFormatter:
    """JSON 格式化器，用于结构化日志输出"""

    def __init__(self) -> None:
        import json

        self.json = json

    # logging 内置属性，不纳入 extra 收集
    _BUILTIN_ATTRS: ClassVar[frozenset[str]] = frozenset(
        {
            "name",
            "msg",
            "args",
            "created",
            "relativeCreated",
            "exc_info",
            "exc_text",
            "stack_info",
            "lineno",
            "funcName",
            "pathname",
            "filename",
            "module",
            "levelno",
            "levelname",
            "thread",
            "threadName",
            "process",
            "processName",
            "msecs",
            "taskName",
            "message",
            "asctime",
            # RequestContextFilter 注入的追踪字段（已在顶层输出）
            "request_id",
            "trace_id",
            "span_id",
            "task_name",
        }
    )

    def format(self, record: Any) -> str:
        import traceback
        from datetime import UTC, datetime

        log_data: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
            "message": record.getMessage(),
        }

        # 追踪字段
        request_id = getattr(record, "request_id", "")
        if request_id:
            log_data["request_id"] = request_id
        trace_id = getattr(record, "trace_id", "")
        if trace_id:
            log_data["trace_id"] = trace_id
        span_id = getattr(record, "span_id", "")
        if span_id:
            log_data["span_id"] = span_id
        task_name = getattr(record, "task_name", "")
        if task_name:
            log_data["task_name"] = task_name

        # 泛化 extra 字段收集：遍历 record.__dict__ 收集所有非标准属性
        for attr, value in vars(record).items():
            if attr.startswith("_") or attr in self._BUILTIN_ATTRS:
                continue
            if attr not in log_data:
                log_data[attr] = value

        # 添加异常信息（SensitiveDataFilter 写过脱敏后的 exc_text 时优先用它）
        if record.exc_text:
            log_data["exception"] = record.exc_text
        elif record.exc_info:
            log_data["exception"] = "".join(traceback.format_exception(*record.exc_info))

        return self.json.dumps(log_data, ensure_ascii=False)


# 会被测试日志隔离重定向到 file_test 的文件 handler 名
_FILE_HANDLER_NAMES: frozenset[str] = frozenset({"file_api", "file_error", "file_sql"})

#: logs 目录与已落盘日志文件的权限：目录 0700、文件 0600（日志里有请求路径与
#: 脱敏后的账号片段，仅属主可读；不授予 group/other 权限，CodeQL py/overly-permissive-file 通过）。
_LOG_DIR_MODE = 0o700
_LOG_FILE_MODE = 0o600


def _file_handlers_enabled() -> bool:
    """文件 handler 开关：env ``DJANGO_LOG_FILE_HANDLERS``，默认 true（落盘，现状）。

    设为 0/false/no 时不挂任何 file_* handler，日志只走 console→stdout，由容器日志
    驱动（journald / Docker json-file）收走：多副本共写同一 Volume、只读根文件系统、
    无持久盘的一次性任务都需要这种形态。
    """
    raw = (os.environ.get("DJANGO_LOG_FILE_HANDLERS", "true") or "true").lower().strip()
    return raw not in ("0", "false", "no")


def _prepare_log_dir(log_dir: str) -> None:
    """建 logs 目录并收紧权限（目录 0700 + 已存在的日志文件 0600）。

    ``os.makedirs(mode=...)`` 只作用于新建的那一层且会被 umask 削，故建完再显式
    chmod 一次（已存在的目录、已落盘的 api.log/error.log 及轮转件同样收一遍）。
    chmod 失败只可能是只读挂载、卷属主不是当前用户（非 root 容器常见）：日志照写，
    不因为权限收不紧把启动搞崩。
    """
    os.makedirs(log_dir, mode=_LOG_DIR_MODE, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(log_dir, _LOG_DIR_MODE)
    try:
        entries = list(os.scandir(log_dir))
    except OSError:
        return
    for entry in entries:
        if not entry.is_file():
            continue
        with contextlib.suppress(OSError):
            os.chmod(entry.path, _LOG_FILE_MODE)


def get_logging_config(base_dir: Any, debug: bool = True) -> dict[str, Any]:
    """
    获取日志配置

    从统一配置管理系统获取日志配置参数

    Docker 环境特性：
    - 优先输出到 stdout（Docker 日志收集）
    - 使用 JSON 格式便于日志聚合
    - 同时保留文件日志到 Volume

    Args:
        base_dir: 项目根目录
        debug: 是否为调试模式

    Returns:
        Django LOGGING 配置字典
    """
    is_docker = _is_docker_environment()
    log_dir = os.path.join(base_dir, "logs")
    file_handlers_enabled = _file_handlers_enabled()
    if file_handlers_enabled:
        _prepare_log_dir(log_dir)

    # 从配置系统获取日志参数
    file_max_size = _safe_get_config("logging.file_max_size", 10 * 1024 * 1024)  # 10MB
    api_backup_count = _safe_get_config("logging.api_backup_count", 5)
    error_backup_count = _safe_get_config("logging.error_backup_count", 10)
    sql_backup_count = _safe_get_config("logging.sql_backup_count", 3)

    # 获取日志级别配置
    console_level = _safe_get_config("logging.console_level", "DEBUG" if debug else "INFO")
    file_level = _safe_get_config("logging.file_level", "INFO")
    error_level = _safe_get_config("logging.error_level", "ERROR")
    django_level = _safe_get_config("logging.django_level", "INFO")
    request_level = _safe_get_config("logging.request_level", "WARNING")
    apps_level = _safe_get_config("logging.apps_level", "DEBUG" if debug else "INFO")
    root_level = _safe_get_config("logging.root_level", "WARNING")

    # Docker 环境使用 JSON 格式，便于日志聚合
    console_formatter = "json" if is_docker and not debug else "simple"

    config: dict[str, Any] = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "verbose": {
                "()": "apps.core.infrastructure.logging.VerboseFormatter",
                "format": "[{asctime}] {levelname} [{request_id}] {name} {module}.{funcName}:{lineno} - {message}",
                "style": "{",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
            "simple": {
                "format": "[{asctime}] {levelname} - {message}",
                "style": "{",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
            "json": {
                "()": "apps.core.infrastructure.logging.JsonFormatter",
            },
            "docker": {
                # Docker 友好格式：包含时间戳、级别、模块信息
                "format": "{asctime} | {levelname:8} | {name} | {message}",
                "style": "{",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
        },
        "filters": {
            "require_debug_true": {
                "()": "django.utils.log.RequireDebugTrue",
            },
            "require_debug_false": {
                "()": "django.utils.log.RequireDebugFalse",
            },
            "request_context": {
                "()": "apps.core.infrastructure.logging.RequestContextFilter",
            },
            "sensitive_data": {
                "()": "apps.core.infrastructure.logging.SensitiveDataFilter",
            },
            # django-q monitor 的失败日志会把整段 result(traceback) 当消息打一遍，
            # 叠加本项目 logger 的 exception 栈=同一份堆栈吐两遍。这里压成单行摘要。
            "task_result": {
                "()": "apps.core.infrastructure.task_result_logging.TaskResultLogFilter",
            },
        },
        "handlers": {
            # 控制台输出（Docker 环境下输出到 stdout）
            "console": {
                "level": console_level,
                "class": "logging.StreamHandler",
                "stream": sys.stdout,  # 明确指定 stdout
                "formatter": console_formatter,
                "filters": ["request_context", "sensitive_data", "task_result"],
            },
            # 错误输出到 stderr（Docker 环境下便于区分）
            "console_error": {
                "level": "ERROR",
                "class": "logging.StreamHandler",
                "stream": sys.stderr,  # 错误输出到 stderr
                "formatter": console_formatter,
                "filters": ["request_context", "sensitive_data", "task_result"],
            },
            "file_api": {
                "level": file_level,
                "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
                "filename": os.path.join(log_dir, "api.log"),
                "maxBytes": file_max_size,
                "backupCount": api_backup_count,
                "formatter": "verbose",
                "encoding": "utf-8",
                "filters": ["request_context", "sensitive_data"],
            },
            "file_error": {
                "level": error_level,
                "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
                "filename": os.path.join(log_dir, "error.log"),
                "maxBytes": file_max_size,
                "backupCount": error_backup_count,
                "formatter": "verbose",
                "encoding": "utf-8",
                # 落盘保留完整 traceback（事后排查要栈），只给终端降噪
                "filters": ["request_context", "sensitive_data"],
            },
            "file_sql": {
                "level": "DEBUG",
                "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
                "filename": os.path.join(log_dir, "sql.log"),
                "maxBytes": file_max_size,
                "backupCount": sql_backup_count,
                "formatter": "simple",
                "encoding": "utf-8",
                "filters": ["require_debug_true", "request_context", "sensitive_data"],
            },
        },
        "loggers": {
            # propagate=False：handlers 与 root 完全相同，若再向 root 传播，
            # django.server / django.template / django.security 等无独立配置的
            # 子 logger 会在相同 handler 组上双写（console/错误日志各输出两次）。
            # django.request / django.db.backends 已有独立配置且 propagate=False，不受影响。
            "django": {
                "handlers": ["console", "console_error", "file_error"],
                "level": django_level,
                "propagate": False,
            },
            "django.request": {
                "handlers": ["console", "console_error", "file_error"],
                "level": request_level,
                "propagate": False,
            },
            "django.db.backends": {
                "handlers": ["file_sql"] if debug else [],
                "level": "DEBUG" if debug else "INFO",
                "propagate": False,
            },
            "api": {
                "handlers": ["console", "console_error", "file_api", "file_error"],
                "level": apps_level,
                "propagate": False,
            },
            "apps": {
                "handlers": ["console", "console_error", "file_api", "file_error"],
                "level": apps_level,
                "propagate": False,
            },
            "plugins": {
                "handlers": ["console", "console_error", "file_api", "file_error"],
                "level": apps_level,
                "propagate": False,
            },
            "apps.core.llm": {
                "handlers": ["console", "console_error", "file_api", "file_error"],
                "level": "INFO",
                "propagate": False,
            },
            "RapidOCR": {
                "handlers": ["console", "console_error", "file_api", "file_error"],
                "level": "WARNING",
                "propagate": False,
            },
            "rapidocr": {
                "handlers": ["console", "console_error", "file_api", "file_error"],
                "level": "WARNING",
                "propagate": False,
            },
            "onnxruntime": {
                "handlers": ["console", "console_error", "file_api", "file_error"],
                "level": "WARNING",
                "propagate": False,
            },
            # 共享 MCP 进程的工具调用耗时日志(每次调用一行 INFO,>30s 升
            # WARNING)。单独配置而非走 root:root 级别是 WARNING,不配这里
            # 的话 mcp_server.* 的 INFO 会被整层吞掉。该 logger 只在
            # ``python -m mcp_server`` 进程里有流量,Django 后端进程里是
            # 休眠条目,零开销;console → stderr → 共享 MCP 日志文件。
            "mcp_server": {
                "handlers": ["console", "console_error", "file_error"],
                "level": _safe_get_config("logging.mcp_level", "INFO"),
                "propagate": False,
            },
            # Gunicorn 日志（Docker 生产环境）
            "gunicorn.error": {
                "handlers": ["console", "console_error"],
                "level": "INFO",
                "propagate": False,
            },
            "gunicorn.access": {
                "handlers": ["console"],
                "level": "INFO",
                "propagate": False,
            },
        },
        "root": {
            "handlers": ["console", "console_error", "file_error"],
            "level": root_level,
        },
    }

    if _is_test_run():
        # 测试运行：所有文件日志收进 logs/test.log 单文件，不碰 api.log / error.log /
        # sql.log。理由见 _is_test_run()。这里只改「写到哪个文件」，级别与格式照旧，
        # 用例里想看哪条就给哪条——真错误从此在 error.log 里独占一份干净样本。
        config["handlers"]["file_test"] = {
            "level": file_level,
            "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
            "filename": os.path.join(log_dir, "test.log"),
            "maxBytes": file_max_size,
            "backupCount": 3,
            "formatter": "verbose",
            "encoding": "utf-8",
            "filters": ["request_context", "sensitive_data"],
        }
        for logger_config in (*config["loggers"].values(), config["root"]):
            mapped: list[str] = []
            for name in logger_config["handlers"]:
                target = "file_test" if name in _FILE_HANDLER_NAMES else name
                if target not in mapped:
                    mapped.append(target)
            logger_config["handlers"] = mapped
        # SQL 日志在测试里是噪声（每个用例几百条），不接任何文件 handler
        config["loggers"]["django.db.backends"]["handlers"] = []

    if not file_handlers_enabled:
        # 关掉时连 handler 定义一起摘掉：dictConfig 会把已定义的 handler 全部实例化，
        # 留着定义就等于仍然打开 api.log/error.log（FileHandler 一实例化就建文件）。
        file_handler_names = _FILE_HANDLER_NAMES | {"file_test"}
        for name in file_handler_names:
            config["handlers"].pop(name, None)
        for logger_config in (*config["loggers"].values(), config["root"]):
            logger_config["handlers"] = [name for name in logger_config["handlers"] if name not in file_handler_names]

    # 本机 stdout 与 stderr 是同一个终端，双挂 = 每条 ERROR 打两遍（2026-12-04 误判事故）；
    # Docker 下 stderr 分离是有意的，故仅在 is_docker 时挂。
    # 统一在收尾处摘掉，上面的 logger 条目因此可以照旧列出完整 handler 组；
    # console_error 的 handler 定义保留（部署侧仍按名字解析），每条 ERROR 仍由
    # file_error 落一次 error.log，本机不丢信息。
    if not is_docker:
        for logger_config in (*config["loggers"].values(), config["root"]):
            logger_config["handlers"] = [name for name in logger_config["handlers"] if name != "console_error"]

    return config
