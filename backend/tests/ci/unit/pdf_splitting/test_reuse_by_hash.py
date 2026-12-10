"""按 sha256 复用已算好的拆分任务（L5）。

存在理由：`find_reusable_job` 的旧口径是「同包 + 同名 + 同页数」，源码注释自己
写着「不唯一」——客户重发一份**同名同页数的新版 PDF**（内容变了、页数没变）时，
律师拿到的是上一版的 OCR / 分段正文。sha256 把「同一份文件」从「长得像」改成
按字节判定。本模块钉住四件事：

1. hash 不同 → 绝不复用；
2. hash 相同 → 命中，且 `summary_payload.reuse_basis` 明确写成 `sha256`；
3. 不传 hash → 退回旧口径，老客户端行为不变；
4. 链路的写侧真的存在这份 hash（附件元信息落盘时算、建任务时进 summary、
   查复用端点透传）。

全部测试数据（文件名 / PDF 正文）都是虚构的。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pymupdf as fitz
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.message_hub.services.manual_upload_service import save_upload_files_as_metas
from apps.pdf_splitting.api.pdf_splitting_api import find_reusable_pdf_split_job
from apps.pdf_splitting.models import PdfSplitJob, PdfSplitJobStatus, PdfSplitSourceType
from apps.pdf_splitting.services.job_service import PdfSplitJobService
from apps.testing.factories import LawyerFactory

pytestmark = pytest.mark.django_db

#: 两个虚构的 sha256：旧版 / 新版客户材料
_SHA_OLD = "a" * 64
_SHA_NEW = "b" * 64

#: create_job 的两个任务提交入口，测试一律 patch 掉（否则真的往队列里塞任务）
_SUBMIT_PATH = "apps.pdf_splitting.services.job_service.build_task_submission_service"
_STAGE_SUBMIT_PATH = "apps.pdf_splitting.services.split.two_stage.build_task_submission_service"


@pytest.fixture(autouse=True)
def _isolated_media_root(tmp_path: Path, settings: Any) -> Path:
    """MEDIA_ROOT 钉到临时目录：create_job 会真的落盘源文件副本。"""
    settings.MEDIA_ROOT = tmp_path / "media"
    return tmp_path


def _make_pdf(path: Path, *, pages: int = 1) -> Path:
    """生成一份真实的、可被 pymupdf 打开的最小 PDF。"""
    doc = fitz.open()
    for index in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"page {index + 1}")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    doc.close()
    return path


def _make_job(
    *,
    name: str = "客户材料.pdf",
    pages: int = 5,
    source_sha256: str | None = None,
    status: str = PdfSplitJobStatus.COMPLETED,
    created_by: Any = None,
    pack_message_id: int | None = None,
) -> PdfSplitJob:
    summary: dict[str, Any] = {}
    if source_sha256:
        summary["source_sha256"] = source_sha256
    return PdfSplitJob.objects.create(
        id=uuid4(),
        source_type=PdfSplitSourceType.UPLOAD,
        source_original_name=name,
        pack_message_id=pack_message_id,
        status=status,
        total_pages=pages,
        created_by=created_by,
        summary_payload=summary,
    )


def _service() -> PdfSplitJobService:
    return PdfSplitJobService()


class TestFindReusableJobByHash:
    """`find_reusable_job` 的 hash 判据与旧口径的向后兼容。"""

    def test_同包同名同页数但hash不同不复用(self) -> None:
        """这正是旧口径的漏洞：内容换了一版，不能把上一版的正文交给律师。"""
        owner = LawyerFactory()
        _make_job(source_sha256=_SHA_OLD, created_by=owner, pack_message_id=42)

        found = _service().find_reusable_job(
            source_name="客户材料.pdf",
            total_pages=5,
            user=owner,
            pack_message_id=42,
            source_sha256=_SHA_NEW,
        )

        assert found is None

    def test_hash相同命中并写明复用依据(self) -> None:
        owner = LawyerFactory()
        job = _make_job(source_sha256=_SHA_OLD, created_by=owner, pack_message_id=42)

        found = _service().find_reusable_job(
            source_name="客户材料.pdf",
            total_pages=5,
            user=owner,
            pack_message_id=42,
            source_sha256=_SHA_OLD,
        )

        assert found is not None and found.pk == job.pk
        assert found.summary_payload["reuse_basis"] == "sha256"
        # 依据要落库：前端拿任务后还会用详情 / 轮询再读一次 summary
        job.refresh_from_db()
        assert job.summary_payload["reuse_basis"] == "sha256"
        # 原有摘要键不能被复用记账挤掉
        assert job.summary_payload["source_sha256"] == _SHA_OLD

    def test_hash命中不校验文件名(self) -> None:
        """同一份文件改名后重传也该复用：内容判据下文件名不再有意义。"""
        owner = LawyerFactory()
        job = _make_job(name="旧名_客户材料.pdf", source_sha256=_SHA_OLD, created_by=owner)

        found = _service().find_reusable_job(
            source_name="新名_客户材料.pdf",
            user=owner,
            source_sha256=_SHA_OLD,
        )

        assert found is not None and found.pk == job.pk

    def test_不传hash退回同名同页数旧口径(self) -> None:
        owner = LawyerFactory()
        job = _make_job(source_sha256=_SHA_OLD, created_by=owner, pack_message_id=42)

        found = _service().find_reusable_job(
            source_name="客户材料.pdf",
            total_pages=5,
            user=owner,
            pack_message_id=42,
        )

        assert found is not None and found.pk == job.pk
        assert found.summary_payload["reuse_basis"] == "name+pages"

    def test_未出结果的任务hash相同也不复用(self) -> None:
        """hash 只回答「是不是同一份文件」，不回答「算完没有」。"""
        owner = LawyerFactory()
        _make_job(
            source_sha256=_SHA_OLD,
            created_by=owner,
            status=PdfSplitJobStatus.PROCESSING,
        )

        found = _service().find_reusable_job(source_name="客户材料.pdf", user=owner, source_sha256=_SHA_OLD)

        assert found is None


class TestReusableEndpointPassesHash:
    """`GET /reusable-job` 的 `source_sha256` 查询参数必须透传到服务层。"""

    def test_端点透传hash(self) -> None:
        owner = LawyerFactory()
        job = _make_job(source_sha256=_SHA_OLD, created_by=owner, pack_message_id=42)
        request = SimpleNamespace(user=owner)

        assert find_reusable_pdf_split_job(request, "客户材料.pdf", 5, 42, _SHA_NEW) is None

        hit = find_reusable_pdf_split_job(request, "客户材料.pdf", 5, 42, _SHA_OLD)
        assert hit is not None and hit.job_id == str(job.id)
        assert hit.summary["reuse_basis"] == "sha256"


class TestCreateJobStoresSourceHash:
    """`create_job` 把 hash 写进 summary_payload —— 没有它，hash 判据永远 miss。"""

    def test_create_job落summary(self, tmp_path: Path) -> None:
        pdf = _make_pdf(tmp_path / "客户材料.pdf")
        upload = SimpleUploadedFile("客户材料.pdf", pdf.read_bytes(), content_type="application/pdf")
        factory = MagicMock()
        factory.return_value.submit.return_value = "task-stub"

        with patch(_SUBMIT_PATH, factory), patch(_STAGE_SUBMIT_PATH, factory):
            job = _service().create_job(
                file=upload,
                source_path=None,
                template_key="filing_materials_v1",
                pack_message_id=42,
                source_sha256=_SHA_OLD,
            )

        job.refresh_from_db()
        assert job.summary_payload["source_sha256"] == _SHA_OLD

    def test_不传hash时summary不落该键(self, tmp_path: Path) -> None:
        """老调用方不传 hash：summary 里连键都不该出现，按 `->>'key'` 反查时不会误扫。"""
        pdf = _make_pdf(tmp_path / "客户材料.pdf")
        upload = SimpleUploadedFile("客户材料.pdf", pdf.read_bytes(), content_type="application/pdf")
        factory = MagicMock()
        factory.return_value.submit.return_value = "task-stub"

        with patch(_SUBMIT_PATH, factory), patch(_STAGE_SUBMIT_PATH, factory):
            job = _service().create_job(
                file=upload,
                source_path=None,
                template_key="filing_materials_v1",
            )

        job.refresh_from_db()
        assert "source_sha256" not in job.summary_payload


class TestUploadMetaCarriesSha256:
    """hash 链路的起点：附件落盘时就要算出 sha256，否则复用判据无从谈起。"""

    def test_落盘附件带sha256(self) -> None:
        content = b"%PDF-1.4 fictitious upload"

        metas = save_upload_files_as_metas(
            [SimpleUploadedFile("起诉状.pdf", content, content_type="application/pdf")],
            rel_dir="message_hub/manual/1/20260101000000",
        )

        assert metas[0]["sha256"] == hashlib.sha256(content).hexdigest()
