"""HTTP 客户端 - 封装 httpx，自动处理 JWT 认证和 token 刷新"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from . import config
from .approval_context import TOOL_APPROVAL_HEADER, TOOL_ORIGIN_HEADER, current_tool_approved, in_tool_call
from .cancellation import ToolCancelled, should_abort
from .config import http_transport_enabled
from .identity import SESSION_HEADER, passthrough_authorization, validated_session_id
from .path_guard import validate_request_path

logger = logging.getLogger(__name__)

#: 下载大小闸门（字节）。默认 15KB：宿主 pi 对工具输出按 20480 **字节**
#: 拦腰截断(2026-10-25 实测定案,见 fetch_url._BYTE_BUDGET)——base64 膨胀
#: 4/3 倍后,15KB 原始字节 ≈ 20KB 字符,已是完整送达模型的上限;再大就是
#: 「闸门放行 + pi 截断 = 模型收到损坏 base64」的静默腐败区间(旧默认 1MB
#: 只防挤爆上下文,没防截断腐败)。env 覆盖单位是 MB(可传小数)。
_MAX_MB = float(os.environ.get("FACHUAN_MCP_MAX_DOWNLOAD_MB", "0.0143") or "0.0143")
MAX_DOWNLOAD_BYTES = max(int(_MAX_MB * 1024 * 1024), 1024)

#: 巨型列表告警阈值：超过该条数的 list 响应记 warning（只告警不截断，
#: 见 ``_warn_bulk``）。300 是「模型一次能消化的列表规模」的经验上限。
_BULK_LIST_WARN_THRESHOLD = 300


def filename_of(resp: httpx.Response) -> str:
    """从 Content-Disposition 解析文件名（闸门报错用），解析不出返回空串。"""
    disposition = resp.headers.get("content-disposition", "")
    m = re.search(r"filename\*=UTF-8''([^;]+)", disposition)
    if m:
        from urllib.parse import unquote

        return unquote(m.group(1))
    m2 = re.search(r'filename="?([^";]+)"?', disposition)
    return m2.group(1).strip() if m2 else ""


class FachuanApiError(ToolError):
    """上游 REST 调用失败（非 2xx 或不可达）。

    继承 ``ToolError``：MCP 规范里「预期内的业务失败」应以
    ``is_error=True`` + **完整错误详情**回传给模型（HTTP 状态码、后端
    ``detail`` 字段级校验错误），模型据此自纠重试。此前抛裸
    ``RuntimeError``，SDK 会包成 ``UnexpectedToolError``——客户端只能看到
    ``"Error executing tool <name>"``，一行细节都不出网，模型无法自纠。
    ``agent_attachments._classify_http_error`` 按 ``"HTTP <status>:"`` 消息
    前缀分类，本类保持该消息格式不变。
    """


class FachuanTransportError(FachuanApiError):
    """暂时性传输故障（超时 / 断连 / 连接被拒）。

    与上游明确拒绝（4xx/5xx 响应）区分开：这类故障**没有证据表明请求
    未生效**，GET 重试是安全的；类型本身即「可重试」标记，调用方用
    isinstance 判定，不要解析错误文案。
    """


_MAX_OBTAIN_RETRIES = 3
_RETRY_BACKOFF = (1.0, 3.0, 5.0)


def _with_session_header(headers: dict[str, str]) -> dict[str, str]:
    """把当前 agent 会话标识透传给 REST（写端点据此识别「agent 在多栏里直接写」）。

    来源是 MCP 入站的 ``X-Fachuan-Session``，但只读 **已由
    ``identity.verified_session_id()`` 校验过归属**的值（``identity.validated_session_id``，R2-07）。
    未经校验的原始头一律按无会话处理、不带头：否则绕过 cancel/approval 闸门的链路
    会把伪造会话头直接透传给 REST。

    B-INJ-10：工具调用经过人工审批时再附带 ``x-fachuan-tool-approved: 1``，
    REST 的持久化记忆/笔记写入口据此决定「审批通过即确认（active）」还是
    「未确认先 pending（不进 system prompt）」。该头只由本进程在审批闸门批准后
    置位，模型无法通过工具参数伪造。
    """
    session_id = validated_session_id()
    if session_id:
        headers[SESSION_HEADER] = session_id
        if current_tool_approved():
            headers[TOOL_APPROVAL_HEADER] = "1"
    # B-INJ-10：MCP tools/call 来源标记。即使没有会话头（stdio / 后台任务），
    # REST 也要能区分「agent 工具写入」与「律师页面手动保存」——前者未经
    # 人工审批必须落 pending，不能静默进后续会话的 system prompt。
    if in_tool_call():
        headers[TOOL_ORIGIN_HEADER] = "1"
    return headers


def abort_if_cancelled(method: str, path: str) -> None:
    """协作式取消检查点（用户点「停止这个工具」）。

    放在 ``get`` / ``post`` 入口是刻意的：550 个 sync 工具都经过这两个门，这是
    它们**唯一**的通用退出口（sync 工具跑在 ``to_thread`` 里，线程停不下来，只能
    工具自己退）。``should_abort()`` 是纯内存的 ContextVar 读，不取消时这里就是
    一次读——行为逐字不变。

    单次上游请求**收不回**：已经发出去的请求会跑完（最多等它自己超时），取消只
    在两次请求之间生效（见 ``mcp_server/cancellation.py`` 的模块 docstring）。
    """
    if should_abort():
        raise ToolCancelled(f"已按用户要求取消：{method} {path} 未发出（工具提前结束，不必原样重试）")


class FachuanClient:
    def __init__(self) -> None:
        self._access_token: str = ""
        self._refresh_token: str = ""
        self._expires_at: float = 0.0
        self._lock = threading.Lock()
        # trust_env=False: 绕过系统代理，直连后端（避免 macOS 代理工具对 localhost 返回 502）
        # 显式连接池：httpx 默认 max_connections=100 / keepalive=20，并发 MCP 工具下易频繁建连
        self._http = httpx.Client(
            base_url=config.BASE_URL,
            timeout=60,
            trust_env=False,
            limits=httpx.Limits(max_connections=256, max_keepalive_connections=128),
        )

    def _obtain_token(self) -> None:
        last_exc: Exception | None = None
        for attempt in range(_MAX_OBTAIN_RETRIES):
            try:
                resp = self._http.post(
                    "/token/pair",
                    json={"username": config.USERNAME, "password": config.PASSWORD},
                )
                resp.raise_for_status()
                data = resp.json()
                self._access_token = data["access"]
                self._refresh_token = data["refresh"]
                self._expires_at = time.time() + 270  # 提前 30s 刷新
                return
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                status = exc.response.status_code
                if status < 500:
                    raise  # 4xx 客户端错误直接抛
                logger.warning("token/pair 返回 %d，第 %d 次重试", status, attempt + 1)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                logger.warning("token/pair 连接失败: %s，第 %d 次重试", exc, attempt + 1)
            if attempt < _MAX_OBTAIN_RETRIES - 1:
                time.sleep(_RETRY_BACKOFF[attempt])
        raise last_exc  # type: ignore[misc]

    def _refresh(self) -> None:
        """用 refresh token 换新的 access token。

        S12-01（2026-11-23 二轮审计）：服务端开了 ``ROTATE_REFRESH_TOKENS`` +
        ``BLACKLIST_AFTER_ROTATION``（`apiSystem/settings.py:413-415`），响应里会带回
        **新的 refresh token 且旧的立刻作废**。原实现只取 ``access`` 就丢掉新 refresh，
        于是下一次刷新必然 401，被 ``except Exception`` 吞掉后回落「重新登录」——
        表现为每隔几分钟就无谓重登一次（并把这行日志埋进噪音里）。
        """
        try:
            resp = self._http.post("/token/refresh", json={"refresh": self._refresh_token})
            resp.raise_for_status()
            payload = resp.json()
            self._access_token = payload["access"]
            rotated = payload.get("refresh")
            if rotated:
                self._refresh_token = rotated
            self._expires_at = time.time() + 270
        except Exception:
            logger.warning("refresh token 刷新失败，回落重新登录（若持续发生，检查 refresh 轮换是否被丢弃）")
            self._obtain_token()

    def _ensure_token(self) -> None:
        with self._lock:
            if not self._access_token:
                self._obtain_token()
            elif time.time() >= self._expires_at:
                self._refresh()

    def _headers(self) -> dict[str, str]:
        # agent 场景（streamable-http）：只能透传请求头里「当前律师」的
        # Authorization——工具即以该律师身份调上游，归属过滤、权限、审计
        # 与本人登录一致。
        #
        # 安全红线（2026-10-28 审计实测）：HTTP 模式下**绝不**回退到
        # config.USERNAME/PASSWORD 换来的服务账号（超管）。早期无条件回退，
        # 导致无凭证的本机任意进程都能以超管身份读全所数据（已实测复现）。
        # HTTP 模式由 RequestAuthMiddleware 先拦住无 Bearer 的请求；即便抢到
        # 这里（如 REQUEST_AUTH 被显式关闭调优），也直接报错而不是悄悄升权。
        passthrough = passthrough_authorization()
        if passthrough:
            return _with_session_header({"Authorization": passthrough})
        if http_transport_enabled():
            raise FachuanApiError(
                "共享 MCP 未收到调用方身份：HTTP 模式禁止回退到服务账号（超管）。"
                "请确保请求携带 Authorization: Bearer <律师 token>。"
            )
        # stdio 模式（每 pi 一进程，手工/脚本场景）：用服务账号。
        # 鉴权失败也必须翻成 FachuanApiError/FachuanTransportError，否则 SDK
        # 会包成 UnexpectedToolError，模型只见 "Error executing tool"。
        try:
            self._ensure_token()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            try:
                detail: Any = exc.response.json()
            except ValueError:
                detail = exc.response.text
            raise FachuanApiError(f"HTTP {status}: {detail}") from exc
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise FachuanTransportError(
                f"认证服务不可达: POST /token/pair（{type(exc).__name__}）。"
                "请稍后重试；若持续失败请告知用户联系管理员。"
            ) from exc
        except (KeyError, ValueError) as exc:
            raise FachuanApiError(f"认证响应格式异常: {exc}") from exc
        return _with_session_header({"Authorization": f"Bearer {self._access_token}"})

    def _guard_transport(
        self, send: Callable[[], httpx.Response], method: str, path: str, *, timeout: float = 60.0
    ) -> httpx.Response:
        """执行请求，把 httpx 传输层异常翻译成模型可读的 FachuanApiError。

        超时/断连若直接冒泡，SDK 会包成 UnexpectedToolError——模型只看到
        "Error executing tool X"，不知道是暂时性故障、能不能重试。这里统一
        给出「可重试」的明确指引。
        """
        try:
            return send()
        except httpx.TimeoutException as exc:
            raise FachuanTransportError(
                f"上游超时（{timeout:.0f}s）: {method} {path}（{type(exc).__name__}）。"
                "暂时性故障可原样重试一次；若反复超时，请缩小请求范围或告知用户稍后再试。"
            ) from exc
        except httpx.TransportError as exc:
            raise FachuanTransportError(
                f"服务端不可达: {method} {path}（{type(exc).__name__}）。请稍后重试；若持续失败请告知用户联系管理员。"
            ) from exc

    def get(self, path: str, **kwargs: Any) -> Any:
        path = validate_request_path(path)
        abort_if_cancelled("GET", path)
        headers = self._headers()
        # GET 幂等：传输故障 / 502/503/504 自动重试一次（0.5s 退避）。只重试
        # 一次以免放大雪崩；非幂等方法（post/put/...）不自动重试。
        for attempt in (1, 2):
            if attempt == 2:
                # 退避那 0.5s 里用户可能点了「停止」：第二次尝试前再过一次检查点。
                abort_if_cancelled("GET", path)
            try:
                resp = self._guard_transport(lambda: self._http.get(path, headers=headers, **kwargs), "GET", path)
            except FachuanTransportError:
                if attempt == 1:
                    time.sleep(0.5)
                    continue
                raise
            if resp.status_code in (502, 503, 504) and attempt == 1:
                time.sleep(0.5)
                continue
            break
        return self._warn_bulk(self._handle(resp), path)

    def post(self, path: str, **kwargs: Any) -> Any:
        path = validate_request_path(path)
        abort_if_cancelled("POST", path)
        resp = self._guard_transport(lambda: self._http.post(path, headers=self._headers(), **kwargs), "POST", path)
        return self._warn_bulk(self._handle(resp), path)

    def put(self, path: str, **kwargs: Any) -> Any:
        path = validate_request_path(path)
        abort_if_cancelled("PUT", path)
        resp = self._guard_transport(lambda: self._http.put(path, headers=self._headers(), **kwargs), "PUT", path)
        return self._warn_bulk(self._handle(resp), path)

    def delete(self, path: str, **kwargs: Any) -> Any:
        path = validate_request_path(path)
        abort_if_cancelled("DELETE", path)
        if "json" in kwargs or "data" in kwargs or "content" in kwargs:
            # httpx.Client.delete() 没有请求体参数（0.29 只收 params/headers 等），
            # 需要 DELETE + JSON body 的端点（如按分类批量删除材料）只能走通用 request()。
            resp = self._guard_transport(
                lambda: self._http.request("DELETE", path, headers=self._headers(), **kwargs), "DELETE", path
            )
        else:
            resp = self._guard_transport(
                lambda: self._http.delete(path, headers=self._headers(), **kwargs), "DELETE", path
            )
        return self._handle(resp)

    def patch(self, path: str, **kwargs: Any) -> Any:
        path = validate_request_path(path)
        abort_if_cancelled("PATCH", path)
        resp = self._guard_transport(lambda: self._http.patch(path, headers=self._headers(), **kwargs), "PATCH", path)
        return self._warn_bulk(self._handle(resp), path)

    def upload(
        self,
        path: str,
        files: Mapping[str, tuple[str, bytes, str]] | list[tuple[str, tuple[str, bytes, str]]],
        data: dict[str, Any] | None = None,
    ) -> Any:
        """multipart/form-data 上传,返回 JSON(与 get/post 同走 _handle)。

        files 两种形态:``{field: (filename, content, content_type)}`` 单值
        dict,或同字段多文件的 ``[(field, (filename, content, type)), ...]``
        列表(httpx 原生都接受)。
        """
        path = validate_request_path(path)
        abort_if_cancelled("POST", path)
        resp = self._guard_transport(
            lambda: self._http.post(path, headers=self._headers(), files=files, data=data or {}),
            "POST",
            path,
        )
        return self._handle(resp)

    def download(self, path: str, *, method: str = "GET", **kwargs: Any) -> tuple[bytes, str, str]:
        """下载二进制内容，返回 (content_bytes, filename, content_type)。

        method: 默认 GET；生成类下载端点（诉讼文书 / 保全材料 / 授权材料等）
        是 POST，传 ``method="POST"``（可携带 ``json=`` 等请求体）。历史上
        这里写死 ``self._http.get(...)``，而 httpx 的 ``.get()`` 既不接受
        ``method`` 也不接受 ``json``——9 个传 ``method="POST"`` 的工具一调用
        就 TypeError，工具面静默全废（契约测试只校验意图，不校验这层）。

        大小闸门：超过 ``MAX_DOWNLOAD_BYTES``（默认 ~15KB，env
        ``FACHUAN_MCP_MAX_DOWNLOAD_MB`` 可调）直接报错。下载工具会把内容
        base64 塞进工具返回——宿主 pi 按约 20KB 字节截断工具输出,超限
        文件送达的是拦腰截断的损坏 base64;闸门在截断线**之前**拦下,
        给模型可执行的替代方案而不是腐败数据（列表投影防「条数多」，
        这里防「单件大」，是同一原则的两半）。
        """
        path = validate_request_path(path)
        abort_if_cancelled(method.upper(), path)
        resp = self._guard_transport(
            lambda: self._http.request(method.upper(), path, headers=self._headers(), **kwargs),
            method.upper(),
            path,
        )
        if not resp.is_success:
            # 复用 _handle 的错误分支：429 的 Retry-After 指引不能被降级成普通 HTTP 429
            self._handle(resp)
        if len(resp.content) > MAX_DOWNLOAD_BYTES:
            raise FachuanApiError(
                f"文件过大: {filename_of(resp) or path} 约 {len(resp.content) / 1024:.0f}KB，"
                f"超过 {MAX_DOWNLOAD_BYTES / 1024:.0f}KB 上限（宿主对工具输出有约 20KB 截断线，"
                "再大送达的就是损坏的 base64）。"
                "替代方案：①请用户在前端页面直接下载该文件；②如需读取内容，"
                "改用文本提取类工具（extract-text）只取正文。"
            )
        content_type = resp.headers.get("content-type", "application/octet-stream")
        disposition = resp.headers.get("content-disposition", "")
        filename = "download"
        if disposition:
            # 尝试解析 filename*=UTF-8''... 或 filename="..."
            m = re.search(r"filename\*=UTF-8''([^;]+)", disposition)
            if m:
                from urllib.parse import unquote

                filename = unquote(m.group(1))
            else:
                m2 = re.search(r'filename="?([^";]+)"?', disposition)
                if m2:
                    filename = m2.group(1).strip()
        return resp.content, filename, content_type

    @staticmethod
    def _warn_bulk(data: Any, path: str) -> Any:
        """巨型列表可见性护栏（2026-10-25 审计）。

        REST 端点的默认 limit 是**面向前端**设计的（clients 默认 1000、
        inbox 默认 500——前端表格做客户端分页没问题），但经 MCP 直达模型
        上下文就是几百 KB 的炸弹。这里**只告警不截断**（截断会让模型误以为
        看到了全量），把「哪个工具在灌无界列表」暴露到日志，提示维护者
        给工具加 limit 参数转发。
        """
        if isinstance(data, list) and len(data) > _BULK_LIST_WARN_THRESHOLD:
            logger.warning(
                "响应列表过大 path=%s items=%d——工具未做分页,模型上下文可能被挤爆;"
                "请给对应 MCP 工具加 limit 参数转发到 REST（客户端分页类端点尤其如此）",
                path,
                len(data),
            )
        return data

    @staticmethod
    def _handle(resp: httpx.Response) -> Any:
        if resp.status_code == 429:
            # REST 层限流专门回传 Retry-After 头(handlers.py 的
            # handle_rate_limit_exception),此前与普通错误混报会把它丢掉——
            # 模型不知道这是限流、等多久、立即重试只会继续 429。
            retry_after = resp.headers.get("retry-after", "")
            if retry_after.isdigit():
                wait_hint = f"建议等待 {retry_after} 秒后再试"
            else:
                wait_hint = "响应未说明等待时长,建议 30-60 秒后再试"
            try:
                where = f"{resp.request.method} {resp.request.url.path}"
            except RuntimeError:  # pragma: no cover - 未绑定请求的裸响应
                where = ""
            raise FachuanApiError(
                f"HTTP 429 触发限流: {where}。"
                f"{wait_hint}——这是速率限制不是故障,立即原样重试只会继续 429;"
                "高频列表/检索类操作请降低调用频率或改用更大分页。"
            )
        if not resp.is_success:
            try:
                detail = resp.json()
            except Exception:
                detail = resp.text
            raise FachuanApiError(f"HTTP {resp.status_code}: {detail}")
        if resp.status_code == 204 or not resp.content:
            return None
        try:
            return resp.json()
        except ValueError as exc:
            body = resp.text[:500]
            raise FachuanApiError(
                f"HTTP {resp.status_code}: 响应不是有效 JSON"
                f"（content-type={resp.headers.get('content-type', '')}）: {body}"
            ) from exc


# 全局单例
client = FachuanClient()


def as_items(result: Any, *, default_page_size: int = 50) -> dict[str, Any]:
    """把 REST 返回归一化为 MCP 工具可声明的分页结构。

    .. deprecated::
        新工具请**直接声明后端真实返回类型**（``list[...]`` 或后端的分页
        schema），不要再经过本函数。MCP 框架会按返回注解做输出校验，
        声明与后端一致才是正确做法；在工具侧包一层假分页壳只会制造
        「声明与实现不符」的第二个源头。

    保留本函数仅为兼容尚未改造的工具。**任何“猜不出结构”的情况一律抛错**，
    不再返回空列表：

    - 旧实现把非 ``{items: [...]}`` 的 dict 静默变成
      ``{"items": [], "total": 0, "data": ...}``，于是后端结构一变（例如改成
      ``{"data": [...], "count": n}``），模型看到的就是「共 0 条」并如实
      回答「没有数据」——数据明明存在，用户却无从察觉。宁可抛错让调用方
      看到真实原因。

    Args:
        result: ``client.get`` 的原始返回（必须已是分页 dict 或裸数组）。
        default_page_size: 裸数组时填入的 ``page_size``。

    Returns:
        含 ``items`` 列表的 dict。

    Raises:
        TypeError: 返回结构既不是裸数组，也不含 ``items`` 列表。
    """
    if isinstance(result, list):
        return {"items": result, "total": len(result), "page": 1, "page_size": default_page_size}
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        return result
    raise TypeError(
        "as_items 收到无法识别的返回结构（既不是数组，也不含 items 数组）: "
        f"{type(result).__name__} keys={sorted(result) if isinstance(result, dict) else 'n/a'}；"
        "工具应直接声明后端的真实返回类型，不要依赖 as_items 兜底"
    )
