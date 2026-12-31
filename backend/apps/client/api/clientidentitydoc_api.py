import logging
import re
from typing import Any

from asgiref.sync import sync_to_async
from ninja import File, Router
from ninja.files import UploadedFile

from apps.client.schemas import BindMergedDocIn, IdentityDocDetailOut, IdentityRecognizeOut, MergeIdCardManualIn
from apps.core.exceptions import ValidationException
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.llm.egress_policy import is_local_provider_for_model
from apps.core.services.storage_service import validate_upload

logger = logging.getLogger(__name__)

router = Router()

# 安全审计 b-0081-f1：识别入口上传闸门，扩展名同 admin accept，上限同 save_uploaded_file（20MB）。
RECOGNIZE_ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".pdf"})
RECOGNIZE_MAX_SIZE_BYTES: int = 20 * 1024 * 1024

# 安全审计 059-be-client-3：合并身份证 PDF 只允许 id_card_merge/pdf.py 生成的
# ``client_id_cards/merged_<12位hex>.pdf``；其它路径（他人证件、任意 media 文件）一律拒绝。
_MERGED_ID_CARD_PATH_RE = re.compile(r"^client_id_cards/merged_[0-9a-f]{12}\.pdf$")


def _get_identity_doc_service() -> Any:
    """工厂函数：创建 ClientIdentityDocService 实例"""
    from apps.client.services import ClientIdentityDocService

    return ClientIdentityDocService()


def _get_identity_extraction_service() -> Any:
    """工厂函数：创建 IdentityExtractionService 实例"""
    from apps.client.services.identity_extraction.extraction_service import IdentityExtractionService

    return IdentityExtractionService()


def _get_id_card_merge_service() -> Any:
    """工厂函数：创建 IdCardMergeService 实例"""
    from apps.client.services.id_card_merge import IdCardMergeService

    return IdCardMergeService()


def _get_identity_doc_task_service() -> Any:
    """工厂函数：创建 IdentityDocTaskService 实例"""
    from apps.client.services.identity_doc_task_service import IdentityDocTaskService

    return IdentityDocTaskService()


def _identity_request_user(request: Any) -> Any:
    """提取认证用户（JWT 模式在 request.auth，Session 模式在 request.user）。"""
    return getattr(request, "auth", None) or getattr(request, "user", None)


def _is_merged_id_card_path(path: str) -> bool:
    """是否为身份证合并服务生成的 PDF 路径（``client_id_cards/merged_<12hex>.pdf``）。"""
    normalized = (path or "").strip().replace("\\", "/").lstrip("/")
    if normalized.startswith("media/"):
        normalized = normalized[len("media/") :]
    parts = [part for part in normalized.split("/") if part]
    if not parts or ".." in parts or "." in parts:
        return False
    return bool(_MERGED_ID_CARD_PATH_RE.match(normalized))


def _authorize_and_resolve_model(user: Any, model: str | None) -> str | None:
    """识别入口同步段：先校验 ``client.view_client``（与异步提交同口径），再过本地平台闸门。"""
    from apps.client.services.client_access_policy import ClientAccessPolicy

    ClientAccessPolicy().ensure_has_perm(user, "client.view_client", "无权限识别客户证件")
    return _resolve_recognize_model(model)


def _resolve_recognize_model(model: str | None) -> str | None:
    """识别入口的模型本地平台闸门（059-be-client-4）。

    同步识别端点接受客户端传入的 model，此前原样透传给 LLM，可绕过「自动外发仅限
    本机/私网平台」（仅 tasks.py 的到期日任务有该闸门）。复用 core egress_policy：
    非本地/未声明平台一律清空模型，退化为纯 OCR + 规则识别，不把证件文本外发。
    """
    candidate = (model or "").strip() or None
    if candidate is None:
        return None
    if is_local_provider_for_model(candidate):
        return candidate
    logger.warning(
        "证件识别外发已跳过（非本地平台模型）",
        extra={"model": candidate, "reason": "skipped_external"},
    )
    return None


def _is_temp_media_path(path: str, owner_id: Any) -> bool:
    """只接受当前用户自己的身份证合并临时目录（temp/{user_id}/）下的图片路径。

    临时图按上传者分目录存放（见 IdCardMergeService._save_temp_image），
    必须比对归属段，否则任一认证用户可凭他人 temp 路径读走并删除对方证件图。
    """
    normalized = (path or "").strip().lstrip("/")
    if normalized.startswith("media/"):
        normalized = normalized[len("media/") :]
    parts = [part for part in normalized.split("/") if part]
    if len(parts) < 3 or parts[0] != "temp" or ".." in parts:
        return False
    return owner_id is not None and parts[1] == str(owner_id)


@router.post("/identity-doc/recognize", response=IdentityRecognizeOut)
@rate_limit_from_settings("TASK", by_user=True)
async def recognize_identity_doc(  # pragma: no cover
    request: Any,
    file: UploadedFile = File(...),
    doc_type: str = "auto",
    model: str | None = None,
) -> IdentityRecognizeOut:
    """识别证件信息"""
    # 安全审计 059-be-client-4：权限校验与模型本地平台闸门都走 sync_to_async
    # （has_perm/LLMConfig 会查库，不能在事件循环里直接同步调用），且先于文件读取。
    user = _identity_request_user(request)
    normalized_model = await sync_to_async(_authorize_and_resolve_model)(user, model)
    # 安全审计 b-0081-f1：校验必须先于 read() 进内存（validate_upload 只读 name/size）。
    validate_upload(file, allowed_extensions=RECOGNIZE_ALLOWED_EXTENSIONS, max_size_bytes=RECOGNIZE_MAX_SIZE_BYTES)
    image_bytes = await sync_to_async(file.read)()  # 同步磁盘读移出事件循环线程
    service = _get_identity_extraction_service()
    normalized_doc_type = (doc_type or "").strip() or "auto"
    logger.info(
        "证件识别请求入参: doc_type=%s, model=%s, filename=%s",
        normalized_doc_type,
        normalized_model,
        getattr(file, "name", ""),
    )
    result = await sync_to_async(service.safe_extract)(
        image_bytes,
        normalized_doc_type,
        model=normalized_model,
        source_name=getattr(file, "name", None),
    )
    raw_text = result.get("raw_text") or ""
    return IdentityRecognizeOut(
        success=result["success"],
        doc_type=result["doc_type"],
        extracted_data=result["extracted_data"],
        confidence=result["confidence"],
        error=result.get("error"),
        raw_text=raw_text,
    )


@router.post("/clients/{client_id}/identity-docs")
def add_identity_doc(  # pragma: no cover
    request: Any,
    client_id: int,
    doc_type: str,
    file: UploadedFile = File(...),
) -> dict[str, Any]:
    """添加证件文档"""
    service = _get_identity_doc_service()
    identity_doc = service.add_identity_doc_from_upload(
        client_id=client_id,
        doc_type=doc_type,
        uploaded_file=file,
        user=_identity_request_user(request),
    )
    return {"success": True, "doc_id": identity_doc.id, "message": "证件文档添加成功"}


@router.post("/identity-docs/merge-id-card")
@rate_limit_from_settings("TASK", by_user=True)
def merge_id_card(  # pragma: no cover
    request: Any,
    front_image: UploadedFile = File(...),
    back_image: UploadedFile = File(...),
) -> dict[str, Any]:
    """自动检测并合并身份证正反面为 PDF"""
    service = _get_id_card_merge_service()
    result: dict[str, Any] = service.merge_id_card_with_detection(
        front_image, back_image, user=_identity_request_user(request)
    )
    return result


@router.post("/identity-docs/merge-id-card-direct")
@rate_limit_from_settings("TASK", by_user=True)
def merge_id_card_direct(  # pragma: no cover
    request: Any,
    front_image: UploadedFile = File(...),
    back_image: UploadedFile = File(...),
) -> dict[str, Any]:
    """直接合并已裁剪的身份证正反面为 PDF（前端已完成裁剪）"""
    service = _get_id_card_merge_service()
    result: dict[str, Any] = service.merge_id_card(front_image, back_image)
    return result


@router.post("/identity-docs/merge-id-card-manual")
@rate_limit_from_settings("TASK", by_user=True)
def merge_id_card_manual(  # pragma: no cover
    request: Any,
    data: MergeIdCardManualIn,
) -> dict[str, Any]:
    """手动指定四角坐标合并身份证"""
    owner_id = getattr(_identity_request_user(request), "id", None)
    for label, path in (("正面", data.front_image_path), ("反面", data.back_image_path)):
        if not _is_temp_media_path(path, owner_id):
            raise ValidationException(
                f"{label}图片路径不合法，请重新上传图片",
                code="INVALID_IMAGE_PATH",
                errors={"image_path": path},
            )
    service = _get_id_card_merge_service()
    result: dict[str, Any] = service.merge_id_card_manual(
        front_image_path=data.front_image_path,
        back_image_path=data.back_image_path,
        front_corners=data.front_corners,
        back_corners=data.back_corners,
    )
    return result


@router.post("/identity-docs/bind-merged")
def bind_merged_doc(  # pragma: no cover
    request: Any,
    data: BindMergedDocIn,
) -> dict[str, Any]:
    """将已合并的 PDF 绑定到当事人的证件记录"""
    # 空路径会让 service.add_identity_doc 跳过路径规范化与 client.change_client 权限校验，
    # 从而在任意 client 下创建空证件记录——入口直接拒绝。
    if not (data.pdf_path or "").strip():
        raise ValidationException("合并文档路径不能为空", code="INVALID_FILE_PATH", errors={"pdf_path": "不能为空"})
    # 安全审计 059-be-client-3：只接受本人刚生成的合并 PDF 路径，禁止把他人证件/
    # 任意 media 路径绑定到自己名下客户（会借媒体 ACL 歧义绕过负责人隔离）。
    if not _is_merged_id_card_path(data.pdf_path):
        raise ValidationException(
            "合并文档路径不合法，仅接受身份证合并生成的 PDF",
            code="INVALID_FILE_PATH",
            errors={"pdf_path": "路径不合法"},
        )
    doc_service = _get_identity_doc_service()
    result: dict[str, Any] = doc_service.bind_merged_doc_safe(
        client_id=data.client_id,
        doc_type=data.doc_type,
        file_path=data.pdf_path,
        user=_identity_request_user(request),
    )
    return result


@router.get("/identity-docs/{doc_id}", response=IdentityDocDetailOut)
def get_identity_doc(request: Any, doc_id: int) -> IdentityDocDetailOut:  # pragma: no cover
    """
    获取证件文档

    Args:
        request: HTTP 请求
        doc_id: 证件文档 ID

    Returns:
        证件文档信息
    """
    service = _get_identity_doc_service()
    # 安全审计 B-14：读取含 file_path/media_url，须有客户查看权限
    identity_doc = service.get_identity_doc(doc_id, user=_identity_request_user(request))

    return IdentityDocDetailOut(
        id=identity_doc.id,
        client_id=identity_doc.client_id,
        doc_type=identity_doc.doc_type,
        file_path=identity_doc.file_path,
        uploaded_at=identity_doc.uploaded_at,
        media_url=identity_doc.media_url,
    )


@router.delete("/identity-docs/{doc_id}")
def delete_identity_doc(request: Any, doc_id: int) -> dict[str, Any]:  # pragma: no cover
    """
    删除证件文档

    Args:
        request: HTTP 请求
        doc_id: 证件文档 ID

    Returns:
        操作结果
    """
    service = _get_identity_doc_service()
    service.delete_identity_doc(doc_id=doc_id, user=_identity_request_user(request))

    return {"success": True, "message": "证件文档删除成功"}


@router.post("/identity-doc/recognize/submit")
@rate_limit_from_settings("TASK", by_user=True)
def submit_recognize_task(  # pragma: no cover
    request: Any,
    file: UploadedFile = File(...),
    doc_type: str = "id_card",
) -> dict[str, Any]:
    """提交证件识别异步任务。

    安全修复：返回的 task_id 为 ClientIdentityDocParseTask 记录 id
    （响应形状不变），Django-Q 原始 id 不再对外暴露。
    """
    service = _get_identity_doc_task_service()
    result: dict[str, Any] = service.submit_recognize_task(
        uploaded_file=file,
        doc_type=doc_type,
        user=_identity_request_user(request),
    )
    return result


@router.get("/identity-doc/task/{task_id}")
def get_recognize_task_status(  # pragma: no cover
    request: Any,
    task_id: str,
) -> dict[str, Any]:
    """查询证件识别任务状态。

    安全修复：task_id 为记录 id（兼容存量 Q id），service 层先做归属
    校验（本人/管理员），无权或不存在一律 404，不泄露他人证件 OCR 结果。
    """
    service = _get_identity_doc_task_service()
    result: dict[str, Any] = service.get_task_status(task_id, user=_identity_request_user(request))
    return result
