"""zxfw 直接 API 下载 Mixin"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qs, urlparse

import httpx
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from .errors import (
    ZXFW_API_ERROR,
    ZXFW_FILE_ACCESS_DENIED,
    ZXFW_FILE_DOWNLOAD_FAILED,
    ZXFW_LINK_INVALID,
    ZXFW_NO_DOCUMENTS,
    ZXFW_TRANSPORT_ERROR,
    ZXFW_URL_PARAMS_MISSING,
    CourtDocumentDownloadError,
)

logger = logging.getLogger("apps.automation")

# 一张网前端与接口同源，列表接口（POST JSON）/ 签收确认（POST JSON）共用这套浏览器头。
# 抽成常量是因为这几处以前各写一份，必然漂移。文件 GET **不能**用它，见下面的文件头集。
_ZXFW_BROWSER_HEADERS: Final[dict[str, str]] = {
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Connection": "keep-alive",
    "Content-Type": "application/json",
    "DNT": "1",
    "Origin": "https://zxfw.court.gov.cn",
    "Referer": "https://zxfw.court.gov.cn/zxfw/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        " AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
    ),
}

# 文件 GET 专属头：OSS V1 预签名把 Content-Type 与 x-oss-* 签进待签串了，
# 回传不同的值 → 403 SignatureDoesNotMatch
# （实测见 docs/analysis/zxfw-oss-403-2026-12-08/SUMMARY.md）。
_ZXFW_FILE_HEADERS: Final[dict[str, str]] = {
    k: v for k, v in _ZXFW_BROWSER_HEADERS.items() if k.lower() != "content-type"
}

# 一条送达链接必须带的三个参数（缺任意一个就没法走直连 API）
_ZXFW_URL_PARAM_NAMES: Final[tuple[str, str, str]] = ("sdbh", "qdbh", "sdsin")

# 这些 OSS Code 是「确定性拒绝」：换浏览器只会拿到同一条被拒的链接，重跑也不会自己变好
_ZXFW_FILE_ACCESS_DENIED_CODES: Final[frozenset[str]] = frozenset(
    {"SignatureDoesNotMatch", "AccessDenied", "InvalidAccessKeyId"}
)

_FAILED_DETAILS_PREVIEW_COUNT = 3
_FAILED_DETAILS_PREVIEW_CHARS = 200
_OSS_ERROR_MESSAGE_PREVIEW_CHARS = 200

# OSS 把真因写在 XML 错误体里（<Code>/<Message>）。只抽这两个短字段拼进日志：
# body 里还有回显的 <StringToSign>（含签名原文），整块入日志既大又泄密。
_OSS_ERROR_CODE_RE: Final = re.compile(r"<Code>\s*([^<]*?)\s*</Code>")
_OSS_ERROR_MESSAGE_RE: Final = re.compile(r"<Message>\s*([^<]*?)\s*</Message>")


def _oss_error_fields(response: httpx.Response) -> tuple[str, str]:
    """从 OSS 的 XML 错误体里抽 ``<Code>`` / ``<Message>``；抽不到返回空串，由调用方退回通用文案。"""
    body = response.text
    code_match = _OSS_ERROR_CODE_RE.search(body)
    message_match = _OSS_ERROR_MESSAGE_RE.search(body)
    return (
        code_match.group(1) if code_match else "",
        message_match.group(1)[:_OSS_ERROR_MESSAGE_PREVIEW_CHARS] if message_match else "",
    )


def _parse_zxfw_url_params(url: str) -> dict[str, str]:
    """解析链接里的 sdbh/qdbh/sdsin，只返回确实带值的参数（缺的不出现在结果里）。"""
    parsed_url = urlparse(url)
    query_part = parsed_url.query if parsed_url.query else parsed_url.fragment
    if "?" in query_part:
        query_part = query_part.split("?", 1)[1]
    params = parse_qs(query_part)
    return {name: values[0] for name in _ZXFW_URL_PARAM_NAMES if (values := params.get(name)) and values[0]}


def _missing_url_param_names(url: str) -> list[str]:
    """返回链接里缺失的必需参数名（只给名字，不带值——错误 detail 不该带链接参数值）。"""
    try:
        present = _parse_zxfw_url_params(url)
    except ValueError:
        # 链接本身畸形（比如 netloc 里的 [] 不配对）时按「一个都没解析出来」处理
        return list(_ZXFW_URL_PARAM_NAMES)
    return [name for name in _ZXFW_URL_PARAM_NAMES if name not in present]


def _summarize_failed_details(failed_details: list[dict[str, str]]) -> str:
    """把前 3 条失败原因压成一句（整体截断到 ~200 字），用于错误 detail。"""
    preview = "；".join(f"{item['name']}: {item['error']}" for item in failed_details[:_FAILED_DETAILS_PREVIEW_COUNT])
    if len(preview) <= _FAILED_DETAILS_PREVIEW_CHARS:
        return preview
    return f"{preview[:_FAILED_DETAILS_PREVIEW_CHARS]}…"


class ZxfwDirectApiMixin:  # pragma: no cover
    """直接调用 API 下载文书（无需浏览器）"""

    # 单个文件的失败码（OSS <Code>，网络层失败为空串）。记在实例上而不是塞进返回值：
    # ``_download_document_directly`` 的 3 元组契约被拦截 mixin 的 super() 转发共用，
    # 加第 4 位会连带改那个文件的签名。
    _last_file_failure_code: str = ""

    def _extract_url_params(self, url: str) -> dict[str, str] | None:  # pragma: no cover
        """从 URL 中提取 sdbh, qdbh, sdsin 参数"""
        try:
            params = _parse_zxfw_url_params(url)
        except ValueError as e:
            logger.error("解析 URL 参数失败: %s", e)
            return None
        if len(params) == len(_ZXFW_URL_PARAM_NAMES):
            # 参数值（sdbh/qdbh/sdsin）是送达链接凭据，不得写入日志
            logger.info("提取 URL 参数成功")
            return params
        logger.warning("URL 参数不完整，缺少: %s", ", ".join(_missing_url_param_names(url)))
        return None

    # 列表接口对新生成的送达首次请求可能极慢（实测超 30s，之后 <1s），保留单次
    # 30s 超时但做运行内重试，避免偶发慢响应直接判死并落入浏览器降级
    _LIST_API_TIMEOUT_S = 30.0
    _LIST_API_ATTEMPTS = 3
    _LIST_API_RETRY_DELAYS_S = (3.0, 8.0)

    def _fetch_documents_via_direct_api(self, params: dict[str, str]) -> list[dict[str, Any]]:  # pragma: no cover
        """直接调用法院 API 获取文书列表（无需浏览器，含运行内重试）"""
        from ._http import court_client

        api_url = "https://zxfw.court.gov.cn/yzw/yzw-zxfw-sdfw/api/v1/sdfw/getWsListBySdbhNew"
        payload = {"sdbh": params.get("sdbh"), "qdbh": params.get("qdbh"), "sdsin": params.get("sdsin")}
        logger.info("直接调用 API: %s", api_url)
        last_error: Exception | None = None
        api_data: dict[str, Any] | None = None
        for attempt in range(1, self._LIST_API_ATTEMPTS + 1):
            start_time = time.time()
            try:
                with court_client(headers=_ZXFW_BROWSER_HEADERS, timeout=self._LIST_API_TIMEOUT_S) as client:
                    response = client.post(api_url, json=payload)
                    response.raise_for_status()
                    try:
                        api_data = response.json()
                    except json.JSONDecodeError as exc:
                        # 服务端回了非 JSON（网关错误页等）：属于 API 层答复，重试无益
                        raise CourtDocumentDownloadError(
                            ZXFW_API_ERROR,
                            f"API 响应不是合法 JSON: {exc}",
                            retriable=True,
                            degradable=False,
                            context={
                                "content_type": response.headers.get("content-type", ""),
                                "status_code": response.status_code,
                            },
                        ) from exc
                response_time = (time.time() - start_time) * 1000
                logger.info(
                    "API 响应成功",
                    extra={
                        "operation_type": "direct_api_response",
                        "timestamp": time.time(),
                        "status_code": response.status_code,
                        "response_time_ms": response_time,
                        "attempt": attempt,
                    },
                )
                break
            # 只重试网络/协议层失败：httpx.HTTPError 覆盖连接、超时与 HTTP 状态错误，
            # 内置 TimeoutError 覆盖 socket / 线程池超时（不经 httpx 包装的那类）
            except (httpx.HTTPError, TimeoutError) as e:
                last_error = e
                if attempt < self._LIST_API_ATTEMPTS:
                    delay = self._LIST_API_RETRY_DELAYS_S[min(attempt - 1, len(self._LIST_API_RETRY_DELAYS_S) - 1)]
                    logger.warning(
                        "直接 API 第 %s/%s 次调用失败(%s: %s)，%.1f 秒后重试",
                        attempt,
                        self._LIST_API_ATTEMPTS,
                        type(e).__name__,
                        e,
                        delay,
                    )
                    time.sleep(delay)
        if api_data is None:
            raise CourtDocumentDownloadError(
                ZXFW_TRANSPORT_ERROR,
                f"直接 API 连续 {self._LIST_API_ATTEMPTS} 次调用失败: {type(last_error).__name__}: {last_error}",
                retriable=True,
                degradable=True,
                context={"attempts": self._LIST_API_ATTEMPTS, "last_error_type": type(last_error).__name__},
            )
        # 先做类型防护：响应是 list / 字符串时 .get() 会抛 AttributeError，把真因洗成解析崩溃
        if not isinstance(api_data, dict):
            raise CourtDocumentDownloadError(
                ZXFW_API_ERROR,
                f"API 响应不是预期对象: {type(api_data).__name__}",
                retriable=True,
                degradable=False,
            )
        if api_data.get("code") != 200:
            code = api_data.get("code")
            msg = api_data.get("msg")
            if code == 401:
                raise CourtDocumentDownloadError(
                    ZXFW_LINK_INVALID,
                    f"API 拒绝该链接参数: code={code}, msg={msg}。"
                    "链接参数可能已失效：该送达可能已在别处签收或链接已过期",
                    retriable=False,
                    degradable=False,
                    context={"code": code, "msg": msg},
                )
            raise CourtDocumentDownloadError(
                ZXFW_API_ERROR,
                f"API 返回业务错误: code={code}, msg={msg}",
                retriable=True,
                degradable=False,
                context={"code": code, "msg": msg},
            )
        documents = api_data.get("data", [])
        if not isinstance(documents, list):
            raise CourtDocumentDownloadError(
                ZXFW_API_ERROR,
                f"API 响应 data 字段格式错误: {type(documents).__name__}",
                retriable=True,
                degradable=False,
            )
        logger.info("直接 API 获取到 %s 个文书", len(documents))
        return documents

    def _download_document_directly(  # pragma: no cover
        self, document_data: dict[str, Any], download_dir: Path, download_timeout: int = 60000
    ) -> tuple[bool, str | None, str | None]:
        """直接下载文书文件，返回 (成功标志, 文件路径, 错误信息)"""
        start_time = time.time()
        self._last_file_failure_code = ""
        try:
            url = document_data.get("wjlj")
            if not url:
                error_msg = "文书数据中缺少下载链接 (wjlj)"
                logger.error(
                    error_msg,
                    extra={
                        "operation_type": "download_document_direct",
                        "timestamp": time.time(),
                        "document_name": str(document_data.get("c_wsmc") or ""),
                    },
                )
                return False, None, error_msg
            filename_base = re.sub(r'[<>:"/\\|?*]', "_", str(document_data.get("c_wsmc") or "document"))
            # c_wjgs 来自法院 API，只允许字母数字，防 '/' 或 '..' 把保存路径越出 download_dir
            file_extension = re.sub(r"[^A-Za-z0-9]", "", str(document_data.get("c_wjgs") or "pdf")) or "pdf"
            filename = f"{filename_base}.{file_extension}"
            filepath = download_dir / filename
            logger.info(
                "开始直接下载文书",
                extra={
                    "operation_type": "download_document_direct_start",
                    "timestamp": time.time(),
                    "file_name": filename,
                },
            )
            try:
                from ._http import court_client

                with court_client(
                    headers=_ZXFW_FILE_HEADERS, timeout=download_timeout / 1000.0, follow_redirects=True
                ) as client:
                    response = client.get(url)
                    response.raise_for_status()
                    rel_path = filepath.relative_to(settings.MEDIA_ROOT).as_posix()
                    saved_name = default_storage.save(rel_path, ContentFile(response.content))
                    saved_path = Path(settings.MEDIA_ROOT) / saved_name
                file_size = default_storage.size(saved_name)
                download_time = (time.time() - start_time) * 1000
                logger.info(
                    "文书下载成功",
                    extra={
                        "operation_type": "download_document_direct_success",
                        "timestamp": time.time(),
                        "file_name": filename,
                        "file_size": file_size,
                        "download_time_ms": download_time,
                    },
                )
                return True, str(saved_path), None
            except httpx.HTTPStatusError as e:
                # OSS 的 403/4xx 会把真因写在 XML 体里，只留 raise_for_status() 就只剩
                # 「Client error '403 Forbidden'」，看不出是签名不对还是权限不对
                status_code = e.response.status_code
                oss_code, oss_message = _oss_error_fields(e.response)
                self._last_file_failure_code = oss_code
                if oss_code:
                    suffix = f"（{oss_message}）" if oss_message else ""
                    error_msg = f"下载失败: HTTP {status_code} {oss_code}{suffix}"
                else:
                    # 不用 e!s：httpx 会把带签名参数的完整 URL 拼进异常文本
                    error_msg = f"下载失败: HTTP {status_code}"
                logger.error(
                    error_msg,
                    extra={
                        "operation_type": "download_document_direct_http_error",
                        "timestamp": time.time(),
                        "file_name": filename,
                        "download_time_ms": (time.time() - start_time) * 1000,
                        "status_code": status_code,
                        "code": oss_code,
                    },
                )
                return False, None, error_msg
            except Exception as e:
                detail = str(e).replace(str(url), "<redacted>") if url else str(e)
                error_msg = f"下载失败: {type(e).__name__}: {detail}"
                logger.exception(
                    error_msg,
                    extra={
                        "operation_type": "download_document_direct_failed",
                        "timestamp": time.time(),
                        "file_name": filename,
                        "download_time_ms": (time.time() - start_time) * 1000,
                    },
                )
                return False, None, error_msg
        except Exception as e:
            error_msg = f"处理下载请求失败: {e!s}"
            logger.exception(
                error_msg, extra={"operation_type": "download_document_direct_error", "timestamp": time.time()}
            )
            return False, None, error_msg

    def _confirm_receipt_via_direct_api(self, params: dict[str, str]) -> None:  # pragma: no cover
        """向一张网发送签收确认，确保法院端产生查收记录。

        必须在调用 getWsListBySdbhNew 之前执行。
        """
        from ._http import court_client

        api_url = "https://zxfw.court.gov.cn/yzw/yzw-zxfw-sdfw/api/v1/sdfw/updateSdxxBySdzt"
        payload = {"sdbh": params.get("sdbh"), "qdbh": params.get("qdbh"), "sdsin": params.get("sdsin")}
        logger.info("发送签收确认: %s", api_url)
        try:
            with court_client(headers=_ZXFW_BROWSER_HEADERS, timeout=30.0) as client:
                resp = client.post(api_url, json=payload)
                resp.raise_for_status()
                data = resp.json()
            if isinstance(data, dict) and data.get("code") == 200:
                logger.info("签收确认成功", extra={"operation_type": "confirm_receipt_success"})
            else:
                logger.warning(
                    "签收确认返回非成功码",
                    extra={"code": data.get("code") if isinstance(data, dict) else None},
                )
        except Exception as exc:
            # 签收确认失败不应阻塞下载流程，仅记录日志
            logger.warning("签收确认失败，继续下载文书", extra={"error": str(exc)})

    def _download_via_direct_api(self, url: str, download_dir: Path) -> dict[str, Any]:  # pragma: no cover
        """通过直接调用 API 下载文书（无需浏览器，速度最快）"""
        params = self._extract_url_params(url)
        if not params:
            # 缺参数时页面本身可能仍能打开，所以 degradable=True（值得试浏览器）
            raise CourtDocumentDownloadError(
                ZXFW_URL_PARAMS_MISSING,
                f"链接缺少必需参数: {', '.join(_missing_url_param_names(url))}",
                retriable=False,
                degradable=True,
            )
        # 先签收确认，再下载
        self._confirm_receipt_via_direct_api(params)
        documents = self._fetch_documents_via_direct_api(params)
        if len(documents) == 0:
            raise CourtDocumentDownloadError(
                ZXFW_NO_DOCUMENTS,
                "API 返回的文书列表为空，可能尚未生成，可稍后重试",
                retriable=True,
                degradable=False,
            )
        logger.info("直接 API 获取到 %s 个文书,开始下载", len(documents))
        downloaded_files: list[str] = []
        documents_with_results: list[tuple[dict[str, Any], tuple[bool, str | None, str | None]]] = []
        success_count = 0
        failed_count = 0
        failure_codes: list[str] = []
        for i, document_data in enumerate(documents, 1):
            logger.info("下载第 %s/%s 个文书: %s", i, len(documents), document_data.get("c_wsmc", "Unknown"))
            download_result = self._download_document_directly(
                document_data=document_data, download_dir=download_dir, download_timeout=60000
            )
            success, filepath, _ = download_result
            if success:
                success_count += 1
                if filepath:
                    downloaded_files.append(filepath)
            else:
                failed_count += 1
                failure_codes.append(self._last_file_failure_code)
            documents_with_results.append((document_data, download_result))
            if i < len(documents):
                import random

                time.sleep(random.uniform(0.5, 1.5))
        db_save_result = self._save_documents_batch(documents_with_results)  # type: ignore
        failed_details = [
            {"name": str(document_data.get("c_wsmc") or "未命名文书"), "error": error or "未知错误"}
            for document_data, (success, _filepath, error) in documents_with_results
            if not success
        ]
        logger.info(
            "直接 API 方式下载完成",
            extra={
                "operation_type": "direct_api_download_summary",
                "timestamp": time.time(),
                "total_count": len(documents),
                "success_count": success_count,
                "failed_count": failed_count,
            },
        )
        if success_count == 0:
            # 逐份记录失败码：只有**全部**失败文件都是确定性拒绝才不降级，
            # 只要混有网络层失败就值得起浏览器再试（不能用最后一份的失败码概括全部）
            all_access_denied = bool(failure_codes) and all(
                code in _ZXFW_FILE_ACCESS_DENIED_CODES for code in failure_codes
            )
            if all_access_denied:
                denied_code = failure_codes[0]
                raise CourtDocumentDownloadError(
                    ZXFW_FILE_ACCESS_DENIED,
                    f"{len(documents)} 份文书文件全部被拒绝（{denied_code}）："
                    "文件直链的签名/权限被服务端判死，换浏览器和重跑都不会好；"
                    f"前 {min(len(failed_details), _FAILED_DETAILS_PREVIEW_COUNT)} 条原因: "
                    f"{_summarize_failed_details(failed_details)}",
                    retriable=False,
                    degradable=False,
                    context={
                        "document_count": len(documents),
                        "failed_count": failed_count,
                        "file_failure_code": denied_code,
                    },
                )
            # 网络层失败（超时/断连/5xx）：浏览器可能换得到文件，值得降级再试
            raise CourtDocumentDownloadError(
                ZXFW_FILE_DOWNLOAD_FAILED,
                f"{len(documents)} 份文书文件全部下载失败，前 {min(len(failed_details), _FAILED_DETAILS_PREVIEW_COUNT)} 条原因: "
                f"{_summarize_failed_details(failed_details)}",
                retriable=True,
                degradable=True,
                context={
                    "document_count": len(documents),
                    "failed_count": failed_count,
                    "db_save_result": db_save_result,
                },
            )
        return {
            "source": "zxfw.court.gov.cn",
            "method": "direct_api",
            "document_count": len(documents),
            "downloaded_count": success_count,
            "failed_count": failed_count,
            "files": downloaded_files,
            "failed_details": failed_details,
            "db_save_result": db_save_result,
            "message": f"直接 API 方式:成功下载 {success_count}/{len(documents)} 份文书",
        }
