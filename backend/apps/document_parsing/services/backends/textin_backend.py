"""TextinParse API 后端实现

基于 xparse-client SDK，与 MinerU 后端平级，复用同一套 DocumentParsingTask / Admin / API 体系。
SDK 内部使用 httpx，与仓库风格一致。

流程（异步路径，由 Django-Q worker 调用）：
    create_job(file) → job_id
    → 轮询 get_job(job_id) 直到终态
    → 下载 result_url 的 JSON（ParseResponse 结构）
    → 转换为 ParsedDocument

配置了回调（见 ``services/callback_config.py``）时，上面第 2 步起的轮询/下载
改由 `/api/v1/document-parsing/webhook/textin` 在云端完成后触发；本后端只负责
create_job 并随即返回，worker 不再占着队列槽位空转。
"""

import json
import logging
import tempfile
import time
from pathlib import Path
from typing import Any, cast

import httpx
import xparse_client as xc

from apps.core.http.safe_outbound import OutboundGuardError, ValidatedTarget, download_to_path, validate_public_target
from apps.core.models import DocumentParseProvider
from apps.core.services.document_parse_provider_service import ParseProviderService
from apps.document_parsing.exceptions import (
    DocumentParsingError,
    FileFormatNotSupportedError,
    ParsingTimeoutError,
    TextinAPIError,
)
from apps.document_parsing.protocols.document_parser_protocol import (
    ParsedDocument,
    PendingCallback,
    TextExtractionResult,
)
from apps.document_parsing.services.backends._page_artifacts import (
    clean_page_artifacts,
    collect_header_texts,
    strip_markdown_emphasis,
)
from apps.document_parsing.services.block_builder import attach_blocks
from apps.document_parsing.services.credential_pool import (
    REASON_AUTH,
    CredentialPool,
    failure_reason_of_active_exception,
    get_credential_pool,
    pages_from_metadata,
)

logger = logging.getLogger(__name__)


class TextinBackend:
    """TextinParse API 后端

    通过 TextinParse 云服务（xparse-client SDK）解析文档，支持
    PDF / DOC / DOCX / PPT / PPTX / XLS / XLSX / 图片 / OFD / RTF / HTML / CSV / TXT 等格式。
    凭证来自「解析平台」管理页（DocumentParseProvider），多凭证自动轮询、
    每凭证并发上限 + 失败冷却（见 credential_pool）。
    """

    # 本后端对应的平台服务类型（DocumentParseProvider.ProviderType）
    provider_type: str = "textin"

    # 固定的配置（不需要用户管理）
    POLL_INTERVAL = 2  # 轮询间隔（秒）
    POLL_TIMEOUT = 300  # 轮询总超时（秒）
    HTTP_TIMEOUT = 30  # 单次 HTTP 请求超时（秒）
    RESULT_DOWNLOAD_TIMEOUT = 60  # 结果文件下载超时（秒）
    RESULT_DOWNLOAD_ATTEMPTS = 3
    #: 结果 JSON 下载字节上限（流式累计，超限即刻中止；B-INJ-08）。
    RESULT_DOWNLOAD_MAX_BYTES = 200 * 1024 * 1024

    # PDF 解析模式（Textin 引擎参数，透传为 config.config.engine_params.parse_mode）
    # 'scan' = 把 PDF 当图片做整页 OCR；'auto' = 电子档直接抽取文字层。
    # 业务口径是质量优先（用户明确要求「所有 PDF 都 OCR」），所以显式传 scan：
    # 服务端默认值恰好也是 scan，但显式声明才不怕默认值变更，也不会被误改成 auto。
    PDF_PARSE_MODE = "scan"

    # 后端能力声明：云端后端含 HTTP 上传 + 轮询，阻塞时间长，需异步执行
    requires_async_execution: bool = True

    def __init__(
        self,
        app_id: str | None = None,
        secret_code: str | None = None,
        *,
        timeout: int = HTTP_TIMEOUT,
        provider: Any = None,
    ):
        """初始化 TextinParse 后端

        Args:
            app_id: 显式提供的 TextinParse App ID（与 secret_code 配套）。
            secret_code: 显式提供的 TextinParse Secret Code。
            timeout: SDK HTTP 请求超时时间（秒）
            provider: DocumentParseProvider 实例；不传时按类型自动选择优先级最高的启用平台。
        """
        if app_id and secret_code:
            # 显式覆盖：单凭证直用。无平台归属 → 池是纯进程内状态（不读写跨进程账本）
            self._pool: CredentialPool = CredentialPool([f"{app_id}|{secret_code}"], 0)
            provider_name = "__explicit_textin"
        else:
            resolved = provider or ParseProviderService.get_provider(self.provider_type)
            if resolved is None:
                raise ValueError(
                    "未配置 TextinParse 解析平台。"
                    "请在「解析平台」管理页新增 TextinParse 平台并填写凭证"
                    "（http://127.0.0.1:8002/admin/core/documentparseprovider/）"
                )
            valid_creds: list[str] = []
            for cred in resolved.parsed_credentials():
                if DocumentParseProvider.split_textin_credential(cred):
                    valid_creds.append(cred)
            if not valid_creds:
                raise ValueError("TextinParse 解析平台未填写有效凭证。每行格式：app_id|secret_code（管道符分隔）")
            self._pool = get_credential_pool(
                provider_key=str(resolved.name),
                credentials=valid_creds,
                concurrency_per_key=resolved.concurrency_per_key,
            )
            provider_name = str(resolved.name)

        self.timeout = timeout
        self._client: xc.XParseClient | None = None  # 由 parse_document 按占用凭证构建
        self._provider_name = provider_name

        logger.info(
            "初始化 TextinParse 后端: provider=%s keys=%d limit=%d timeout=%ds",
            self._provider_name,
            len(self._pool.credentials),
            self._pool.limit,
            self.timeout,
        )

    def _build_client(self, app_id: str, secret_code: str) -> xc.XParseClient:
        """用指定凭证构建 SDK 客户端。

        Raises:
            TextinAPIError: SDK 初始化失败
        """
        try:
            return xc.XParseClient(
                app_id=app_id,
                secret_code=secret_code,
                timeout=float(self.timeout),
            )
        except xc.XParseClientError as e:
            raise TextinAPIError(f"初始化 TextinParse SDK 失败: {e}") from e

    def parse_document(
        self,
        file_path: str,
        file_type: str = "pdf",
        extract_tables: bool = True,
        extract_images: bool = False,
        return_markdown: bool = False,
        **kwargs: Any,
    ) -> ParsedDocument:
        """通过 TextinParse API 解析文档

        Args:
            file_path: 文件路径
            file_type: 文件类型（用于校验，SDK 通过文件名后缀自动识别）
            extract_tables: 是否提取表格结构
            extract_images: 是否提取图片数据
            return_markdown: 是否返回 Markdown
            **kwargs: 其他参数（保留兼容性）

        Returns:
            ParsedDocument 解析结果
        """
        file_path_obj = Path(file_path)
        if not file_path_obj.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        start_time = time.time()
        logger.info("开始 TextinParse 解析: %s", file_path)

        # 每次解析任务占用一个凭证（app_id|secret_code），构建对应 SDK 客户端
        idx = self._pool.acquire()
        if idx is None:
            raise TextinAPIError("TextinParse 所有凭证仍在失败冷却中，请稍后重试")
        credential = self._pool.credentials[idx]
        pair = DocumentParseProvider.split_textin_credential(credential)
        if pair is None:
            # 凭证本身坏了（不是平台抖动）：按 auth 长冷却，否则每 30s 会重试同一把废凭证
            self._pool.release(idx, success=False, reason=REASON_AUTH)
            raise TextinAPIError(f"TextinParse 凭证格式不合法（应为 app_id|secret_code）: {credential!r}")
        app_id, secret_code = pair

        callback_url = str(kwargs.get("callback_url") or "").strip()
        if callback_url and not kwargs.get("callback_seed"):
            # seed 是回调验签的一半材料（另一半是我们的私钥），缺了就无法校验来源；
            # 静默退回轮询比「回调建了但收不到校验不了」更安全
            logger.warning("TextinParse 收到 callback_url 但缺少 callback_seed，本次回退轮询: %s", file_path)
            callback_url = ""

        success = False
        # 配额记账口径是「本次实际处理了多少页」，同步路径解析完才知道，回调路径不知道就记 0
        pages = 0
        try:
            # 客户端构造也在 try 内：SDK 构造抛错时 finally 仍会 release 槽位并记失败冷却
            self._client = self._build_client(app_id, secret_code)
            # 1. 创建异步解析任务（带回调时由云端完成后推送结果）
            job_id = self._create_job(file_path_obj, extract_tables=extract_tables, webhook=callback_url or None)

            if callback_url:
                # 回调路径：任务已提交，立即返回。凭证视为占用成功（提交本身成功了），
                # 后续的云端失败由回调侧记到任务记录上。
                logger.info("TextinParse 任务已提交，等待回调: %s (job_id=%s)", file_path, job_id)
                success = True
                return ParsedDocument(
                    text="",
                    markdown=None,
                    metadata={"job_id": job_id},
                    parse_method="textin",
                    pending_callback=PendingCallback(provider=self.provider_type, job_id=job_id),
                )

            # 2. 轮询任务直到终态
            job_result = self._poll_job(job_id)

            # 3. 下载并解析结果
            parsed = self._parse_result(
                job_result,
                return_markdown=return_markdown,
                extract_images=extract_images,
            )
            pages = pages_from_metadata(parsed.metadata)

            duration = time.time() - start_time
            logger.info(
                "TextinParse 解析完成: %s (%.2fs, %d 字符)",
                file_path,
                duration,
                len(parsed.text),
            )

            success = True
            return parsed

        except (TextinAPIError, ParsingTimeoutError, FileFormatNotSupportedError):
            raise
        except xc.XParseClientError as e:
            logger.error("TextinParse 解析失败: %s - %s", file_path, str(e))
            raise self._wrap_sdk_error(e) from e
        except Exception as e:
            logger.error("TextinParse 解析失败: %s - %s", file_path, str(e))
            raise TextinAPIError(f"TextinParse 解析失败: {e}") from e
        finally:
            self._client = None
            # 失败档位按真实异常判定（401/403→auth，429/额度→quota，其余→transient）：
            # 额度耗尽的凭证必须冷却到下一个重置点，不能被当成「等 30s 就好」。
            self._pool.release(
                idx,
                success=success,
                reason=failure_reason_of_active_exception(),
                pages=pages,
            )

    def extract_text(
        self,
        file_path: str,
        max_length: int | None = None,
        **kwargs: Any,
    ) -> TextExtractionResult:
        """提取文档纯文本

        Args:
            file_path: 文件路径
            max_length: 最大文本长度

        Returns:
            TextExtractionResult 提取结果
        """
        try:
            parsed = self.parse_document(
                file_path=file_path,
                extract_tables=False,
                extract_images=False,
                return_markdown=False,
                **kwargs,
            )

            text = parsed.text
            if max_length and len(text) > max_length:
                text = text[:max_length]

            return TextExtractionResult(
                text=text,
                success=True,
                method="textin",
                metadata=parsed.metadata,
            )

        except Exception as e:
            logger.error("TextinParse 文本提取失败: %s - %s", file_path, str(e))
            return TextExtractionResult(
                text="",
                success=False,
                method="textin",
                metadata={"error": str(e)},
            )

    def get_supported_formats(self) -> list[str]:
        """获取支持的文件格式

        TextinParse 支持的格式比 MinerU 更广，包含 OFD / RTF / HTML / CSV / TXT。
        """
        return [
            "pdf",
            "doc",
            "docx",
            "ppt",
            "pptx",
            "xls",
            "xlsx",
            "jpg",
            "jpeg",
            "png",
            "bmp",
            "gif",
            "tiff",
            "webp",
            "ofd",
            "rtf",
            "html",
            "csv",
            "txt",
        ]

    # ── 回调路径的公开入口 ────────────────────────────────────

    def parse_result_from_url(
        self,
        result_url: str,
        *,
        return_markdown: bool = True,
        extract_images: bool = False,
        job_id: str = "",
    ) -> ParsedDocument:
        """从结果 JSON 地址构建 ParsedDocument（回调路径用，不需要占凭证建 job）。

        ``_parse_result`` 只用到 ``JobStatusResponse`` 的 ``result_url`` / ``job_id``
        / ``file_id`` 三个字段，所以这里构造一个仅含前两者的终态响应，
        解析逻辑（元素抽取、页眉清理、块构建）完全复用。
        """

        job_result = xc.JobStatusResponse(job_id=job_id or "", status="completed", result_url=result_url)
        return self._parse_result(
            job_result,
            return_markdown=return_markdown,
            extract_images=extract_images,
        )

    def fetch_job(self, job_id: str) -> xc.JobStatusResponse:
        """查询任务终态（回调没带 result_url 时回查用）。

        凭证处理与 ``parse_document`` 一致：从池里占一个，用完释放，失败计入冷却。
        """

        idx = self._pool.acquire()
        if idx is None:
            raise TextinAPIError("TextinParse 所有凭证仍在失败冷却中，请稍后重试")
        pair = DocumentParseProvider.split_textin_credential(self._pool.credentials[idx])
        if pair is None:
            # 凭证本身坏了（不是平台抖动）：按 auth 长冷却，否则每 30s 会重试同一把废凭证
            self._pool.release(idx, success=False, reason=REASON_AUTH)
            raise TextinAPIError("TextinParse 凭证格式不合法（应为 app_id|secret_code）")

        success = False
        try:
            # 客户端构造也在 try 内：SDK 构造抛错时 finally 仍会 release 槽位并记失败冷却
            self._client = self._build_client(*pair)
            result = self._poll_job(job_id)
            success = True
            return result
        finally:
            self._client = None
            # 回查不额外计入页数：页数在 parse_document 提交并解析结果时已经记过，重复记会双算额度
            self._pool.release(idx, success=success, reason=failure_reason_of_active_exception())

    # ── 内部方法 ──────────────────────────────────────────────

    def _create_job(self, file_path: Path, *, extract_tables: bool = True, webhook: str | None = None) -> str:
        """创建异步解析任务

        Args:
            file_path: 文件路径
            extract_tables: 是否提取表格结构
            webhook: 完成回调 URL；None 表示由调用方轮询（原路径）

        Returns:
            job_id 任务 ID

        Raises:
            TextinAPIError: 任务创建失败
            FileFormatNotSupportedError: 不支持的文件格式
        """
        client = self._client
        if client is None:
            raise TextinAPIError("TextinParse 客户端未初始化，请先通过 parse_document 解析")
        try:
            # 构建 Capabilities 配置
            capabilities = xc.Capabilities(
                include_table_structure=extract_tables,
                pages=True,
                title_tree=True,
                table_view="markdown",
            )
            config = xc.ParseConfig(
                capabilities=capabilities,
                # parse_mode 属于 "provider=textin" 的引擎级参数：REST 文档和
                # parse-async OpenAPI 都把它放在 config.config.engine_params 下
                # （SDK 的 EngineConfig 顶层没有 parse_mode 字段，直接写会被
                # pydantic 静默丢弃）。只对 PDF 有意义，图片本身就是 scan。
                config=(
                    xc.EngineConfig(force_engine="textin", engine_params={"parse_mode": self.PDF_PARSE_MODE})
                    if file_path.suffix.lower() == ".pdf"
                    else None
                ),
            )

            with open(file_path, "rb") as f:
                job_response = client.parse.create_job(
                    file=f,
                    filename=file_path.name,
                    config=config,
                    webhook=webhook,
                )

            job_id: str = str(job_response.job_id)
            logger.info(
                "TextinParse 任务已创建: %s (job_id=%s)",
                file_path.name,
                job_id,
            )
            return job_id

        except xc.XParseClientError as e:
            raise self._wrap_sdk_error(e) from e

    def _poll_job(self, job_id: str) -> xc.JobStatusResponse:
        """轮询任务状态直到终态

        与 SDK 内置的 wait_job 相比，这里显式处理 partial_completed / stopped / deleted
        等终态（SDK 的 wait_job 只认 completed/failed，其他终态会一直轮询到超时）。

        Args:
            job_id: 任务 ID

        Returns:
            JobStatusResponse 终态响应

        Raises:
            ParsingTimeoutError: 轮询超时
            TextinAPIError: 任务失败
        """
        client = self._client
        if client is None:
            raise TextinAPIError("TextinParse 客户端未初始化，请先通过 parse_document 解析")
        start_time = time.time()

        while True:
            elapsed = time.time() - start_time
            if elapsed > self.POLL_TIMEOUT:
                raise ParsingTimeoutError(f"任务超时 ({self.POLL_TIMEOUT}秒): job_id={job_id}")

            try:
                result = client.parse.get_job(job_id=job_id)
            except xc.XParseClientError as e:
                raise self._wrap_sdk_error(e) from e

            status = result.status

            if status == "completed":
                logger.info("TextinParse 任务完成: %s", job_id)
                return result

            if status == "partial_completed":
                # 部分完成，仍然返回可用的结果
                logger.info(
                    "TextinParse 任务部分完成: %s (error_message=%s)",
                    job_id,
                    result.error_message,
                )
                return result

            if status in ("failed", "stopped", "deleted"):
                err_msg = result.error_message or "未知错误"
                raise TextinAPIError(
                    f"任务失败 (status={status}): {err_msg}",
                )

            # pending / running / 其他非终态 — 继续轮询
            logger.debug(
                "任务进行中: job_id=%s (status=%s, elapsed=%.1fs)",
                job_id,
                status,
                elapsed,
            )
            time.sleep(self.POLL_INTERVAL)

    def _validate_result_target(self, url: str) -> ValidatedTarget:
        """结果 URL 出站校验：仅 https + 全部解析地址为公网 IP（B-INJ-08）。

        可选域名白名单 ``DOCUMENT_PARSE_RESULT_ALLOWED_HOSTS`` 在公网 IP 校验
        之上再加一层「只允许已知云平台域名」（空 = 不限制域名）。
        """
        from apps.document_parsing.services.callback_config import result_download_allowed_hosts

        return validate_public_target(url, schemes=("https",), allowed_hosts=result_download_allowed_hosts())

    def _download_result_json(self, result_url: str) -> dict[str, Any]:
        """安全流式下载结果 JSON 到临时文件后解析（不整包入内存；B-INJ-08）。

        安全约束：只允许 https + 公网 IP（钉 IP）；每跳重定向重新校验；流式
        累计字节超 ``RESULT_DOWNLOAD_MAX_BYTES`` 即刻中止并清理半截文件。
        出站校验失败/超限不重试（重试只会撞同一目标）。

        注意：本下载不走共享 ``get_sync_http_client()``（它 ``follow_redirects=True``
        无法逐跳校验），按调用新建带 ``follow_redirects=False`` 的 httpx.Client（
        尊重环境代理，保留既有出网行为）。

        Raises:
            httpx.HTTPError: 下载失败（重试耗尽）
            ValueError: JSON 解析失败
        """
        for attempt in range(1, self.RESULT_DOWNLOAD_ATTEMPTS + 1):
            try:
                with tempfile.TemporaryDirectory() as tmp_dir:
                    result_path = Path(tmp_dir) / "result.json"
                    with httpx.Client(timeout=self.RESULT_DOWNLOAD_TIMEOUT, follow_redirects=False) as client:
                        download_to_path(
                            client,
                            result_url,
                            result_path,
                            validate=self._validate_result_target,
                            max_bytes=self.RESULT_DOWNLOAD_MAX_BYTES,
                            timeout=self.RESULT_DOWNLOAD_TIMEOUT,
                        )
                    with open(result_path, encoding="utf-8") as f:
                        payload = json.load(f)
                    if not isinstance(payload, dict):
                        raise ValueError(f"结果不是 JSON 对象: {type(payload).__name__}")
                    return cast("dict[str, Any]", payload)
            except OutboundGuardError:
                raise
            except httpx.HTTPError:
                if attempt == self.RESULT_DOWNLOAD_ATTEMPTS:
                    raise
                logger.warning("TextinParse 结果下载失败，准备重试 (%d/%d)", attempt, self.RESULT_DOWNLOAD_ATTEMPTS)
                time.sleep(attempt)
        raise TextinAPIError("TextinParse 结果下载失败：没有收到响应")

    def _parse_result(
        self,
        job_result: xc.JobStatusResponse,
        *,
        return_markdown: bool = False,
        extract_images: bool = False,
    ) -> ParsedDocument:
        """下载并解析结果

        Args:
            job_result: 终态任务响应（含 result_url）
            return_markdown: 是否返回 Markdown
            extract_images: 是否包含图片数据

        Returns:
            ParsedDocument 解析结果
        """
        if not job_result.result_url:
            raise TextinAPIError(
                f"任务完成但未返回 result_url (job_id={job_result.job_id})",
            )

        try:
            result_data = self._download_result_json(job_result.result_url)
        except httpx.HTTPError as e:
            raise TextinAPIError(f"下载结果文件失败: {e}") from e
        except OutboundGuardError as e:
            raise TextinAPIError(f"结果地址未通过出站安全校验或下载超限，已拒绝: {e}") from e
        except ValueError as e:
            raise TextinAPIError(f"解析结果 JSON 失败: {e}") from e

        # ParseResponse 结构：{markdown, elements, metadata, success_count, ...}
        markdown = result_data.get("markdown", "") or ""
        elements = result_data.get("elements", []) or []
        metadata = result_data.get("metadata", {}) or {}
        pages = result_data.get("pages", []) or []
        success_count = result_data.get("success_count", 0) or 0

        # 清理 markdown：删除 HTML 注释、独立数字行（页码）和已知页眉文本
        header_texts = collect_header_texts(elements, header_type="Header")
        markdown = clean_page_artifacts(markdown, exclude_lines=header_texts)

        # 提取纯文本：从 elements 拼接正文块（已排除 Footer 页码）
        text = self._extract_text_from_elements(elements)

        # fallback 到 markdown（去标记的简单处理，markdown 已清理页码）
        if not text and markdown:
            text = markdown

        # 可选 Markdown
        md_output = markdown if return_markdown else None

        # 元数据
        parsed_metadata: dict[str, Any] = {
            "task_id": None,  # 会在上层设置
            "job_id": job_result.job_id,
            "file_id": job_result.file_id,
            "success_count": success_count,
            "page_count": metadata.get("page_count", 0) if isinstance(metadata, dict) else 0,
            "has_images": extract_images
            and any(el.get("type") in ("image", "inline_object") for el in elements if isinstance(el, dict)),
            "element_count": len(elements),
        }
        layout = self._build_page_layout(elements=elements, pages=pages, page_count=parsed_metadata["page_count"])

        return attach_blocks(
            ParsedDocument(
                text=text,
                markdown=md_output,
                images=None,  # TextinParse 当前不导出本地图片文件
                metadata=parsed_metadata,
                parse_method="textin",
                layout=layout,
            )
        )

    def _build_page_layout(self, *, elements: list[Any], pages: list[Any], page_count: Any) -> dict[str, Any]:
        """保留 Textin 元素的页码、坐标和表格结构，供逐页拆分使用。"""
        page_map: dict[int, dict[str, Any]] = {}
        element_page_map: dict[str, int] = {}
        for page in pages:
            if not isinstance(page, dict):
                continue
            page_no = _positive_page_number(page.get("page_number"))
            if page_no is None:
                continue
            page_map[page_no] = {
                "page_no": page_no,
                "width": page.get("page_width"),
                "height": page.get("page_height"),
                "blocks": [],
                "text": "",
            }
            for element_id in page.get("element_ids") or []:
                element_page_map[str(element_id)] = page_no

        for element in elements:
            if not isinstance(element, dict):
                continue
            page_no = _positive_page_number(element.get("page_number"))
            if page_no is None:
                element_metadata = element.get("metadata")
                if isinstance(element_metadata, dict):
                    page_no = _positive_page_number(element_metadata.get("page_number"))
            if page_no is None:
                page_no = element_page_map.get(str(element.get("element_id") or ""))
            if page_no is None:
                continue

            page = page_map.setdefault(
                page_no, {"page_no": page_no, "width": None, "height": None, "blocks": [], "text": ""}
            )
            element_type = str(element.get("type") or "")
            element_text = self._get_element_text(element)
            block = {
                "type": element_type,
                "text": element_text,
                "bbox": element.get("coordinates") or (element.get("metadata") or {}).get("coordinates"),
                "table_structure": element.get("table_structure"),
            }
            page["blocks"].append(block)
            if element_type not in self._EXCLUDED_ELEMENT_TYPES and element_text:
                page["text"] = f"{page['text']}\n{element_text}".strip()

        total_pages = int(page_count or 0)
        for page_no in range(1, total_pages + 1):
            page_map.setdefault(page_no, {"page_no": page_no, "width": None, "height": None, "blocks": [], "text": ""})

        return {"page_count": total_pages or len(page_map), "pages": [page_map[key] for key in sorted(page_map)]}

    @classmethod
    def _get_element_text(cls, element: dict[str, Any]) -> str:
        text = str(element.get("text") or "").strip()
        if text:
            return strip_markdown_emphasis(text)
        table_structure = element.get("table_structure")
        if not isinstance(table_structure, dict):
            return ""
        values: list[str] = []

        def collect(value: Any) -> None:
            if isinstance(value, str):
                if value.strip():
                    values.append(value.strip())
                return
            if isinstance(value, dict):
                for nested in value.values():
                    collect(nested)
                return
            if isinstance(value, list):
                for nested in value:
                    collect(nested)

        collect(table_structure)
        return " ".join(values)

    # 正文类型：NarrativeText（正文段落）、Title（标题）
    # 明确排除：Footer（页脚/页码）、Header（页眉）等非正文类型
    #: 计入纯文本的元素类型。
    #:
    #: ⚠️ Table 必须在里面。此前只有 NarrativeText / Title，表格整类被排除，
    #: 导致 ``parsed.text`` 不含任何表格内容——与 MinerU 侧同构的静默丢数据
    #: 缺陷（MinerU 那边是表格块 ``text`` 恒为空、内容在 ``table_body``）。
    #: 法律卷宗的金额、账号、当事人清单大量在表格里，``auto`` 回落 Textin 时
    #: 这个 bug 会原样复现，两边的修复必须同时成立才有意义。
    #:
    #: 表格的文字由 ``_get_element_text`` 展开 ``table_structure`` 取出（该能力
    #: 早就写好，只是没被主路径调用）。Image / Figure 不计入：图片无文字，
    #: 其说明文字在单独的 caption 元素里（若引擎给出）。
    _TEXT_ELEMENT_TYPES = frozenset({"NarrativeText", "Title", "Table", "ListItem"})
    # 非正文元素类型（页眉页脚，fallback 路径排除）
    _EXCLUDED_ELEMENT_TYPES = frozenset({"Footer", "Header"})

    def _extract_text_from_elements(self, elements: list[Any]) -> str:
        """从 elements 列表提取纯文本（排除页眉页脚，含表格）

        TextinParse 元素类型参考 xparse-client parse.py 及实测：
        - NarrativeText / Title：正文和标题，保留
        - Table：表格，展开 ``table_structure`` 取单元格文字
          （逐字不保留行列结构；需要结构的下游读 ``blocks`` / ``markdown``）
        - Footer：页脚（通常为页码），排除
        - Header：页眉，排除
        - Image：无文字，不计入

        Args:
            elements: ParseResponse.elements 列表（dict 形式）

        Returns:
            拼接后的纯文本（不含页眉页脚，但含表格正文）
        """
        if not elements:
            return ""

        texts: list[str] = []

        # 第一轮：只取正文/标题/表格类型，排除 Footer（页脚）和 Header（页眉）。
        # 走 ``_get_element_text`` 而不是直接读 ``el["text"]``：表格的正文在
        # ``table_structure`` 里，``text`` 是空的。
        for el in elements:
            if not isinstance(el, dict):
                continue
            el_type = el.get("type")
            if el_type in self._TEXT_ELEMENT_TYPES:
                el_text = self._get_element_text(el)
                if el_text:
                    texts.append(el_text)

        # fallback：如果没拿到任何正文块，取所有非 Footer/Header 且有 text 的元素
        # （避免完全无输出，但仍排除页眉页脚）
        if not texts:
            for el in elements:
                if not isinstance(el, dict):
                    continue
                if el.get("type") in self._EXCLUDED_ELEMENT_TYPES:
                    continue
                el_text = el.get("text", "")
                if el_text:
                    texts.append(strip_markdown_emphasis(el_text))

        return "\n".join(texts)

    def _wrap_sdk_error(self, error: xc.XParseClientError) -> DocumentParsingError:
        """将 SDK 异常映射为项目内部异常

        Args:
            error: xparse_client SDK 抛出的异常

        Returns:
            项目内部的 DocumentParsingError 子类
        """
        message = str(error)

        if isinstance(error, xc.AuthenticationError):
            return TextinAPIError(f"TextinParse 认证失败: {message}")
        if isinstance(error, xc.InsufficientBalanceError):
            return TextinAPIError(f"TextinParse 余额不足: {message}")
        if isinstance(error, xc.PasswordProtectedError):
            return TextinAPIError(f"TextinParse 文件密码保护: {message}")
        if isinstance(error, xc.CorruptedFileError):
            return TextinAPIError(f"TextinParse 文件损坏: {message}")
        if isinstance(error, xc.UnsupportedFileTypeError):
            return FileFormatNotSupportedError(f"TextinParse 不支持的文件格式: {message}")
        if isinstance(error, xc.FileSizeError):
            return TextinAPIError(f"TextinParse 文件过大: {message}")
        if isinstance(error, xc.RateLimitError):
            return TextinAPIError(f"TextinParse 限流: {message}")
        if isinstance(error, xc.RequestTimeoutError):
            return ParsingTimeoutError(f"TextinParse 请求超时: {message}")
        if isinstance(error, xc.APIError):
            return TextinAPIError(f"TextinParse API 调用失败: {message}")
        if isinstance(error, xc.ConfigurationError):
            return TextinAPIError(f"TextinParse SDK 配置错误: {message}")

        return TextinAPIError(f"TextinParse 解析失败: {message}")


# ↓↓ 由 TextinBackend 下沉的模块级纯函数（四层架构静态方法棘轮）
def _positive_page_number(value: Any) -> int | None:
    try:
        page_no = int(value)
    except (TypeError, ValueError):
        return None
    return page_no if page_no > 0 else None
