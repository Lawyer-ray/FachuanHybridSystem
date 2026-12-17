from __future__ import annotations

import html
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from apps.core.exceptions.error_codes import REQUEST_ERROR
from apps.legal_research.services.task.event_service import LegalResearchTaskEventService

# 响应访问器在 v27.4.4「Service 层静态方法棘轮」中由 mixin 下沉为 transport 的
# 模块级纯函数；本模块必须直接引用它们（用 self._response_* 会 AttributeError）。
from .transport import _response_body, _response_headers, _response_status
from .types import WeikeCaseDetail, WeikeSearchItem, WeikeSession

logger = logging.getLogger(__name__)


# ── 模块级纯函数 ────────────────────────────────────────────


def html_to_text(html_content: str) -> str:
    """将 HTML 内容转换为纯文本。

    标签过滤正则需覆盖 HTML 规范允许的变体（CodeQL py/bad-tag-filter #3228）：

    - 结束标签 ``>`` 前允许空白 / 属性类内容（``</script >``、``</script foo="bar">``），
      用 ``</script[^>]*>`` 覆盖；
    - 标签名后加 ``\\b`` 词边界，避免误匹配 ``<scriptfoo>`` 之类同名前缀标签。
    """
    text = re.sub(r"<script\b[\s\S]*?</script[^>]*>", " ", html_content, flags=re.I)
    text = re.sub(r"<style\b[\s\S]*?</style[^>]*>", " ", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[\t\r ]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_dom_text(text: str) -> str:
    """规范化 DOM 提取的文本。"""
    normalized = str(text or "").replace("\xa0", " ").strip()
    normalized = re.sub(r"[ \t]+", " ", normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized


def extract_dom_field(*, text: str, patterns: tuple[str, ...]) -> str:
    """从文本中按正则模式提取字段值。"""
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return re.sub(r"\s+", " ", match.group(1)).strip()
    return ""


def build_dom_digest(text: str) -> str:
    """从 DOM 文本构建摘要。"""
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return ""
    if len(compact) <= 220:
        return compact
    return f"{compact[:220]}..."


def detail_doc_id_candidates(item: WeikeSearchItem) -> list[str]:
    """从搜索项生成 docId 候选列表。"""
    candidates: list[str] = []
    for value in (item.doc_id_raw, item.doc_id_unquoted):
        normalized = str(value or "").strip()
        if not normalized:
            continue
        if normalized in candidates:
            continue
        candidates.append(normalized)
    return candidates


def is_session_restricted_response(*, status: int, payload: dict[str, Any] | None) -> bool:
    """判断响应是否为会话限制标记。"""
    code = str((payload or {}).get("code") or "").strip().upper()
    if code == "C_001_009":
        return True
    return status == 400 and code == "C_001_009"


def compact_error(exc: Exception, *, max_len: int = 120) -> str:
    """压缩异常信息到指定长度。"""
    message = str(exc).strip() or exc.__class__.__name__
    if len(message) <= max_len:
        return message
    return f"{message[: max_len - 3]}..."


def summarize_meta_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """提取元信息 payload 的摘要字段。"""
    current_doc = (payload or {}).get("currentDoc") or {}
    additional = current_doc.get("additionalFields") or {}
    return {
        "title": str(current_doc.get("title") or additional.get("title") or ""),
        "court_text": str(additional.get("courtText") or ""),
        "document_number": str(additional.get("documentNumber") or ""),
        "judgment_date": str(additional.get("judgmentDate") or ""),
    }


def summarize_html_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """提取 HTML payload 的摘要字段。"""
    content = str((payload or {}).get("content") or "")
    return {
        "content_length": len(content),
        "has_content": bool(content),
    }


def build_download_filename(detail: WeikeCaseDetail) -> str:
    """构建下载文件名。"""
    title = re.sub(r'[\\/:*?"<>|]+', "_", detail.title or "").strip("._ ")
    if not title:
        title = detail.doc_id_unquoted or "weike_case"
    date_tag = datetime.now().strftime("%Y%m%d")
    return f"{title}_{date_tag}下载.pdf"


class WeikeDocumentMixin:
    _request_get_with_retry: Callable[..., Any]
    _request_post_json_with_retry: Callable[..., Any]
    _response_json: Callable[[Any], dict[str, Any]]
    # _response_status / _response_headers / _response_body 不再标注为本类成员：
    # 它们是 transport 里的模块级函数（四层架构棘轮要求），本文件直接调用。

    DETAIL_RETRY_ATTEMPTS = 3
    DETAIL_RETRY_HTTP_STATUSES = frozenset({400, 408, 409, 425, 429, 500, 502, 503, 504})
    DOWNLOAD_RETRY_ATTEMPTS = 3
    DOWNLOAD_RETRY_HTTP_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504})
    DOM_DETAIL_MAX_CHARS = 60000
    SESSION_RESTRICT_CODE = "C_001_009"
    SESSION_RESTRICT_COOLDOWN_SECONDS = 180

    def fetch_case_detail(self, *, session: WeikeSession, item: WeikeSearchItem) -> WeikeCaseDetail:
        self._raise_if_session_restricted(session=session, stage="fetch_case_detail")
        errors: list[str] = []
        for doc_id in _detail_doc_id_candidates(item):
            meta_url = f"https://law.wkinfo.com.cn/csi/document/{doc_id}?indexId=law.case"
            html_url = (
                f"https://law.wkinfo.com.cn/csi/document/{doc_id}/html"
                "?indexId=law.case&print=false&fromType=&useBalance=true&module="
            )

            meta_payload: dict[str, Any] | None = None
            html_payload: dict[str, Any] | None = None

            try:
                meta_started = time.monotonic()
                meta_resp = self._request_get_with_retry(
                    session=session,
                    url=meta_url,
                    timeout=30000,
                    max_attempts=self.DETAIL_RETRY_ATTEMPTS,
                    retry_statuses=self.DETAIL_RETRY_HTTP_STATUSES,
                )
                meta_status = _response_status(meta_resp)
                meta_payload = self._response_json(meta_resp)
                _record_detail_event(
                    session=session,
                    interface_name="document_meta",
                    method="GET",
                    url=meta_url,
                    status_code=meta_status,
                    duration_ms=int((time.monotonic() - meta_started) * 1000),
                    success=meta_status == 200,
                    request_summary={"doc_id": doc_id, "url": meta_url},
                    response_summary=_summarize_meta_payload(meta_payload),
                    error_code="" if meta_status == 200 else f"HTTP_{meta_status}",
                )
                if self._is_session_restricted_response(status=meta_status, payload=meta_payload):
                    self._mark_session_restricted(
                        session=session,
                        stage="detail_meta",
                        status=meta_status,
                        payload=meta_payload,
                    )
                    raise RuntimeError("wk会话被限制访问(C_001_009)，请稍后重试")
                if meta_status != 200:
                    errors.append(f"docId={doc_id} 元信息 HTTP {meta_status}")
                    continue
            except RuntimeError as exc:
                _record_detail_event(
                    session=session,
                    interface_name="document_meta",
                    method="GET",
                    url=meta_url,
                    duration_ms=0,
                    success=False,
                    error_code="RUNTIME_ERROR",
                    error_message=_compact_error(exc),
                    request_summary={"doc_id": doc_id, "url": meta_url},
                )
                if self.SESSION_RESTRICT_CODE in str(exc):
                    raise
                errors.append(f"docId={doc_id} 元信息异常: {_compact_error(exc)}")
                continue
            except Exception as exc:
                _record_detail_event(
                    session=session,
                    interface_name="document_meta",
                    method="GET",
                    url=meta_url,
                    duration_ms=0,
                    success=False,
                    error_code=REQUEST_ERROR,
                    error_message=_compact_error(exc),
                    request_summary={"doc_id": doc_id, "url": meta_url},
                )
                errors.append(f"docId={doc_id} 元信息异常: {_compact_error(exc)}")
                continue

            try:
                html_started = time.monotonic()
                html_resp = self._request_get_with_retry(
                    session=session,
                    url=html_url,
                    timeout=30000,
                    max_attempts=self.DETAIL_RETRY_ATTEMPTS,
                    retry_statuses=self.DETAIL_RETRY_HTTP_STATUSES,
                )
                html_status = _response_status(html_resp)
                html_payload = self._response_json(html_resp)
                _record_detail_event(
                    session=session,
                    interface_name="document_html",
                    method="GET",
                    url=html_url,
                    status_code=html_status,
                    duration_ms=int((time.monotonic() - html_started) * 1000),
                    success=html_status == 200,
                    request_summary={"doc_id": doc_id, "url": html_url},
                    response_summary=_summarize_html_payload(html_payload),
                    error_code="" if html_status == 200 else f"HTTP_{html_status}",
                )
                if self._is_session_restricted_response(status=html_status, payload=html_payload):
                    self._mark_session_restricted(
                        session=session,
                        stage="detail_html",
                        status=html_status,
                        payload=html_payload,
                    )
                    raise RuntimeError("wk会话被限制访问(C_001_009)，请稍后重试")
                if html_status != 200:
                    errors.append(f"docId={doc_id} 正文 HTTP {html_status}")
                    continue
            except RuntimeError as exc:
                _record_detail_event(
                    session=session,
                    interface_name="document_html",
                    method="GET",
                    url=html_url,
                    duration_ms=0,
                    success=False,
                    error_code="RUNTIME_ERROR",
                    error_message=_compact_error(exc),
                    request_summary={"doc_id": doc_id, "url": html_url},
                )
                if self.SESSION_RESTRICT_CODE in str(exc):
                    raise
                errors.append(f"docId={doc_id} 正文异常: {_compact_error(exc)}")
                continue
            except Exception as exc:
                _record_detail_event(
                    session=session,
                    interface_name="document_html",
                    method="GET",
                    url=html_url,
                    duration_ms=0,
                    success=False,
                    error_code=REQUEST_ERROR,
                    error_message=_compact_error(exc),
                    request_summary={"doc_id": doc_id, "url": html_url},
                )
                errors.append(f"docId={doc_id} 正文异常: {_compact_error(exc)}")
                continue

            current_doc = (meta_payload or {}).get("currentDoc") or {}
            additional = current_doc.get("additionalFields") or {}
            html_content = str((html_payload or {}).get("content") or "")
            if not current_doc and not html_content:
                # 审计 B193-295：200 但 payload 为 {} 时不能当有效详情返回，
                # 否则短路 DOM 兜底并被 cache_mixin 按 doc_id 缓存 6h。
                errors.append(f"docId={doc_id} 元信息与正文均为空响应")
                continue
            title = str(current_doc.get("title") or additional.get("title") or item.title_hint or "")
            case_digest = str(additional.get("caseDigest") or current_doc.get("summary") or "")

            return WeikeCaseDetail(
                doc_id_raw=item.doc_id_raw,
                doc_id_unquoted=item.doc_id_unquoted,
                detail_url=item.detail_url,
                search_id=item.search_id,
                module=item.module,
                title=title,
                court_text=str(additional.get("courtText") or ""),
                document_number=str(additional.get("documentNumber") or ""),
                judgment_date=str(additional.get("judgmentDate") or ""),
                case_digest=case_digest,
                content_text=_html_to_text(html_content),
                raw_meta=meta_payload or {},
            )

        fallback_detail = self._fetch_case_detail_via_dom(session=session, item=item, errors=errors)
        if fallback_detail is not None:
            _record_detail_event(
                session=session,
                interface_name="dom_detail",
                method="GET",
                url=item.detail_url,
                status_code=200,
                success=True,
                request_summary={"doc_id": item.doc_id_unquoted or item.doc_id_raw},
                response_summary={
                    "title": fallback_detail.title,
                    "content_length": len(fallback_detail.content_text or ""),
                },
            )
            return fallback_detail

        error_text = "；".join(errors[:4])
        raise RuntimeError(f"获取案例详情失败: {error_text or '未知错误'}")

    def download_pdf(
        self, *, session: WeikeSession, detail: WeikeCaseDetail
    ) -> tuple[bytes, str] | None:  # pragma: no cover
        self._raise_if_session_restricted(session=session, stage="download_pdf")
        # 与前端真实调用保持一致：优先使用 unquoted docId + showType=0 + filename。
        filename = _build_download_filename(detail)
        attempts = [
            {
                "docId": detail.doc_id_unquoted,
                "showType": 0,
                "module": detail.module,
            },
            {
                "docId": detail.doc_id_unquoted,
                "showType": 0,
                "module": "",
            },
            {
                "docId": detail.doc_id_raw,
                "showType": 0,
                "module": detail.module,
            },
        ]

        for attempt in attempts:
            limit_payload = {
                "indexId": "law.case",
                "fileType": "pdf",
                "docId": attempt["docId"],
                "showType": attempt["showType"],
                "module": attempt["module"],
                "cellList": None,
            }

            limit_resp = self._request_post_json_with_retry(
                session=session,
                url="https://law.wkinfo.com.cn/csi/document/downloadLimit",
                payload=limit_payload,
                timeout=30000,
                max_attempts=self.DOWNLOAD_RETRY_ATTEMPTS,
                retry_statuses=self.DOWNLOAD_RETRY_HTTP_STATUSES,
            )
            limit_status = _response_status(limit_resp)
            try:
                limit_payload_json = self._response_json(limit_resp)
            except Exception:
                limit_payload_json = {}
            if self._is_session_restricted_response(status=limit_status, payload=limit_payload_json):
                self._mark_session_restricted(
                    session=session,
                    stage="download_limit",
                    status=limit_status,
                    payload=limit_payload_json,
                )
                raise RuntimeError("wk会话被限制访问(C_001_009)，请稍后重试")
            if limit_status != 200:
                continue

            if not bool(limit_payload_json.get("result")):
                continue

            path_payload = {
                "indexId": "law.case",
                "fileType": "pdf",
                "docId": attempt["docId"],
                "showType": attempt["showType"],
                "filename": filename,
                "module": attempt["module"],
            }
            if detail.search_id:
                path_payload["searchId"] = detail.search_id

            path_resp = self._request_post_json_with_retry(
                session=session,
                url="https://law.wkinfo.com.cn/csi/document/downloadPath",
                payload=path_payload,
                timeout=30000,
                max_attempts=self.DOWNLOAD_RETRY_ATTEMPTS,
                retry_statuses=self.DOWNLOAD_RETRY_HTTP_STATUSES,
            )

            response_json: dict[str, Any] = {}
            try:
                response_json = self._response_json(path_resp)
            except Exception:
                response_json = {}

            path_status = _response_status(path_resp)
            if self._is_session_restricted_response(status=path_status, payload=response_json):
                self._mark_session_restricted(
                    session=session,
                    stage="download_path",
                    status=path_status,
                    payload=response_json,
                )
                raise RuntimeError("wk会话被限制访问(C_001_009)，请稍后重试")

            if path_status != 200:
                continue

            key = str((response_json.get("data") or {}).get("key") or "")
            if not key:
                continue

            response_filename = str((response_json.get("data") or {}).get("filename") or "")
            if response_filename:
                filename = response_filename

            pdf_resp = self._request_get_with_retry(
                session=session,
                url=f"https://law.wkinfo.com.cn/api/download?key={key}",
                timeout=30000,
                max_attempts=self.DOWNLOAD_RETRY_ATTEMPTS,
                retry_statuses=self.DOWNLOAD_RETRY_HTTP_STATUSES,
            )
            if _response_status(pdf_resp) != 200:
                continue

            headers = _response_headers(pdf_resp)
            content_type = str(headers.get("content-type") or headers.get("Content-Type") or "").lower()
            pdf_bytes = _response_body(pdf_resp)
            if pdf_bytes and ("pdf" in content_type or pdf_bytes.startswith(b"%PDF")):
                return pdf_bytes, filename

        return None

    def download_doc(
        self, *, session: WeikeSession, detail: WeikeCaseDetail
    ) -> tuple[bytes, str] | None:  # pragma: no cover
        """下载 Word 文档（.doc 格式）"""
        self._raise_if_session_restricted(session=session, stage="download_doc")
        filename = _build_download_filename(detail)
        filename = filename.rsplit(".", 1)[0] + ".doc" if "." in filename else filename + ".doc"

        attempts = [
            {
                "docId": detail.doc_id_unquoted,
                "showType": 0,
                "module": detail.module,
            },
            {
                "docId": detail.doc_id_unquoted,
                "showType": 0,
                "module": "",
            },
            {
                "docId": detail.doc_id_raw,
                "showType": 0,
                "module": detail.module,
            },
        ]

        for attempt in attempts:
            limit_payload = {
                "indexId": "law.case",
                "fileType": "doc",
                "docId": attempt["docId"],
                "showType": attempt["showType"],
                "module": attempt["module"],
                "cellList": None,
            }

            limit_resp = self._request_post_json_with_retry(
                session=session,
                url="https://law.wkinfo.com.cn/csi/document/downloadLimit",
                payload=limit_payload,
                timeout=30000,
                max_attempts=self.DOWNLOAD_RETRY_ATTEMPTS,
                retry_statuses=self.DOWNLOAD_RETRY_HTTP_STATUSES,
            )
            limit_status = _response_status(limit_resp)
            try:
                limit_payload_json = self._response_json(limit_resp)
            except Exception:
                limit_payload_json = {}
            if self._is_session_restricted_response(status=limit_status, payload=limit_payload_json):
                self._mark_session_restricted(
                    session=session,
                    stage="download_doc_limit",
                    status=limit_status,
                    payload=limit_payload_json,
                )
                raise RuntimeError("wk会话被限制访问(C_001_009)，请稍后重试")
            if limit_status != 200:
                continue

            if not bool(limit_payload_json.get("result")):
                continue

            path_payload = {
                "indexId": "law.case",
                "fileType": "doc",
                "docId": attempt["docId"],
                "showType": attempt["showType"],
                "filename": filename,
                "module": attempt["module"],
            }
            if detail.search_id:
                path_payload["searchId"] = detail.search_id

            path_resp = self._request_post_json_with_retry(
                session=session,
                url="https://law.wkinfo.com.cn/csi/document/downloadPath",
                payload=path_payload,
                timeout=30000,
                max_attempts=self.DOWNLOAD_RETRY_ATTEMPTS,
                retry_statuses=self.DOWNLOAD_RETRY_HTTP_STATUSES,
            )

            response_json: dict[str, Any] = {}
            try:
                response_json = self._response_json(path_resp)
            except Exception:
                response_json = {}

            path_status = _response_status(path_resp)
            if self._is_session_restricted_response(status=path_status, payload=response_json):
                self._mark_session_restricted(
                    session=session,
                    stage="download_doc_path",
                    status=path_status,
                    payload=response_json,
                )
                raise RuntimeError("wk会话被限制访问(C_001_009)，请稍后重试")

            if path_status != 200:
                continue

            key = str((response_json.get("data") or {}).get("key") or "")
            if not key:
                continue

            response_filename = str((response_json.get("data") or {}).get("filename") or "")
            if response_filename:
                filename = response_filename

            doc_resp = self._request_get_with_retry(
                session=session,
                url=f"https://law.wkinfo.com.cn/api/download?key={key}",
                timeout=30000,
                max_attempts=self.DOWNLOAD_RETRY_ATTEMPTS,
                retry_statuses=self.DOWNLOAD_RETRY_HTTP_STATUSES,
            )
            if _response_status(doc_resp) != 200:
                continue

            headers = _response_headers(doc_resp)
            content_type = str(headers.get("content-type") or headers.get("Content-Type") or "").lower()
            doc_bytes = _response_body(doc_resp)
            # 审计 B193-577：与 PDF 分支同口径，按 content-type 或 Word 文件头
            # （OLE2 旧版 .doc / ZIP 的 .docx）校验，避免把登录页/风控页/错误 JSON 当 .doc 落盘。
            if doc_bytes and (
                "word" in content_type
                or doc_bytes.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
                or doc_bytes.startswith(b"PK\x03\x04")
            ):
                return doc_bytes, filename

        return None

    @classmethod
    def _is_session_restricted_response(
        cls, *, status: int, payload: dict[str, Any] | None
    ) -> bool:  # pragma: no cover
        return is_session_restricted_response(status=status, payload=payload)

    def _mark_session_restricted(  # pragma: no cover
        self,
        *,
        session: WeikeSession,
        stage: str,
        status: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        cooldown_seconds = self._resolve_session_restrict_cooldown_seconds()
        session.restricted_until_epoch = time.time() + cooldown_seconds
        logger.warning(
            "wk会话触发访问限制",
            extra={
                "stage": stage,
                "status": int(status or 0),
                "code": str((payload or {}).get("code") or ""),
                "cooldown_seconds": cooldown_seconds,
            },
        )

    def _raise_if_session_restricted(self, *, session: WeikeSession, stage: str) -> None:  # pragma: no cover
        restricted_until = float(getattr(session, "restricted_until_epoch", 0.0) or 0.0)
        now = time.time()
        if restricted_until <= now:
            return
        wait_seconds = max(1, int(restricted_until - now))
        logger.info(
            "wk会话限制冷却中，跳过请求",
            extra={
                "stage": stage,
                "wait_seconds": wait_seconds,
            },
        )
        raise RuntimeError(f"wk会话被限制访问(C_001_009)，请{wait_seconds}秒后重试")

    def _resolve_session_restrict_cooldown_seconds(self) -> int:  # pragma: no cover
        raw = getattr(self, "_session_restrict_cooldown_seconds", self.SESSION_RESTRICT_COOLDOWN_SECONDS)
        try:
            seconds = int(raw)
        except (TypeError, ValueError):
            seconds = self.SESSION_RESTRICT_COOLDOWN_SECONDS
        return max(30, seconds)

    def _fetch_case_detail_via_dom(  # pragma: no cover
        self,
        *,
        session: WeikeSession,
        item: WeikeSearchItem,
        errors: list[str],
    ) -> WeikeCaseDetail | None:
        if not item.detail_url:
            return None

        try:
            ensure_playwright = getattr(self, "_ensure_playwright_session", None)
            if callable(ensure_playwright):
                ensure_playwright(session)
            page = session.page
            if page is None:
                return None

            page.goto(item.detail_url, wait_until="domcontentloaded", timeout=120000)
            page.wait_for_timeout(1200)
            body_text = page.locator("body").inner_text(timeout=60000)
            normalized = _normalize_dom_text(body_text)
            if not normalized:
                raise RuntimeError("详情页正文为空")
            if "抱歉，此功能需要登录后操作" in normalized:
                raise RuntimeError("详情页提示需要登录")

            title = self._extract_dom_title(body_text=normalized, item=item)
            court_text = _extract_dom_field(
                text=normalized,
                patterns=(r"(?:审理法院|法院)[:：]\s*([^\n]+)",),
            )
            document_number = _extract_dom_field(
                text=normalized,
                patterns=(r"(?:案号|文号)[:：]\s*([^\n]+)",),
            )
            judgment_date = _extract_dom_field(
                text=normalized,
                patterns=(
                    r"(?:裁判日期|判决日期)[:：]\s*([0-9]{4}[年\-/][0-9]{1,2}[月\-/][0-9]{1,2}日?)",
                    r"([0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日)",
                ),
            )
            case_digest = _build_dom_digest(normalized)
            content_text = normalized[: self.DOM_DETAIL_MAX_CHARS]

            return WeikeCaseDetail(
                doc_id_raw=item.doc_id_raw,
                doc_id_unquoted=item.doc_id_unquoted,
                detail_url=item.detail_url,
                search_id=item.search_id,
                module=item.module,
                title=title,
                court_text=court_text,
                document_number=document_number,
                judgment_date=judgment_date,
                case_digest=case_digest,
                content_text=content_text,
                raw_meta={
                    "detail_source": "playwright_dom_fallback",
                    "fallback_errors": errors[:4],
                },
            )
        except Exception as exc:
            _record_detail_event(
                session=session,
                interface_name="dom_detail",
                method="GET",
                url=item.detail_url,
                success=False,
                error_code="DOM_DETAIL_ERROR",
                error_message=_compact_error(exc),
                request_summary={"doc_id": item.doc_id_unquoted or item.doc_id_raw},
                response_summary={"errors": errors[:3]},
            )
            errors.append(f"DOM兜底异常: {_compact_error(exc)}")
            return None

    @classmethod
    def _extract_dom_title(cls, *, body_text: str, item: WeikeSearchItem) -> str:  # pragma: no cover
        title = extract_dom_field(
            text=body_text,
            patterns=(
                r"(?:标题|案由)[:：]\s*([^\n]{4,120})",
                r"([^\n]{6,120}?(?:判决书|裁定书|调解书))",
            ),
        )
        if title:
            return title
        if item.title_hint:
            return str(item.title_hint)
        return str(item.doc_id_unquoted or item.doc_id_raw)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _detail_doc_id_candidates(item: WeikeSearchItem) -> list[str]:  # pragma: no cover
    return detail_doc_id_candidates(item)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _compact_error(exc: Exception, *, max_len: int = 120) -> str:  # pragma: no cover
    return compact_error(exc, max_len=max_len)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _build_download_filename(detail: WeikeCaseDetail) -> str:  # pragma: no cover
    return build_download_filename(detail)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _html_to_text(html_content: str) -> str:  # pragma: no cover
    return html_to_text(html_content)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _normalize_dom_text(text: str) -> str:  # pragma: no cover
    return normalize_dom_text(text)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _extract_dom_field(*, text: str, patterns: tuple[str, ...]) -> str:  # pragma: no cover
    return extract_dom_field(text=text, patterns=patterns)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _build_dom_digest(text: str) -> str:  # pragma: no cover
    return build_dom_digest(text)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _summarize_meta_payload(payload: dict[str, Any] | None) -> dict[str, Any]:  # pragma: no cover
    return summarize_meta_payload(payload)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _summarize_html_payload(payload: dict[str, Any] | None) -> dict[str, Any]:  # pragma: no cover
    return summarize_html_payload(payload)


# ↓↓ 由 WeikeDocumentMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _record_detail_event(
    *,
    session: WeikeSession,
    interface_name: str,
    method: str = "",
    url: str = "",
    status_code: int | None = None,
    duration_ms: int = 0,
    success: bool,
    error_code: str = "",
    error_message: str = "",
    request_summary: object = None,
    response_summary: object = None,
) -> None:
    LegalResearchTaskEventService.record_event(
        task_id=getattr(session, "task_id", ""),
        stage="detail",
        source="dom" if interface_name == "dom_detail" else "api",
        interface_name=interface_name,
        method=method,
        url=url,
        status_code=status_code,
        duration_ms=duration_ms,
        success=success,
        error_code=error_code,
        error_message=error_message,
        request_summary=request_summary,
        response_summary=response_summary,
    )
