"""API schemas and serializers."""

from __future__ import annotations

"""法院短信处理 Schemas"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, cast

from django.conf import settings
from pydantic import BaseModel, Field, field_validator

from apps.automation.services.sms.court_sms_document_reference_service import CourtSMSDocumentReferenceService


@dataclass
class SMSParseResult:
    """短信解析结果"""

    sms_type: str
    download_links: list[str]
    case_numbers: list[str]
    party_names: list[str]
    has_valid_download_link: bool


_USER_ALLOWED_SOURCE_CHANNELS = frozenset({"court_sms", "device_forwarder"})


class CourtSMSSubmitIn(BaseModel):
    """提交法院短信请求（网页卡片与登录态原生 App 共用 JWT 通道）"""

    content: str = Field(..., min_length=1, description="短信内容", json_schema_extra={})
    received_at: datetime | None = Field(
        None, description="收到时间,默认为当前时间", json_schema_extra={"example": "2025-12-14T10:30:00Z"}
    )
    digits: str | None = Field(None, description="手机号后四位（无私有插件机型必填：法院送达页要先过身份核验）")
    sender: str = Field("", max_length=64, description="发送方号码（可选，原生移动端自动上报时携带）")
    device: str = Field("", max_length=64, description="来源设备标识（可选，原生移动端自动上报时携带）")
    source_channel: str | None = Field(
        None,
        description="来源通道（可选，仅允许 court_sms / device_forwarder；缺省为 court_sms）",
    )

    @field_validator("content")
    @classmethod
    def validate_content(cls, v: str) -> str:
        """验证短信内容不能为空"""
        if not v or not v.strip():
            raise ValueError("短信内容不能为空")
        return v.strip()

    @field_validator("digits", mode="before")
    @classmethod
    def normalize_digits(cls, v: object) -> str | None:
        """允许粘贴带空格（"0 6 1 5"），但空值保持 None、不抛错。

        与 ``CourtSmsCollectIn.normalize_digits`` 同一口径（``mode="before"`` 才能在
        任何长度约束之前剥掉空格）。区别在于这里**可以为空**：本机有没有私有插件、
        正文里有没有一张网链接，只有到了 API 层才知道，schema 不该替用户提前拒绝。
        """
        code = "".join(ch for ch in str(v or "") if ch.isalnum())
        if not code:
            return None
        if len(code) != 4:
            raise ValueError("手机号后四位应是 4 位")
        return code

    @field_validator("source_channel", mode="before")
    @classmethod
    def normalize_source_channel(cls, v: object) -> str | None:
        """校验可选来源通道白名单（空值保持 None，回落到默认网页提交）。"""
        text = str(v or "").strip()
        if not text:
            return None
        if text not in _USER_ALLOWED_SOURCE_CHANNELS:
            raise ValueError("不支持的来源通道")
        return text


class CourtSMSDeviceSubmitIn(BaseModel):
    """手机短信转发器（设备通道）提交的法院短信。

    与用户通道的 ``CourtSMSSubmitIn`` 分离的理由：设备端没有用户会话、不能带 JWT，
    且需要承载审计字段（发送方号码 / 设备标识）。``content`` 上限与运营商单条短信
    拼接后的实际长度对齐，超长直接 422，避免公网端点被当成任意文本上传接口。
    """

    content: str = Field(..., min_length=1, max_length=4000, description="短信原文")
    received_at: datetime | None = Field(None, description="收到时间，省略则由服务器取当前时间")
    sender: str = Field("", max_length=64, description="发送方号码（用于白名单校验与审计日志）")
    device: str = Field("", max_length=64, description="设备标识（仅审计日志，如 android-14 备注名）")

    @field_validator("content")
    @classmethod
    def validate_content(cls, v: str) -> str:
        """短信原文不能是空白（单空格也会被下游解析器判为无内容）。"""
        if not v or not v.strip():
            raise ValueError("短信内容不能为空")
        return v.strip()


class CourtSMSMaterialSkipOut(BaseModel):
    """被跳过的材料（格式不支持 / 超限 / 落盘失败）"""

    name: str = Field(..., description="用户拖入时的原始文件名")
    reason: str = Field(..., description="跳过原因（直接展示给用户）")


class CourtSMSMaterialIntakeOut(BaseModel):
    """客户转交材料入库结果（POST /court-sms/upload 专用）"""

    saved: list[str] = Field(default_factory=list, description="已入库的文件名（按拖入顺序）")
    skipped: list[CourtSMSMaterialSkipOut] = Field(default_factory=list, description="被跳过的文件及原因")


class CourtSMSSubmitDataOut(BaseModel):
    """提交/重试成功后返回的短信记录信息（CourtSMSSubmitOut.data）"""

    id: int = Field(..., description="短信记录 ID")
    status: str = Field("", description="处理状态（pending 等）")
    created_at: datetime | None = Field(None, description="记录创建时间")
    materials: CourtSMSMaterialIntakeOut | None = Field(
        None, description="客户转交材料入库结果（仅文件通道返回，短信通道为 null）"
    )


class CourtSMSSubmitOut(BaseModel):
    """提交法院短信响应"""

    success: bool = Field(..., description="是否成功")
    data: CourtSMSSubmitDataOut = Field(..., description="短信记录信息")

    class Config:
        json_schema_extra: ClassVar = {
            "example": {"success": True, "data": {"id": 123, "status": "pending", "created_at": "2025-12-14T10:30:05Z"}}
        }


class CourtSMSDetailOut(BaseModel):
    """短信处理详情响应"""

    id: int = Field(..., description="短信记录ID")
    content: str = Field(..., description="短信内容")
    received_at: datetime = Field(..., description="收到时间")

    # 来源溯源
    source_channel: str | None = Field(None, description="来源通道")
    sender: str | None = Field(None, description="发送方号码（仅设备转发通道有值）")
    device_mark: str | None = Field(None, description="来源设备标识（仅设备转发通道有值）")

    # 解析结果
    sms_type: str | None = Field(None, description="短信类型")
    download_links: list[str] = Field(default_factory=list, description="下载链接列表")
    case_numbers: list[str] = Field(default_factory=list, description="案号列表")
    party_names: list[str] = Field(default_factory=list, description="当事人名称列表")

    # 处理状态
    status: str = Field(..., description="处理状态")
    error_message: str | None = Field(None, description="错误信息")
    retry_count: int = Field(..., description="重试次数")

    # 下载子任务状态（downloading 卡住时，ScraperTask 层的重试/报错比 SMS 早知道）
    download_task_status: str | None = Field(None, description="下载子任务状态（ScraperTask，无下载任务为 null）")
    download_task_error: str | None = Field(None, description="下载子任务最近一次错误信息")

    # 关联信息
    case: dict[str, Any] | None = Field(None, description="关联案件信息")
    documents: list[dict[str, Any]] = Field(default_factory=list, description="关联文书列表")

    # 通知结果
    feishu_sent_at: datetime | None = Field(None, description="飞书发送时间")
    feishu_error: str | None = Field(None, description="飞书发送错误")
    notification_results: dict[str, Any] | None = Field(None, description="多平台通知结果")

    # 时间戳
    created_at: datetime = Field(..., description="创建时间")
    updated_at: datetime = Field(..., description="更新时间")

    @classmethod
    def from_model(cls, obj: Any) -> CourtSMSDetailOut:
        """从 Django Model 创建 Schema"""
        references = CourtSMSDocumentReferenceService().collect(obj)
        return cls(
            id=cast(int, obj.id),
            content=obj.content,
            received_at=obj.received_at,
            source_channel=obj.source_channel or None,
            sender=obj.sender or None,
            device_mark=obj.device_mark or None,
            sms_type=obj.sms_type,
            download_links=obj.download_links,
            case_numbers=obj.case_numbers,
            party_names=obj.party_names,
            status=obj.status,
            error_message=obj.error_message,
            retry_count=obj.retry_count,
            download_task_status=obj.scraper_task.status if obj.scraper_task else None,
            download_task_error=obj.scraper_task.error_message if obj.scraper_task else None,
            case={"id": obj.case.id, "name": obj.case.name} if obj.case else None,
            documents=[
                {
                    "id": ref.court_document_id,
                    "name": ref.display_name,
                    "source": ref.source,
                    "download_url": cls._to_media_url(ref.file_path),
                }
                for ref in references
            ],
            feishu_sent_at=obj.feishu_sent_at,
            notification_results=obj.notification_results,
            feishu_error=obj.feishu_error,
            created_at=cast(Any, obj.created_at),
            updated_at=cast(Any, obj.updated_at),
        )

    @staticmethod
    def _to_media_url(file_path: str) -> str | None:
        if not file_path:
            return None

        path = Path(file_path)
        media_root = Path(settings.MEDIA_ROOT)
        if not path.is_absolute():
            path = media_root / path

        try:
            relative_path = path.resolve().relative_to(media_root.resolve())
        except ValueError:
            return None

        media_url = str(settings.MEDIA_URL).rstrip("/")
        return f"{media_url}/{relative_path.as_posix()}"

    class Config:
        from_attributes: bool = True
        json_encoders: ClassVar = {datetime: lambda v: v.isoformat() if v is not None else None}


class CourtSMSListOut(BaseModel):
    """短信列表项响应"""

    id: int = Field(..., description="短信记录ID")
    content: str = Field(..., description="短信内容(截取前100字符)")
    received_at: datetime = Field(..., description="收到时间")
    sms_type: str | None = Field(None, description="短信类型")
    status: str = Field(..., description="处理状态")
    case_name: str | None = Field(None, description="关联案件名称")
    source_channel: str | None = Field(None, description="来源通道（device_forwarder/court_sms/inbox/materials）")
    sender: str | None = Field(None, description="发送方号码（仅设备转发通道有值）")
    error_message: str | None = Field(None, description="失败/待人工原因摘要（无则 null）")
    has_documents: bool = Field(..., description="是否有关联文书")
    feishu_sent: bool = Field(..., description="是否已发送飞书通知")
    created_at: datetime = Field(..., description="创建时间")

    @classmethod
    def from_model(cls, obj: Any) -> CourtSMSListOut:
        """从 Django Model 创建 Schema"""
        return cls(
            id=cast(int, obj.id),
            content=obj.content[:100] + "..." if len(obj.content) > 100 else obj.content,
            received_at=obj.received_at,
            sms_type=obj.sms_type,
            status=obj.status,
            case_name=obj.case.name if obj.case else None,
            source_channel=obj.source_channel or None,
            sender=obj.sender or None,
            # 列表只给摘要：完整 error_message 可能很长（含 traceback 片段），
            # 前端行内只显示前 80 字，详情接口给全文。
            error_message=(obj.error_message or "")[:80] or None,
            has_documents=CourtSMSDocumentReferenceService().has_any_references(obj),
            feishu_sent=bool(obj.feishu_sent_at)
            or any(v.get("success", False) for v in (obj.notification_results or {}).values() if isinstance(v, dict)),
            created_at=cast(Any, obj.created_at),
        )

    class Config:
        from_attributes: bool = True
        json_encoders: ClassVar = {datetime: lambda v: v.isoformat() if v is not None else None}


class CourtSMSBatchDeleteIn(BaseModel):
    """批量删除短信请求"""

    ids: list[int] = Field(..., min_length=1, description="要删除的短信ID列表")


class CourtSMSBatchDeleteOut(BaseModel):
    """批量删除短信响应"""

    deleted: int = Field(..., description="删除数量")


class CourtSMSAbortOut(BaseModel):
    """终止并删除短信任务响应"""

    success: bool = Field(..., description="是否成功")
    data: dict[str, Any] = Field(..., description="清理摘要（删除的调度/队列任务数量等）")

    class Config:
        json_schema_extra: ClassVar = {
            "example": {
                "success": True,
                "data": {"id": 123, "removed_schedules": 1, "removed_queued_tasks": 2, "scraper_task_deleted": True},
            }
        }


class CourtSMSCopyDocsIn(BaseModel):
    """复制文书到系统剪贴板请求"""

    indexes: list[int] = Field(..., min_length=1, description="要复制的文书引用下标列表（详情 documents 数组的下标）")


class CourtSMSCopyDocsOut(BaseModel):
    """复制文书到系统剪贴板响应"""

    success: bool = Field(..., description="是否成功")
    copied: int = Field(0, description="实际落板的文件数")
    reason: str | None = Field(None, description="失败原因（unsupported = 后端非 macOS，前端可走浏览器剪贴板降级）")


class CourtSmsDocumentRenameIn(BaseModel):
    """重命名单个关联文书请求"""

    new_stem: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="新文件名主体（不含扩展名；不能为空、不能含扩展名点号）",
    )


class CourtSmsDocumentRenameOut(BaseModel):
    """重命名单个关联文书响应"""

    success: bool = Field(..., description="是否成功")
    message: str | None = Field(None, description="附加说明（如「文件名未变化」）")
    new_name: str | None = Field(None, description="重命名后的完整文件名（文件名未变化时为空）")


class CourtSMSAssignCaseIn(BaseModel):
    """手动指定案件请求"""

    case_id: int = Field(..., gt=0, description="案件ID", json_schema_extra={"example": 456})


class CourtSMSAssignCaseOut(BaseModel):
    """手动指定案件响应"""

    success: bool = Field(..., description="是否成功")
    data: dict[str, Any] = Field(..., description="更新后的短信信息")

    class Config:
        json_schema_extra: ClassVar = {
            "example": {
                "success": True,
                "data": {"id": 123, "status": "matching", "case": {"id": 456, "name": "广州市鸡鸡百货有限公司诉..."}},
            }
        }


# ============================================================================
# 手机号后四位代收（短信 + 后四位 → 过一张网身份核验 → 取文书）
# ============================================================================


class CourtSmsCollectCapabilityOut(BaseModel):
    """代收的能力口径：这台机型走 API 直连还是浏览器。"""

    mode: str = Field(..., description="api = 有插件，直连接口；browser = 无插件，用浏览器开送达页")
    plugins: bool = Field(..., description="是否装了私有插件（backend/plugins 子模块）")
    uses_browser: bool = Field(..., description="是否会用 Playwright 打开送达页（浏览器模式）")


class CourtSmsCollectIn(BaseModel):
    """短信 + 手机号后四位。"""

    content: str = Field(..., min_length=1, description="法院短信原文（含一张网送达链接）")
    digits: str = Field(..., min_length=4, max_length=4, description="手机号后四位（或证件号码后四位）")

    @field_validator("content")
    @classmethod
    def strip_content(cls, v: str) -> str:
        text = (v or "").strip()
        if not text:
            raise ValueError("短信内容不能为空")
        return text

    @field_validator("digits", mode="before")
    @classmethod
    def normalize_digits(cls, v: object) -> str:
        """允许粘贴进来带空格（"0 6 1 5"）。

        `mode="before"` 是必须的：字段上的 `min_length/max_length=4` 是 pydantic 的
        字符串约束，先于默认（after）校验器执行——不带空格归一化就会先被
        「最多 4 个字符」拦下，用户看到的是「字段太长」而不是我们要的提示。
        """
        code = "".join(ch for ch in str(v or "") if ch.isalnum())
        if len(code) != 4:
            raise ValueError("手机号后四位应是 4 位")
        return code


class CourtSmsCollectStartOut(BaseModel):
    """排队结果：拿 job_id 去轮询状态。"""

    job_id: str = Field(..., description="任务标识（GET /court-sms/collect/{job_id} 轮询）")
    mode: str = Field(..., description="预计取数方式：api / browser")


class CourtSmsCollectImportedOut(BaseModel):
    """成功入库的那条送达。"""

    sms_id: int = Field(..., description="CourtSMS 记录 ID（前端据此打开处理弹窗）")
    case_number: str = Field("", description="案号")
    court: str = Field("", description="法院")
    subject: str = Field("", description="收到的文书名（多份以顿号分隔）")


class CourtSmsCollectStatusOut(BaseModel):
    """代收任务状态（前端轮询用）。"""

    status: str = Field(..., description="queued / verifying / downloading / done / failed")
    mode: str = Field(..., description="实际取数方式：api / browser")
    message: str = Field("", description="一句话结果（失败原因或收取摘要）")
    imported: list[CourtSmsCollectImportedOut] = Field(default_factory=list, description="收进来的送达")
    skipped: list[str] = Field(default_factory=list, description="跳过的原因（如「已经收过」）")
    failed: list[str] = Field(default_factory=list, description="失败原因")
    updated_at: str = Field("", description="最后一次状态更新时间（ISO 8601）")
