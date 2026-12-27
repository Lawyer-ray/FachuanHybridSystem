"""MCP REST 请求路径总闸门与 path 参数白名单（B-INJ-01）。

为什么需要两层保护：

1. ``FachuanClient`` 把工具拼出的 ``path`` 交给 httpx；httpx 合并 URL 时会归一化
   ``.`` / ``..`` 路径段。只要工具把外部可控字符串直接插进 path，模型（或被提示
   注入的会话）就能借 LOW/MEDIUM 工具名命中任意上游 REST 路由，绕过工具级审批。
2. 因此所有 ``FachuanClient`` 公共请求入口先过 :func:`validate_request_path`：
   只放行以 ``/`` 开头的站内相对路径，拒绝 ``.``/``..`` 段、查询串/片段、``//``、
   百分号编码、空白/控制字符与反斜杠；需要 query 的调用必须走 ``params=``。
3. 逐工具的字符串/整数 path 参数再经 :func:`require_uuid` / :func:`require_matching`
   / :func:`require_choice` / :func:`require_positive_int` 收敛形态后再拼 URL。

所有校验错误统一抛 ``ValueError``：``mcp_server.server._t`` 会把它翻译为
``FachuanApiError``（``ToolError`` 子类），模型能收到明确的参数错误提示。
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Collection
from typing import Any

#: 严格 UUID 形态（后端 UUIDField 主键/任务 ID）。
UUID_PATTERN = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")

#: Django-Q 任务 ID（``async_task`` 返回的 32 位十六进制摘要）。
Q_TASK_ID_PATTERN = re.compile(r"^[0-9a-fA-F]{32}$")

#: 异步任务轮询令牌：新契约的记录数字 ID、UUID 或兼容存量 Django-Q 的 32 位十六进制 ID。
TASK_ID_PATTERN = re.compile(r"^(?:[0-9]{1,20}|[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})$")

#: 纯数字 ID（后端 Ninja 路由形参为 int 的路径段）。
NUMERIC_ID_PATTERN = re.compile(r"^[0-9]{1,20}$")

#: 替换词 key（中文占位符 + 字母/数字/下划线/连字符）。
PLACEHOLDER_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff]{1,100}$")

#: 系统配置 key（如 FEISHU_APP_ID）。
CONFIG_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")

#: LLM 会话 ID（ConversationService 生成 session_xxx，也接受调用方自定义的安全 token）。
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")

#: 企业数据 ID（企业/人员标识，来自 provider 的 keyNo/creditCode/id）。
ENTERPRISE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{1,128}$")

#: 归档清单项编码（nl_1 / lt_6 / cr_1 等）。
ARCHIVE_ITEM_CODE_PATTERN = re.compile(r"^[a-z]{2}_[0-9]{1,2}$")


def validate_request_path(path: str) -> str:
    """校验 REST 路径是站内单一路由；不合法的路径在发请求前直接拒绝。

    注意：这里**不**返回归一化后的路径，而是要求调用方本来就传合法路径——任何
    需要被 httpx 折叠的路径都说明上游拼接有问题，应当报错而不是静默放行。
    """
    if not isinstance(path, str) or not path:
        raise ValueError("非法请求路径：路径必须是非空字符串")
    if not path.startswith("/"):
        raise ValueError("非法请求路径：必须以 / 开头")
    if "//" in path:
        raise ValueError("非法请求路径：不允许 //")
    if "?" in path or "#" in path:
        raise ValueError("非法请求路径：不允许查询串或片段，查询参数请用 params=")
    if "\\" in path:
        raise ValueError("非法请求路径：不允许反斜杠")
    if "%" in path:
        raise ValueError("非法请求路径：不允许百分号编码")
    for char in path:
        if char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F:
            raise ValueError("非法请求路径：不允许空白或控制字符")
    for segment in path.split("/")[1:]:
        if segment in {".", ".."}:
            raise ValueError("非法请求路径：不允许 . 或 .. 路径段")
    return path


def require_uuid(value: str, label: str) -> str:
    """校验 ``value`` 是严格 UUID 形态，否则抛 ``ValueError``。"""
    if not isinstance(value, str) or not UUID_PATTERN.fullmatch(value):
        raise ValueError(f"{label} 必须是 UUID 格式，收到：{value!r}")
    return value


def require_matching(value: str, label: str, pattern: re.Pattern[str], hint: str) -> str:
    """校验 ``value`` 全匹配白名单正则，否则抛 ``ValueError``。"""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"{label} 格式不合法（{hint}），收到：{value!r}")
    return value


def require_choice(value: str, label: str, allowed: Collection[str]) -> str:
    """校验 ``value`` 属于固定枚举集合，否则抛 ``ValueError``。"""
    if not isinstance(value, str) or value not in allowed:
        options = " / ".join(sorted(allowed))
        raise ValueError(f"{label} 只能是 {options} 之一，收到：{value!r}")
    return value


def require_positive_int(value: Any, label: str) -> int:
    """校验 ``value`` 是正整数（拒绝 bool/字符串/0/负数），否则抛 ``ValueError``。"""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} 必须是正整数，收到：{value!r}")
    return value


def require_safe_path(
    value: str,
    label: str,
    *,
    require_absolute: bool = False,
    allowed_roots: Collection[str] | None = None,
) -> str:
    """MCP 路径参数的纵深校验（B-INJ-14 / 安全专项 R2-08）：拒穿越 / 网络路径 / 盘符 / URL scheme / `~`。

    后端 REST 已有各自的 MEDIA_ROOT / 浏览根 / 管理员校验，这里是 MCP 侧的
    早期纵深：工具参数由模型生成（可能被提示注入），在发请求前先把明显恶意
    的路径形态拒掉，给出明确的参数错误而不是依赖上游。

    拒绝形态：
    - 空值 / 非字符串；
    - 含 NUL 或其他控制字符（换行/制表符）；
    - 反斜杠路径（统一要 POSIX 风格，避免 Windows 风格绕过）；
    - 任一路径段为 `..` 或孤立的 `.`（不接受需要归一化才安全的路径）；
    - 重复斜杠 `//`（含 `//server` UNC 与 `smb://`）；
    - URL scheme（`file:` / `http:` / `smb:` 等）与 Windows 盘符（`C:` / `C:/`）；
    - `~` / `~/...` 用户目录前缀；
    - ``require_absolute=True`` 时要求以 ``/`` 开头（`source_path` / `target_dir` /
      `folder_path` 这类后端只认绝对路径的参数）；
    - 给定 ``allowed_roots`` 时对 POSIX 绝对路径做 ``normpath`` 归一后必须落在
      任一允许根内（前后缀按路径分隔符判定，防止 ``/media`` 匹配 ``/media2``）。
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} 不能为空")
    raw = value.strip()
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError(f"{label} 不能包含控制字符")
    if "\\" in raw:
        raise ValueError(f"{label} 必须使用正斜杠路径，收到：{raw!r}")
    if _WINDOWS_DRIVE_RE.match(raw):
        raise ValueError(f"{label} 不支持 Windows 盘符路径：{raw!r}")
    if _URL_SCHEME_RE.match(raw):
        raise ValueError(f"{label} 不支持 URL scheme 路径：{raw!r}")
    if raw.startswith("~"):
        raise ValueError(f"{label} 不支持用户目录前缀（~）：{raw!r}")
    if raw.startswith("//") or "//" in raw:
        raise ValueError(f"{label} 不支持网络路径或空路径段：{raw!r}")
    segments = raw.split("/")
    if any(segment == ".." for segment in segments):
        raise ValueError(f"{label} 不允许路径穿越（..）：{raw!r}")
    if any(segment == "." for segment in segments):
        raise ValueError(f"{label} 不允许 . 路径段：{raw!r}")
    if require_absolute and not raw.startswith("/"):
        raise ValueError(f"{label} 必须为绝对路径：{raw!r}")
    normalized = posixpath.normpath(raw)
    if normalized == ".":
        normalized = "/"
    if allowed_roots is not None:
        if not normalized.startswith("/"):
            raise ValueError(f"{label} 必须为绝对路径后才能按允许目录收敛：{raw!r}")
        roots = [posixpath.normpath(str(root).strip()) for root in allowed_roots if str(root).strip()]
        if not any(_path_within_root(normalized, root) for root in roots):
            raise ValueError(f"{label} 不在允许访问的目录内：{raw!r}")
    return normalized


#: Windows 盘符（`C:` / `C:/foo` / `C:foo`）；裸 `C:` 不是合法站内路径。
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")

#: URL scheme（`file:` / `http:` / `https:` / `smb:` / `javascript:` 等）。
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")


def _path_within_root(path: str, root: str) -> bool:
    """``path`` 是否等于 ``root`` 或位于其下（按路径分隔符比较，防 /media 前缀误匹配）。"""
    if root == "/":
        return path.startswith("/")
    root = root.rstrip("/")
    return path == root or path.startswith(root + "/")
