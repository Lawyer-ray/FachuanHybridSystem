"""图片旋转历史任务服务（模块级函数）单元测试 — 任务创建/查询/删除与 OCR 重识别编排。

存储经 autouse fixture 把 MEDIA_ROOT 指到临时目录；OCR / 重命名服务注入 mock。
"""

from __future__ import annotations

import os
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from apps.core.exceptions import NotFoundError
from apps.image_rotation.models import ImageRotationJob, ImageRotationJobStatus, ImageRotationPage
from apps.image_rotation.services.job_service import (
    _guess_ext,
    arun_ocr,
    create_job,
    delete_job,
    get_job,
    get_job_detail,
    list_jobs,
    run_ocr,
)
from apps.testing.factories import LawyerFactory


@pytest.fixture(autouse=True)
def _media_root(tmp_path: Any) -> Any:
    with override_settings(MEDIA_ROOT=str(tmp_path)):
        yield


def test_guess_ext_case_insensitive() -> None:
    assert _guess_ext("PHOTO.TIF") == ".tif"
    assert _guess_ext("photo.heic") == ".jpg"


def _meta(filename: str, page_number: int = 0, **kwargs: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "filename": filename,
        "detected_rotation": 90,
        "detection_confidence": 0.87,
        "source_type": "image",
        "page_number": page_number,
    }
    base.update(kwargs)
    return base


def _png(name: str) -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"\x89PNG\r\n\x1a\nfake", content_type="image/png")


@pytest.mark.django_db
class TestCreateJob:
    def test_length_mismatch_raises(self) -> None:
        with pytest.raises(ValueError, match="数量不匹配"):
            create_job(
                name="任务",
                pages_meta=[_meta("a.png")],
                source_files=[_png("a.png"), _png("b.png")],
            )

    def test_creates_job_and_pages(self) -> None:
        job = create_job(
            name="扫描件",
            pages_meta=[_meta("a.png", page_number=0), _meta("b.jpg", page_number=1, detected_rotation=180)],
            source_files=[_png("a.png"), _png("b.jpg")],
        )

        assert job.name == "扫描件"
        assert job.status == ImageRotationJobStatus.COMPLETED
        assert job.total_pages == 2
        pages = list(job.pages.order_by("page_number"))
        assert [p.original_filename for p in pages] == ["a.png", "b.jpg"]
        assert [p.detected_rotation for p in pages] == [90, 180]
        assert pages[0].detection_confidence == pytest.approx(0.87)
        # 源文件已写入存储（UUID 名 + 扩展名）
        assert pages[0].source_image.name.endswith(".png")
        assert pages[0].source_image.size > 0

    def test_default_page_number_uses_index(self) -> None:
        job = create_job(name="", pages_meta=[{"filename": "x.png"}], source_files=[_png("x.png")])
        page = job.pages.get()
        assert page.page_number == 0
        assert page.detected_rotation == 0
        assert page.source_type == "image"


@pytest.mark.django_db
class TestQueryAndDelete:
    def test_get_job_not_found_raises(self) -> None:
        with pytest.raises(NotFoundError, match="不存在"):
            get_job("00000000-0000-0000-0000-000000000000")

    def test_get_job_and_detail(self) -> None:
        job = create_job(
            name="详情",
            pages_meta=[_meta("a.png"), _meta("b.png", page_number=1)],
            source_files=[_png("a.png"), _png("b.png")],
        )
        found, pages = get_job_detail(job.id)
        assert found.pk == job.pk
        assert len(pages) == 2

    def test_list_jobs_pagination_and_owner_filter(self) -> None:
        create_job(name="j1", pages_meta=[], source_files=[])
        create_job(name="j2", pages_meta=[], source_files=[])
        result = list_jobs(page=1, page_size=1)
        assert result["total"] == 2
        assert result["total_pages"] == 2
        assert len(result["items"]) == 1
        # created_by 过滤：其他用户的任务列表为空
        other = LawyerFactory()
        assert list_jobs(created_by=other)["total"] == 0

    def test_delete_job_removes_row(self) -> None:
        job = create_job(name="del", pages_meta=[], source_files=[])
        delete_job(job.id)
        assert not ImageRotationJob.objects.filter(pk=job.pk).exists()


@pytest.mark.django_db
class TestOwnershipScoping:
    """安全审计（2026-10-19）：历史任务模块函数归属校验（user 参数）.

    历史任务端点原本零归属校验，任意用户可按 job_id 枚举读/改/删他人任务.
    get_job/list_jobs 传入 user 时按属主收敛（superuser 豁免），口径与
    apps/doc_converter get_job（安全审计 B-10）一致.
    """

    def test_get_job_and_list_jobs_scope_to_user(self) -> None:
        owner = LawyerFactory()
        stranger = LawyerFactory()
        job = create_job(name="归属", pages_meta=[], source_files=[], created_by=owner)

        # 他人访问按不存在处理
        with pytest.raises(NotFoundError, match="不存在"):
            get_job(job.id, user=stranger)
        # 属主可访问；superuser 豁免
        assert get_job(job.id, user=owner).pk == job.pk
        assert get_job(job.id, user=SimpleNamespace(is_superuser=True)).pk == job.pk
        # list_jobs：非管理员只见自己的任务，管理员豁免
        assert list_jobs(user=stranger)["total"] == 0
        assert list_jobs(user=owner)["total"] == 1
        assert list_jobs(user=SimpleNamespace(is_superuser=True))["total"] == 1


@pytest.mark.django_db
class TestRunOcr:
    def _job(self) -> ImageRotationJob:
        return create_job(
            name="ocr",
            pages_meta=[_meta("a.png"), _meta("b.png", page_number=1)],
            source_files=[_png("a.png"), _png("b.png")],
        )

    def test_ocr_and_rename_applied(self) -> None:
        job = self._job()
        ocr = MagicMock()
        ocr.extract_text.return_value = SimpleNamespace(text="（2026）粤0604民初1号 传票")
        suggestion = SimpleNamespace(success=True, suggested_filename="传票_a.png")
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls:
            rename_cls.return_value.suggest_rename.return_value = suggestion
            pages = run_ocr(job.id, ocr_service=ocr)

        assert ocr.extract_text.call_count == 2
        for page in pages:
            page.refresh_from_db()
            assert page.ocr_text == "（2026）粤0604民初1号 传票"
            assert page.suggested_filename == "传票_a.png"

    def test_rename_suggestion_failure_keeps_filename(self) -> None:
        job = self._job()
        ocr = MagicMock()
        ocr.extract_text.return_value = SimpleNamespace(text="有效文本")
        suggestion = SimpleNamespace(success=False, suggested_filename="")
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls:
            rename_cls.return_value.suggest_rename.return_value = suggestion
            pages = run_ocr(job.id, ocr_service=ocr)

        for page in pages:
            page.refresh_from_db()
            assert page.ocr_text == "有效文本"
            assert page.suggested_filename == ""

    def test_blank_text_skips_rename(self) -> None:
        job = self._job()
        ocr = MagicMock()
        ocr.extract_text.return_value = SimpleNamespace(text="   ")
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls:
            pages = run_ocr(job.id, ocr_service=ocr)

        rename_cls.return_value.suggest_rename.assert_not_called()
        assert all(p.ocr_text == "   " for p in pages)

    def test_ocr_exception_swallowed_per_page(self) -> None:
        job = self._job()
        ocr = MagicMock()
        ocr.extract_text.side_effect = RuntimeError("引擎崩溃")
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService"):
            pages = run_ocr(job.id, ocr_service=ocr)
        assert len(pages) == 2  # 单页失败不阻断

    def test_unknown_provider_rejected(self) -> None:
        """安全审计 151-1：白名单外的 provider（如 siliconflow）必须 400，不得外发云端 OCR。"""
        from apps.core.exceptions import ValidationException

        job = self._job()
        with pytest.raises(ValidationException) as excinfo:
            run_ocr(job.id, provider="siliconflow")
        assert excinfo.value.code == "INVALID_OCR_PROVIDER"

    def test_non_admin_cloud_provider_downgraded_to_local(self) -> None:
        """非管理员请求 paddleocr_api 降级为本地 auto 引擎（防绕过 OCR_PROVIDER=local）。"""
        owner = LawyerFactory(is_superuser=False, is_admin=False)
        job = create_job(
            name="dlg",
            pages_meta=[_meta("a.png")],
            source_files=[_png("a.png")],
            created_by=owner,
        )
        built = MagicMock()
        built.extract_text.return_value = SimpleNamespace(text="t")
        with (
            patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls,
            patch("apps.automation.services.ocr.ocr_service.OCRService", return_value=built) as m_cls,
        ):
            rename_cls.return_value.suggest_rename.return_value = SimpleNamespace(success=False, suggested_filename="")
            pages = run_ocr(job.id, provider="paddleocr_api", user=owner)

        m_cls.assert_called_once_with(use_v5=True, provider="auto")
        assert len(pages) == 1

    def test_admin_cloud_provider_keeps_paddleocr_api(self) -> None:
        """管理员显式选 paddleocr_api 仍生效（管理员配置属设计内行为）。"""
        admin = LawyerFactory(is_superuser=True, is_admin=True)
        job = create_job(
            name="dlg2",
            pages_meta=[_meta("a.png")],
            source_files=[_png("a.png")],
            created_by=admin,
        )
        built = MagicMock()
        built.extract_text.return_value = SimpleNamespace(text="t")
        with (
            patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls,
            patch("apps.automation.services.ocr.ocr_service.OCRService", return_value=built) as m_cls,
        ):
            rename_cls.return_value.suggest_rename.return_value = SimpleNamespace(success=False, suggested_filename="")
            pages = run_ocr(job.id, provider="paddleocr_api", user=admin)

        m_cls.assert_called_once_with(use_v5=True, provider="paddleocr_api")
        assert len(pages) == 1

    def test_local_only_switch_forces_local_even_for_admin(self) -> None:
        """local_layout_only 保密开关开启时，管理员也不能走云端 provider。"""
        admin = LawyerFactory(is_superuser=True, is_admin=True)
        job = create_job(
            name="dlg3",
            pages_meta=[_meta("a.png")],
            source_files=[_png("a.png")],
            created_by=admin,
        )
        built = MagicMock()
        built.extract_text.return_value = SimpleNamespace(text="t")
        with (
            patch.dict("os.environ", {"PDF_SPLIT_LAYOUT_LOCAL_ONLY": "1"}),
            patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls,
            patch("apps.automation.services.ocr.ocr_service.OCRService", return_value=built) as m_cls,
        ):
            rename_cls.return_value.suggest_rename.return_value = SimpleNamespace(success=False, suggested_filename="")
            run_ocr(job.id, provider="paddleocr_api", user=admin)

        m_cls.assert_called_once_with(use_v5=True, provider="auto")

    def test_local_provider_builds_auto_ocr_service(self) -> None:
        job = self._job()
        built = MagicMock()
        built.extract_text.return_value = SimpleNamespace(text="t")
        with (
            patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls,
            patch("apps.automation.services.ocr.ocr_service.OCRService", return_value=built) as m_cls,
        ):
            rename_cls.return_value.suggest_rename.return_value = SimpleNamespace(success=False, suggested_filename="")
            run_ocr(job.id, provider="local")

        m_cls.assert_called_once_with(use_v5=True, provider="auto")
        assert built.extract_text.call_count == 2


@pytest.mark.django_db(transaction=True)
class TestAsyncRunOcr:
    @pytest.mark.asyncio
    async def test_arun_ocr_applies_text(self) -> None:
        from asgiref.sync import sync_to_async

        job = await sync_to_async(create_job)(name="async", pages_meta=[_meta("a.png")], source_files=[_png("a.png")])
        ocr = MagicMock()
        ocr.extract_text.return_value = SimpleNamespace(text="异步OCR文本")
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls:
            rename_cls.return_value.suggest_rename.return_value = SimpleNamespace(success=False, suggested_filename="")
            pages = await arun_ocr(job.id, ocr_service=ocr)

        assert len(pages) == 1
        page = await ImageRotationPage.objects.aget(pk=pages[0].pk)
        assert page.ocr_text == "异步OCR文本"

    @pytest.mark.asyncio
    async def test_arun_ocr_exception_swallowed(self) -> None:
        from asgiref.sync import sync_to_async

        job = await sync_to_async(create_job)(
            name="async-err", pages_meta=[_meta("a.png")], source_files=[_png("a.png")]
        )
        ocr = MagicMock()
        ocr.extract_text.side_effect = RuntimeError("异步失败")
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService"):
            pages = await arun_ocr(job.id, ocr_service=ocr)
        assert len(pages) == 1

    @pytest.mark.asyncio
    async def test_arun_ocr_runs_pages_concurrently_across_threads(self) -> None:
        """多页 OCR 必须真正并发（改用 thread_sensitive=True 串行会卡死在 barrier 上）。"""
        from asgiref.sync import sync_to_async

        if min(4, os.cpu_count() or 1) < 2:
            pytest.skip("单核环境无并发度")
        job = await sync_to_async(create_job)(
            name="async-concurrent",
            pages_meta=[_meta("a.png"), _meta("b.png", page_number=1)],
            source_files=[_png("a.png"), _png("b.png")],
        )
        barrier = threading.Barrier(2, timeout=10)
        worker_threads: list[int] = []

        def fake_extract(_image_bytes: bytes) -> Any:
            worker_threads.append(threading.get_ident())
            barrier.wait()  # 只有两页同时在跑才能通过
            return SimpleNamespace(text="并发文本")

        ocr = MagicMock()
        ocr.extract_text.side_effect = fake_extract
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls:
            rename_cls.return_value.suggest_rename.return_value = SimpleNamespace(success=False, suggested_filename="")
            pages = await arun_ocr(job.id, ocr_service=ocr)

        assert len(worker_threads) == 2
        assert len(set(worker_threads)) == 2  # 两页各自一个工作线程，而非单线程串行
        for page in pages:
            refreshed = await ImageRotationPage.objects.aget(pk=page.pk)
            assert refreshed.ocr_text == "并发文本"

    @pytest.mark.asyncio
    async def test_arun_ocr_error_isolation_between_pages(self) -> None:
        from asgiref.sync import sync_to_async

        bad = SimpleUploadedFile("bad.png", b"\x89PNG\r\n\x1a\nbad", content_type="image/png")
        good = SimpleUploadedFile("good.png", b"\x89PNG\r\n\x1a\ngood", content_type="image/png")
        job = await sync_to_async(create_job)(
            name="async-partial",
            pages_meta=[_meta("bad.png"), _meta("good.png", page_number=1)],
            source_files=[bad, good],
        )

        def fake_extract(image_bytes: bytes) -> Any:
            if b"bad" in image_bytes:
                raise RuntimeError("引擎崩溃")
            return SimpleNamespace(text="有效文本")

        ocr = MagicMock()
        ocr.extract_text.side_effect = fake_extract
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService") as rename_cls:
            rename_cls.return_value.suggest_rename.return_value = SimpleNamespace(success=False, suggested_filename="")
            pages = await arun_ocr(job.id, ocr_service=ocr)

        assert len(pages) == 2  # 单页失败不阻断其他页
        by_name: dict[str, str] = {}
        for page in pages:
            refreshed = await ImageRotationPage.objects.aget(pk=page.pk)
            by_name[refreshed.original_filename] = refreshed.ocr_text
        assert by_name == {"bad.png": "", "good.png": "有效文本"}

    @pytest.mark.asyncio
    async def test_arun_ocr_no_pages_returns_empty(self) -> None:
        from asgiref.sync import sync_to_async

        job = await sync_to_async(create_job)(name="async-empty", pages_meta=[], source_files=[])
        ocr = MagicMock()
        with patch("apps.image_rotation.services.auto_rename_service.AutoRenameService"):
            pages = await arun_ocr(job.id, ocr_service=ocr)

        assert pages == []
        ocr.extract_text.assert_not_called()
