"""contract_review 模块 API/Repository/Admin/Service 测试

覆盖文件:
- apps/contract_review/api/review_api.py
- apps/contract_review/api/format_api.py
- apps/contract_review/repositories/review_task_repository.py
- apps/contract_review/models/review_task.py
- apps/contract_review/models/format_normalize.py
- apps/contract_review/services/exceptions.py
- apps/contract_review/services/review/review_service.py
- apps/contract_review/services/review/contract_reviewer.py
- apps/contract_review/services/review/party_identifier.py
- apps/contract_review/services/review/typo_checker.py
- apps/contract_review/admin/review_task_admin.py
"""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from apps.contract_review.services.review.contract_reviewer import (
    _build_report_prompt,
    _build_revision_prompt,
    _parse_revision_response,
)
from apps.contract_review.services.review.party_identifier import _find_party
from apps.contract_review.services.review.typo_checker import _build_prompt

# ==================== Exceptions ====================


class TestContractReviewExceptions:
    """异常类基础测试"""

    def test_contract_review_error(self):
        from apps.contract_review.services.exceptions import ContractReviewError

        err = ContractReviewError("test error")
        assert str(err) == "test error"
        assert isinstance(err, Exception)

    def test_extraction_error_is_subclass(self):
        from apps.contract_review.services.exceptions import ContractReviewError, ExtractionError

        err = ExtractionError("extraction failed")
        assert isinstance(err, ContractReviewError)

    def test_parsing_error_is_subclass(self):
        from apps.contract_review.services.exceptions import ContractReviewError, ParsingError

        err = ParsingError("parsing failed")
        assert isinstance(err, ContractReviewError)


# ==================== Models ====================


class TestReviewTaskModel:
    """ReviewTask 模型测试"""

    def test_task_status_choices(self):
        from apps.contract_review.models.review_task import TaskStatus

        assert TaskStatus.UPLOADED == "uploaded"
        assert TaskStatus.PARTIES_IDENTIFIED == "parties_identified"
        assert TaskStatus.CONFIRMED == "confirmed"
        assert TaskStatus.PROCESSING == "processing"
        assert TaskStatus.COMPLETED == "completed"
        assert TaskStatus.FAILED == "failed"
        assert TaskStatus.EXTRACTION_FAILED == "extraction_failed"

    def test_process_step_choices(self):
        from apps.contract_review.models.review_task import ProcessStep

        assert ProcessStep.TITLE_EXTRACTION == "title_extraction"
        assert ProcessStep.TYPO_CHECK == "typo_check"
        assert ProcessStep.CONTRACT_REVIEW == "contract_review"
        assert ProcessStep.FORMAT_DOCUMENT == "format_document"
        assert ProcessStep.PAGE_NUMBERING == "page_numbering"
        assert ProcessStep.HEADING_NUMBERING == "heading_numbering"

    def test_represented_party_choices(self):
        from apps.contract_review.models.review_task import RepresentedParty

        assert RepresentedParty.PARTY_A == "party_a"
        assert RepresentedParty.PARTY_B == "party_b"
        assert RepresentedParty.PARTY_C == "party_c"
        assert RepresentedParty.PARTY_D == "party_d"

    def test_format_normalize_proxy_model(self):
        from apps.contract_review.models.format_normalize import FormatNormalize

        assert FormatNormalize._meta.proxy is True
        assert FormatNormalize._meta.app_label == "contract_review"


# ==================== Schemas ====================


class TestReviewSchemas:
    """Schema 序列化测试"""

    def test_confirm_party_in(self):
        from apps.contract_review.schemas.review_schemas import ConfirmPartyIn

        data = ConfirmPartyIn(represented_party="party_a", reviewer_name="律师A")
        assert data.represented_party == "party_a"
        assert data.reviewer_name == "律师A"
        assert data.selected_steps == []
        assert data.party_a == ""

    def test_task_created_out(self):
        from apps.contract_review.schemas.review_schemas import TaskCreatedOut

        data = TaskCreatedOut(
            task_id=uuid.uuid4(),
            status="uploaded",
            contract_title="Test",
            parties={"party_a": "A"},
        )
        assert data.status == "uploaded"
        assert data.parties == {"party_a": "A"}

    def test_task_status_out(self):
        from apps.contract_review.schemas.review_schemas import TaskStatusOut

        data = TaskStatusOut(
            task_id=uuid.uuid4(),
            status="completed",
            current_step="done",
            error_message=None,
            output_filename="result.docx",
        )
        assert data.status == "completed"
        assert data.output_filename == "result.docx"

    def test_format_normalize_in(self):
        from apps.contract_review.schemas.format_schemas import FormatNormalizeIn

        tid = uuid.uuid4()
        data = FormatNormalizeIn(task_id=tid)
        assert data.task_id == tid
        assert data.reference_file is None

    def test_format_normalize_out(self):
        from apps.contract_review.schemas.format_schemas import FormatNormalizeOut

        data = FormatNormalizeOut(
            task_id=uuid.uuid4(),
            status="success",
            output_file="/path/to/file",
            message="done",
        )
        assert data.status == "success"


# ==================== Repository ====================


class TestReviewTaskRepository:
    """ReviewTaskRepository 测试"""

    @pytest.fixture
    def repo(self):
        from apps.contract_review.repositories.review_task_repository import ReviewTaskRepository

        return ReviewTaskRepository()

    @pytest.fixture
    def user(self, db):
        from apps.organization.models import LawFirm, Lawyer

        firm = LawFirm.objects.create(name="Repo测试律所")
        return Lawyer.objects.create_user(
            username="repouser",
            password="testpass123",  # pragma: allowlist secret
            law_firm=firm,
        )

    def test_create(self, repo, user):
        task = repo.create(
            user=user,
            original_file="/tmp/test.docx",
            status="uploaded",
        )
        assert task.pk is not None
        assert task.original_file == "/tmp/test.docx"

    def test_get_by_id(self, repo, user):
        task = repo.create(user=user, original_file="/tmp/a.docx", status="uploaded")
        result = repo.get_by_id(task.id)
        assert result is not None
        assert result.id == task.id

    def test_get_by_id_not_found(self, repo, db):
        result = repo.get_by_id(uuid.uuid4())
        assert result is None

    def test_get_by_id_required(self, repo, user):
        task = repo.create(user=user, original_file="/tmp/b.docx", status="uploaded")
        result = repo.get_by_id_required(task.id)
        assert result.id == task.id

    def test_get_by_id_required_not_found(self, repo, db):
        from apps.contract_review.models import ReviewTask

        with pytest.raises(ReviewTask.DoesNotExist):
            repo.get_by_id_required(uuid.uuid4())

    def test_update(self, repo, user):
        task = repo.create(user=user, original_file="/tmp/c.docx", status="uploaded")
        result = repo.update(task.id, status="completed")
        assert result is not None
        assert result.status == "completed"

    def test_filter_by_user(self, repo, user):
        repo.create(user=user, original_file="/tmp/d.docx", status="uploaded")
        qs = repo.filter_by_user(user)
        assert qs.count() >= 1

    def test_filter_by_status(self, repo, user):
        repo.create(user=user, original_file="/tmp/e.docx", status="uploaded")
        qs = repo.filter_by_status("uploaded")
        assert qs.count() >= 1

    def test_delete_by_id(self, repo, user):
        task = repo.create(user=user, original_file="/tmp/f.docx", status="uploaded")
        count, _ = repo.delete_by_id(task.id)
        assert count == 1
        assert repo.get_by_id(task.id) is None

    def test_delete_many(self, repo, user):
        t1 = repo.create(user=user, original_file="/tmp/g1.docx", status="uploaded")
        t2 = repo.create(user=user, original_file="/tmp/g2.docx", status="uploaded")
        count, _ = repo.delete_many([t1.id, t2.id])
        assert count == 2

    def test_exists(self, repo, user):
        task = repo.create(user=user, original_file="/tmp/h.docx", status="uploaded")
        assert repo.exists(task.id) is True
        assert repo.exists(uuid.uuid4()) is False


# ==================== ReviewService ====================


class TestReviewService:
    """ReviewService 核心逻辑测试"""

    @pytest.fixture
    def service(self):
        from apps.contract_review.services.review.review_service import ReviewService

        return ReviewService()

    @pytest.fixture
    def user(self, db):
        from apps.organization.models import LawFirm, Lawyer

        firm = LawFirm.objects.create(name="Service测试律所")
        return Lawyer.objects.create_user(
            username="serviceuser",
            password="testpass123",  # pragma: allowlist secret
            law_firm=firm,
        )

    def test_upload_contract_non_docx_raises(self, service):
        mock_file = MagicMock()
        mock_file.name = "test.pdf"
        mock_user = MagicMock()
        from apps.contract_review.services.exceptions import ContractReviewError

        with pytest.raises(ContractReviewError, match=r"仅支持 \.docx"):
            service.upload_contract(mock_file, mock_user)

    @patch("apps.contract_review.services.review.review_service.default_storage")
    @patch("apps.contract_review.services.review.review_service.Document")
    @patch("apps.contract_review.services.review.review_service.TitleExtractor")
    @patch("apps.contract_review.services.review.review_service.PartyIdentifier")
    @patch("apps.contract_review.services.review.review_service.ContentExtractor")
    @patch("apps.contract_review.services.review.review_service.to_media_abs")
    def test_upload_contract_success(
        self,
        mock_to_media_abs,
        mock_extractor_cls,
        mock_party_id_cls,
        mock_title_extractor_cls,
        mock_doc_cls,
        mock_storage,
        service,
        user,
    ):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            mock_to_media_abs.side_effect = lambda _saved: Path(tmpdir) / "saved.docx"
            mock_storage.save.side_effect = lambda rel, f: rel

            mock_file = MagicMock()
            mock_file.name = "contract.docx"
            mock_file.chunks.return_value = [b"fake docx content"]

            mock_extractor = MagicMock()
            mock_extractor.extract_paragraphs.return_value = ["甲方：A公司", "乙方：B公司"]
            mock_extractor_cls.return_value = mock_extractor

            mock_identifier = MagicMock()
            mock_identifier.identify_parties.return_value = {"party_a": "A公司", "party_b": "B公司"}
            mock_party_id_cls.return_value = mock_identifier

            mock_title_ext = MagicMock()
            mock_title_ext.extract_title.return_value = "测试合同"
            mock_title_extractor_cls.return_value = mock_title_ext

            task = service.upload_contract(mock_file, user, model_name="gpt-4")
            assert task.contract_title == "测试合同"
            assert task.party_a == "A公司"
            # 落库协议：original_file 存 media 相对路径
            assert task.original_file.startswith("contract_review/uploads/")

    @patch("apps.contract_review.services.review.review_service.default_storage")
    @patch("apps.contract_review.services.review.review_service.PartyIdentifier")
    @patch("apps.contract_review.services.review.review_service.ContentExtractor")
    @patch("apps.contract_review.services.review.review_service.to_media_abs")
    def test_upload_contract_extraction_error(
        self, mock_to_media_abs, mock_extractor_cls, mock_party_id_cls, mock_storage, service, user
    ):
        import tempfile

        from apps.contract_review.services.exceptions import ExtractionError

        with tempfile.TemporaryDirectory() as tmpdir:
            mock_to_media_abs.side_effect = lambda _saved: Path(tmpdir) / "saved.docx"
            mock_storage.save.side_effect = lambda rel, f: rel

            mock_file = MagicMock()
            mock_file.name = "bad.docx"
            mock_file.chunks.return_value = [b"content"]

            mock_extractor = MagicMock()
            mock_extractor.extract_paragraphs.side_effect = ExtractionError("extraction failed")
            mock_extractor_cls.return_value = mock_extractor

            task = service.upload_contract(mock_file, user)
            assert task.status == "extraction_failed"

    def test_confirm_party_invalid_status(self, service):
        from apps.contract_review.services.exceptions import ContractReviewError

        mock_task = SimpleNamespace(status="completed")
        service._repository = MagicMock()
        service._repository.get_by_id_required.return_value = mock_task

        with pytest.raises(ContractReviewError, match="不允许确认代表方"):
            service.confirm_party(uuid.uuid4(), "party_a", MagicMock())

    @patch("apps.core.tasking.submit_task")
    def test_confirm_party_success(self, mock_submit, service):
        mock_task = SimpleNamespace(status="parties_identified")
        service._repository = MagicMock()
        service._repository.get_by_id_required.return_value = mock_task
        service._repository.get_by_id.return_value = mock_task

        result = service.confirm_party(
            uuid.uuid4(),
            "party_a",
            MagicMock(),
            reviewer_name="律师",
            selected_steps=["typo_check"],
        )
        assert result == mock_task
        service._repository.update.assert_called_once()
        mock_submit.assert_called_once()

    @patch("apps.core.tasking.submit_task")
    def test_confirm_party_cas_claim_lost_raises(self, mock_submit, service):
        """CAS 抢占失败（条件更新命中 0 行）：双击并发的第二个请求必须被拒，不入队、不写库。"""
        from apps.contract_review.services.exceptions import ContractReviewError

        mock_task = SimpleNamespace(status="parties_identified")
        service._repository = MagicMock()
        service._repository.get_by_id_required.return_value = mock_task
        service._repository.get_by_id.return_value = mock_task
        # filter_by_status(...).filter(...).update(...) 即 CAS，返回受影响行数；0 行表示已被抢占
        service._repository.filter_by_status.return_value.filter.return_value.update.return_value = 0

        with pytest.raises(ContractReviewError, match="不允许确认代表方"):
            service.confirm_party(uuid.uuid4(), "party_a", MagicMock())

        service._repository.update.assert_not_called()
        mock_submit.assert_not_called()

    def test_get_task_status(self, service):
        mock_task = MagicMock()
        service._repository = MagicMock()
        service._repository.get_by_id_required.return_value = mock_task
        result = service.get_task_status(uuid.uuid4())
        assert result == mock_task

    def test_get_result_file_success(self, service):
        import os
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as f:
            f.write(b"test")
            tmp_path = f.name
        try:
            mock_task = SimpleNamespace(status="completed", output_file=tmp_path)
            service._repository = MagicMock()
            service._repository.get_by_id_required.return_value = mock_task
            with patch(
                "apps.contract_review.services.review.review_service.to_media_abs",
                return_value=Path(tmp_path),
            ):
                result = service.get_result_file(uuid.uuid4())
            assert result.exists()
        finally:
            os.unlink(tmp_path)

    def test_get_result_file_not_completed(self, service):
        from apps.contract_review.services.exceptions import ContractReviewError

        mock_task = SimpleNamespace(status="processing", output_file="")
        service._repository = MagicMock()
        service._repository.get_by_id_required.return_value = mock_task

        with pytest.raises(ContractReviewError, match="任务尚未完成"):
            service.get_result_file(uuid.uuid4())

    def test_get_result_file_not_exists(self, service):
        from apps.contract_review.services.exceptions import ContractReviewError

        mock_task = SimpleNamespace(status="completed", output_file="/nonexistent/file.docx")
        service._repository = MagicMock()
        service._repository.get_by_id_required.return_value = mock_task

        with pytest.raises(ContractReviewError, match="结果文件不存在"):
            service.get_result_file(uuid.uuid4())

    def test_get_original_file_not_exists(self, service):
        from apps.contract_review.services.exceptions import ContractReviewError

        mock_task = SimpleNamespace(original_file="/nonexistent.docx")
        service._repository = MagicMock()
        service._repository.get_by_id_required.return_value = mock_task

        with pytest.raises(ContractReviewError, match="原始文件不存在"):
            service.get_original_file(uuid.uuid4())


# ==================== PartyIdentifier ====================


class TestPartyIdentifier:
    """PartyIdentifier 正则识别测试"""

    def test_identify_standard_format(self):
        from apps.contract_review.services.review.party_identifier import PartyIdentifier

        paragraphs = [
            "合同编号：2024-001",
            "甲方：北京科技有限公司",
            "乙方：上海贸易有限公司",
        ]
        result = PartyIdentifier().identify_parties(paragraphs)
        assert result.get("party_a") == "北京科技有限公司"
        assert result.get("party_b") == "上海贸易有限公司"

    def test_identify_abbrev_format(self):
        from apps.contract_review.services.review.party_identifier import PartyIdentifier

        paragraphs = ["甲方：北京科技有限公司（以下简称甲方）与上海贸易有限公司（以下简称乙方）签订本合同"]
        result = PartyIdentifier().identify_parties(paragraphs)
        assert "party_a" in result
        assert "party_b" in result

    def test_identify_empty_paragraphs(self):
        from apps.contract_review.services.review.party_identifier import PartyIdentifier

        result = PartyIdentifier().identify_parties([])
        assert result == {}

    def test_identify_no_parties(self):
        from apps.contract_review.services.review.party_identifier import PartyIdentifier

        result = PartyIdentifier().identify_parties(["这是一段普通文字，没有当事人信息"])
        assert result == {}

    def test_identify_four_parties(self):
        from apps.contract_review.services.review.party_identifier import PartyIdentifier

        paragraphs = [
            "甲方：A公司",
            "乙方：B公司",
            "丙方：C公司",
            "丁方：D公司",
        ]
        result = PartyIdentifier().identify_parties(paragraphs)
        assert result.get("party_a") == "A公司"
        assert result.get("party_b") == "B公司"
        assert result.get("party_c") == "C公司"
        assert result.get("party_d") == "D公司"

    def test_find_party_method(self):
        from apps.contract_review.services.review.party_identifier import _PARTY_PATTERNS, PartyIdentifier

        result = _find_party("甲方：测试公司", _PARTY_PATTERNS["party_a"])
        assert result == "测试公司"

    def test_find_party_no_match(self):
        from apps.contract_review.services.review.party_identifier import _PARTY_PATTERNS, PartyIdentifier

        result = _find_party("无匹配文字", _PARTY_PATTERNS["party_a"])
        assert result == ""


# ==================== ContractReviewer ====================


class _LLMBoom(RuntimeError):
    """LLM 抛出的私有异常类型：精确断言它才能区分「原样上抛」与「换壳包装」。"""


class TestContractReviewer:
    """ContractReviewer LLM 交互测试"""

    def _make_reviewer(self):
        from apps.contract_review.services.review.contract_reviewer import ContractReviewer

        mock_llm = MagicMock()
        return ContractReviewer(mock_llm), mock_llm

    def test_review_contract_success(self):
        reviewer, mock_llm = self._make_reviewer()
        mock_resp = MagicMock()
        mock_resp.content = json.dumps(
            [{"original": "旧文本", "suggested": "新文本", "reason": "风险", "paragraph_index": 0}]
        )
        mock_llm.complete.return_value = mock_resp

        results = reviewer.review_contract(["旧文本"], "party_a", "A公司", "B公司")
        assert len(results) == 1
        assert results[0].original == "旧文本"
        assert results[0].suggested == "新文本"

    def test_review_contract_llm_error(self):
        reviewer, mock_llm = self._make_reviewer()
        mock_llm.complete.side_effect = _LLMBoom("LLM down")

        # S27-03（2026-11-23 二轮审计）：LLM 失败**不得**吞成空结果回传（那会让任务
        # 被标 COMPLETED 而产出空的审查稿）；必须原样抛出（不换壳），让上游标 FAILED。
        with pytest.raises(_LLMBoom):
            reviewer.review_contract(["text"], "party_a", "A", "B")
        mock_llm.complete.assert_called_once()

    def test_review_contract_empty_response(self):
        reviewer, mock_llm = self._make_reviewer()
        mock_resp = MagicMock()
        mock_resp.content = "[]"
        mock_llm.complete.return_value = mock_resp

        # 模型正常返回空数组是**合法的空结果**（不是失败），不应抛错。
        results = reviewer.review_contract(["text"], "party_a", "A", "B")
        assert results == []

    def test_generate_report_success(self):
        reviewer, mock_llm = self._make_reviewer()
        mock_resp = MagicMock()
        mock_resp.content = "# 审查报告\n\n没有发现问题"
        mock_llm.complete.return_value = mock_resp

        report = reviewer.generate_report(["合同正文"], "party_a", "A公司", "B公司")
        assert "审查报告" in report

    def test_generate_report_llm_error(self):
        reviewer, mock_llm = self._make_reviewer()
        mock_llm.complete.side_effect = _LLMBoom("LLM error")

        # S27-03：同上，报告生成失败必须原样抛出（不换壳），不得返回空串后仍标 COMPLETED。
        with pytest.raises(_LLMBoom):
            reviewer.generate_report(["text"], "party_a", "A", "B")
        mock_llm.complete.assert_called_once()

    def test_parse_revision_response_markdown_block(self):
        from apps.contract_review.services.review.contract_reviewer import ContractReviewer

        text = '```json\n[{"original": "a", "suggested": "b", "reason": "r", "paragraph_index": 0}]\n```'
        results = _parse_revision_response(text)
        assert len(results) == 1

    def test_parse_revision_response_invalid_json(self):
        from apps.contract_review.services.review.contract_reviewer import ContractReviewer

        results = _parse_revision_response("not json at all")
        assert results == []

    def test_parse_revision_response_not_list(self):
        from apps.contract_review.services.review.contract_reviewer import ContractReviewer

        results = _parse_revision_response('{"key": "value"}')
        assert results == []

    def test_parse_revision_response_missing_fields(self):
        from apps.contract_review.services.review.contract_reviewer import ContractReviewer

        results = _parse_revision_response('[{"original": "a"}]')
        assert results == []

    def test_build_revision_prompt(self):
        from apps.contract_review.services.review.contract_reviewer import ContractReviewer

        prompt = _build_revision_prompt("text", "party_a", "A公司", "B公司")
        assert "甲方" in prompt
        assert "A公司" in prompt

    def test_build_report_prompt(self):
        from apps.contract_review.services.review.contract_reviewer import ContractReviewer

        prompt = _build_report_prompt("text", "party_b", "A公司", "B公司")
        assert "乙方" in prompt


# ==================== TypoChecker ====================


class TestTypoChecker:
    """TypoChecker 测试"""

    def _make_checker(self):
        from apps.contract_review.services.review.typo_checker import TypoChecker

        mock_llm = MagicMock()
        return TypoChecker(mock_llm), mock_llm

    def test_check_typos_single_batch(self):
        checker, mock_llm = self._make_checker()
        mock_resp = MagicMock()
        mock_resp.content = json.dumps([{"original": "错字", "corrected": "正确", "paragraph_index": 0}])
        mock_llm.complete.return_value = mock_resp

        results = checker.check_typos(["文本含错字"], model_name="gpt-4")
        assert len(results) == 1
        assert results[0].corrected == "正确"

    def test_check_typos_empty_paragraphs(self):
        checker, _ = self._make_checker()
        results = checker.check_typos([])
        assert results == []

    def test_check_typos_multiple_batches(self):
        checker, mock_llm = self._make_checker()
        paragraphs = [f"第{i}段合同正文" for i in range(50)]
        batch_starts = [0, 20, 40]
        finished = {start: threading.Event() for start in batch_starts[1:]}

        def _fake_complete(*, prompt, **_kwargs):
            start = next(s for s in batch_starts if f"[段落{s}] " in prompt)
            if start == 0:
                # 强制第一批最后完成，验证合并顺序取自批次顺序而非并发完成顺序
                for event in finished.values():
                    event.wait(timeout=5)
            resp = MagicMock()
            resp.content = json.dumps([{"original": f"错{start}", "corrected": f"正{start}", "paragraph_index": start}])
            if start in finished:
                finished[start].set()
            return resp

        mock_llm.complete.side_effect = _fake_complete

        results = checker.check_typos(paragraphs)

        # batch_size=20 → 50 段分 3 次 LLM 调用，各批文本的 [段落N] 偏移标签正确
        assert len(mock_llm.complete.call_args_list) == 3
        prompts = [call.kwargs["prompt"] for call in mock_llm.complete.call_args_list]
        for start in batch_starts:
            assert any(f"[段落{start}] " in p for p in prompts)
        # 3 批结果按批次顺序合并，而非按并发完成顺序
        assert [r.paragraph_index for r in results] == batch_starts
        assert [r.corrected for r in results] == [f"正{s}" for s in batch_starts]

    def test_parse_llm_response_markdown(self):
        from apps.contract_review.services.review.typo_checker import TypoChecker

        text = '```json\n[{"original": "a", "corrected": "b", "paragraph_index": 1}]\n```'
        results = TypoChecker._parse_llm_response(text)
        assert len(results) == 1

    def test_parse_llm_response_invalid(self):
        from apps.contract_review.services.review.typo_checker import TypoChecker

        results = TypoChecker._parse_llm_response("invalid")
        assert results == []

    def test_parse_llm_response_not_list(self):
        from apps.contract_review.services.review.typo_checker import TypoChecker

        results = TypoChecker._parse_llm_response('{"a": 1}')
        assert results == []

    def test_build_prompt(self):
        from apps.contract_review.services.review.typo_checker import TypoChecker

        prompt = _build_prompt("测试文本")
        assert "错别字" in prompt
        assert "测试文本" in prompt


# ==================== API - _check_task_access ====================


class TestCheckTaskAccess:
    """review_api._check_task_access 测试"""

    def test_none_user(self):
        from apps.contract_review.api.review_api import _check_task_access

        task = MagicMock()
        assert _check_task_access(task, None) is False

    def test_superuser(self):
        from apps.contract_review.api.review_api import _check_task_access

        task = MagicMock()
        user = MagicMock()
        user.is_superuser = True
        assert _check_task_access(task, user) is True

    def test_same_user(self):
        from apps.contract_review.api.review_api import _check_task_access

        user = MagicMock()
        user.is_superuser = False
        user.id = 1
        task = MagicMock()
        task.user_id = 1
        assert _check_task_access(task, user) is True

    def test_different_user(self):
        from apps.contract_review.api.review_api import _check_task_access

        user = MagicMock()
        user.is_superuser = False
        user.id = 2
        task = MagicMock()
        task.user_id = 1
        assert _check_task_access(task, user) is False


class TestFormatApiCheckTaskAccess:
    """FormatTaskService.check_task_access 测试（原 format_api._check_task_access 下沉）"""

    def _service(self):
        from apps.contract_review.services.format_service import FormatTaskService

        return FormatTaskService()

    def test_none_user(self):
        task = MagicMock()
        assert self._service().check_task_access(task, None) is False

    def test_superuser(self):
        task = MagicMock()
        user = MagicMock()
        user.is_superuser = True
        assert self._service().check_task_access(task, user) is True

    def test_same_user(self):
        user = MagicMock()
        user.is_superuser = False
        user.id = 1
        task = MagicMock()
        task.user_id = 1
        assert self._service().check_task_access(task, user) is True

    def test_different_user(self):
        user = MagicMock()
        user.is_superuser = False
        user.id = 2
        task = MagicMock()
        task.user_id = 1
        assert self._service().check_task_access(task, user) is False


# ==================== Review API endpoints ====================


class TestReviewApiUpload:
    """upload_contract API 测试"""

    @patch("apps.contract_review.api.review_api._get_review_service")
    @pytest.mark.asyncio
    async def test_upload_contract(self, mock_get_svc):
        from apps.contract_review.api.review_api import upload_contract

        mock_svc = MagicMock()
        mock_task = MagicMock()
        mock_task.id = uuid.uuid4()
        mock_task.status = "parties_identified"
        mock_task.contract_title = "合同"
        mock_task.party_a = "A公司"
        mock_task.party_b = "B公司"
        mock_task.party_c = ""
        mock_task.party_d = ""
        mock_svc.upload_contract.return_value = mock_task
        mock_get_svc.return_value = mock_svc

        request = MagicMock()
        result = await upload_contract(request, MagicMock(), model_name="gpt-4")
        assert result["task_id"] == mock_task.id
        assert result["status"] == "parties_identified"
        assert "party_a" in result["parties"]


class TestReviewApiConfirmParty:
    """confirm_party API 测试"""

    @patch("apps.contract_review.api.review_api._get_review_service")
    def test_confirm_party_success(self, mock_get_svc):
        from apps.contract_review.api.review_api import confirm_party
        from apps.contract_review.schemas.review_schemas import ConfirmPartyIn

        mock_svc = MagicMock()
        mock_task = MagicMock()
        mock_task.id = uuid.uuid4()
        mock_task.status = "processing"
        mock_task.current_step = "review"
        mock_task.error_message = ""
        mock_task.user_id = 1

        mock_svc.get_task_status.return_value = mock_task
        mock_svc.confirm_party.return_value = mock_task
        mock_get_svc.return_value = mock_svc

        request = MagicMock()
        request.user = MagicMock()
        request.user.is_superuser = True

        payload = ConfirmPartyIn(represented_party="party_a")
        result = confirm_party(request, uuid.uuid4(), payload)
        assert result["task_id"] == mock_task.id

    @patch("apps.contract_review.api.review_api._get_review_service")
    def test_confirm_party_forbidden_when_not_owner(self, mock_get_svc):
        """非属主且非超管：端点级 403 守卫必须拦住写操作"""
        from django.http import HttpResponseForbidden

        from apps.contract_review.api.review_api import confirm_party
        from apps.contract_review.schemas.review_schemas import ConfirmPartyIn

        mock_svc = MagicMock()
        mock_task = MagicMock()
        mock_task.id = uuid.uuid4()
        mock_task.user_id = 1
        mock_svc.get_task_status.return_value = mock_task
        mock_get_svc.return_value = mock_svc

        request = MagicMock()
        request.user = MagicMock()
        request.user.is_superuser = False
        request.user.id = 2

        payload = ConfirmPartyIn(represented_party="party_a")
        result = confirm_party(request, mock_task.id, payload)

        assert isinstance(result, HttpResponseForbidden)
        assert result.status_code == 403
        mock_svc.confirm_party.assert_not_called()


class TestReviewApiGetStatus:
    """get_task_status API 测试"""

    @patch("apps.contract_review.api.review_api._get_review_service")
    def test_get_status_success(self, mock_get_svc):
        from apps.contract_review.api.review_api import get_task_status

        mock_svc = MagicMock()
        mock_task = MagicMock()
        mock_task.id = uuid.uuid4()
        mock_task.status = "completed"
        mock_task.current_step = ""
        mock_task.error_message = ""
        mock_task.output_file = "/path/to/output.docx"
        mock_task.user_id = 1
        mock_svc.get_task_status.return_value = mock_task
        mock_get_svc.return_value = mock_svc

        request = MagicMock()
        request.user = MagicMock()
        request.user.is_superuser = True

        result = get_task_status(request, uuid.uuid4())
        assert result["status"] == "completed"
        assert result["output_filename"] == "output.docx"

    @patch("apps.contract_review.api.review_api._get_review_service")
    def test_get_status_no_output(self, mock_get_svc):
        from apps.contract_review.api.review_api import get_task_status

        mock_svc = MagicMock()
        mock_task = MagicMock()
        mock_task.id = uuid.uuid4()
        mock_task.status = "processing"
        mock_task.current_step = "review"
        mock_task.error_message = ""
        mock_task.output_file = ""
        mock_task.user_id = 1
        mock_svc.get_task_status.return_value = mock_task
        mock_get_svc.return_value = mock_svc

        request = MagicMock()
        request.user = MagicMock()
        request.user.is_superuser = True

        result = get_task_status(request, uuid.uuid4())
        assert result["output_filename"] is None

    @patch("apps.contract_review.api.review_api._get_review_service")
    def test_get_status_forbidden_when_not_owner(self, mock_get_svc):
        """非属主且非超管：不得泄露任务状态与产物文件名"""
        from django.http import HttpResponseForbidden

        from apps.contract_review.api.review_api import get_task_status

        mock_svc = MagicMock()
        mock_task = MagicMock()
        mock_task.id = uuid.uuid4()
        mock_task.user_id = 1
        mock_svc.get_task_status.return_value = mock_task
        mock_get_svc.return_value = mock_svc

        request = MagicMock()
        request.user = MagicMock()
        request.user.is_superuser = False
        request.user.id = 2

        result = get_task_status(request, mock_task.id)

        assert isinstance(result, HttpResponseForbidden)
        assert result.status_code == 403


class TestReviewApiGetModels:
    """get_models API 测试"""

    @patch("apps.contract_review.api.review_api._get_model_list_service")
    @pytest.mark.asyncio
    async def test_get_models(self, mock_get_svc):
        from apps.contract_review.api.review_api import get_models

        mock_svc = MagicMock()
        mock_result = MagicMock()
        mock_result.models = ["gpt-4", "claude-3"]
        mock_result.is_fallback = False
        mock_result.error_message = None
        mock_svc.get_result.return_value = mock_result
        mock_get_svc.return_value = mock_svc

        request = MagicMock()
        result = await get_models(request)
        assert "models" in result
        assert result["models"] == ["gpt-4", "claude-3"]


# ==================== Format API ====================


class TestFormatApiNormalize:
    """normalize_format API 测试（任务获取/权限已下沉 FormatTaskService）"""

    @patch("apps.contract_review.services.format_service.ReviewTask")
    @pytest.mark.asyncio
    async def test_task_not_found(self, mock_model):
        from apps.contract_review.api.format_api import normalize_format
        from apps.contract_review.schemas.format_schemas import FormatNormalizeIn
        from apps.core.exceptions import NotFoundError

        mock_model.DoesNotExist = type("DoesNotExist", (Exception,), {})
        mock_model.objects.get.side_effect = mock_model.DoesNotExist

        request = MagicMock()
        payload = FormatNormalizeIn(task_id=uuid.uuid4())
        # 任务不存在走 NotFoundError→404（与同文件 download_normalized 对齐），不再 200+failed
        with pytest.raises(NotFoundError):
            await normalize_format(request, payload)

    @patch("apps.contract_review.services.format_service.ReviewTask")
    @pytest.mark.asyncio
    async def test_no_permission(self, mock_model):
        from apps.contract_review.api.format_api import normalize_format
        from apps.contract_review.schemas.format_schemas import FormatNormalizeIn
        from apps.core.exceptions import NotFoundError

        mock_task = MagicMock()
        mock_task.user_id = 1
        mock_model.objects.get.return_value = mock_task

        request = MagicMock()
        request.user = MagicMock()
        request.user.is_superuser = False
        request.user.id = 2

        payload = FormatNormalizeIn(task_id=uuid.uuid4())
        # 无权操作走 NotFoundError→404（与同文件 download_normalized 对齐），不再 200+failed
        with pytest.raises(NotFoundError):
            await normalize_format(request, payload)

    @patch("apps.contract_review.services.format_service.ReviewTask")
    @pytest.mark.asyncio
    async def test_no_original_file(self, mock_model):
        from apps.contract_review.api.format_api import normalize_format
        from apps.contract_review.schemas.format_schemas import FormatNormalizeIn

        mock_task = MagicMock()
        mock_task.user_id = 1
        mock_task.original_file = ""
        mock_model.objects.get.return_value = mock_task

        request = MagicMock()
        request.user = MagicMock()
        request.user.is_superuser = True

        payload = FormatNormalizeIn(task_id=uuid.uuid4())
        result = await normalize_format(request, payload)
        assert result["status"] == "failed"
        assert "原始文件不存在" in result["message"]


class TestFormatApiDownloadNormalized:
    """download_normalized API 测试（任务获取/权限已下沉 FormatTaskService）"""

    @patch("apps.contract_review.services.format_service.ReviewTask")
    def test_task_not_found(self, mock_model):
        from apps.contract_review.api.format_api import download_normalized
        from apps.core.exceptions import NotFoundError

        mock_model.DoesNotExist = type("DoesNotExist", (Exception,), {})
        mock_model.objects.get.side_effect = mock_model.DoesNotExist

        request = MagicMock()
        # 任务不存在走 NotFoundError→404（format_service 模块 docstring 的契约），与 normalize_format 用例同口径
        with pytest.raises(NotFoundError):
            download_normalized(request, uuid.uuid4())


class TestFormatApiDownloadNormalizedAssertionGuard:
    """锁定 download_normalized 用例的断言严格度：非 NotFoundError 异常必须让它失败。"""

    def test_task_not_found_case_rejects_non_not_found_error(self, monkeypatch):
        import apps.contract_review.api.format_api as format_api

        def _raise_attribute_error(request, task_id):
            raise AttributeError("非 404 异常")

        monkeypatch.setattr(format_api, "download_normalized", _raise_attribute_error)
        # 既有用例只接受 NotFoundError，注入 AttributeError 时它必须失败；
        # 失败信号随 pytest 版本可能是异常透传或断言失败，两者都算通过。
        try:
            TestFormatApiDownloadNormalized().test_task_not_found()
        except (AttributeError, pytest.fail.Exception):
            return
        pytest.fail("test_task_not_found 接受了非 NotFoundError 异常（断言过宽）")


# ==================== Wiring ====================


class TestWiring:
    """services/wiring.py 测试"""

    def test_get_review_service(self):
        from apps.contract_review.services.wiring import get_review_service

        svc = get_review_service()
        assert svc is not None


# ==================== process_review ====================


class TestProcessReview:
    """process_review 异步任务测试"""

    def test_process_review_task_not_found(self):
        from apps.contract_review.services.review.review_service import process_review

        with patch("apps.contract_review.services.review.review_service.ReviewTaskRepository") as mock_repo_cls:
            mock_repo = MagicMock()
            mock_repo.get_by_id.return_value = None
            mock_repo_cls.return_value = mock_repo
            # 任务不存在时静默返回，不抛异常
            assert process_review(str(uuid.uuid4())) is None
            # process_review 返回类型恒为 None，`is None` 无法证伪「直接跳过」，
            # 必须断言可观测副作用：没有 CAS claim、没有任何状态写入。
            mock_repo.filter_by_status.assert_not_called()
            mock_repo.update.assert_not_called()

    @pytest.mark.parametrize("status", ["completed", "failed", "processing"])
    def test_process_review_task_already_completed(self, status):
        from apps.contract_review.services.review.review_service import process_review

        with patch("apps.contract_review.services.review.review_service.ReviewTaskRepository") as mock_repo_cls:
            mock_repo = MagicMock()
            mock_task = MagicMock()
            mock_task.status = status
            mock_repo.get_by_id.return_value = mock_task
            mock_repo_cls.return_value = mock_repo
            # 已完成/已失败/处理中的任务必须直接跳过，不重复处理
            assert process_review(str(uuid.uuid4())) is None
            # 终态护栏的可观测语义：不得 CAS claim（filter_by_status 链式 update）、
            # 不得写库，因此流水线不会被重跑。
            mock_repo.filter_by_status.assert_not_called()
            mock_repo.update.assert_not_called()

    # ---- 并行失败处理（回归：失败被吞仍 COMPLETED） --------------------------

    @staticmethod
    def _make_task(task_id):
        task = MagicMock()
        task.id = task_id
        task.status = "confirmed"
        task.original_file = "contract_review/uploads/x.docx"
        task.model_name = ""
        task.represented_party = "party_a"
        task.party_a = "甲方"
        task.party_b = "乙方"
        task.reviewer_name = "测试"
        task.selected_steps = ["contract_review", "review_report"]
        return task

    @classmethod
    def _patch_pipeline(cls, task, *, review_behavior, report_behavior):
        """补齐 process_review 走到并行分支所需的外部依赖替身（模块属性名 → mock）。

        behavior 传 Exception 实例表示「调用即抛错」，传其他值表示「正常返回该值」。
        """
        reviewer_instance = MagicMock()
        if isinstance(review_behavior, Exception):
            reviewer_instance.review_contract.side_effect = review_behavior
        else:
            reviewer_instance.review_contract.return_value = review_behavior
        if isinstance(report_behavior, Exception):
            reviewer_instance.generate_report.side_effect = report_behavior
        else:
            reviewer_instance.generate_report.return_value = report_behavior

        title_extractor = MagicMock()
        title_extractor.extract_title.return_value = "测试合同"

        extractor = MagicMock()
        extractor.extract_with_mapping.return_value = SimpleNamespace(paragraphs=[])

        doc = MagicMock()
        doc.paragraphs = []
        return {
            "ReviewTaskRepository": MagicMock(**{"return_value.get_by_id.return_value": task}),
            "to_media_abs": MagicMock(return_value=Path("/tmp/x.docx")),
            "Document": MagicMock(return_value=doc),
            "ContentExtractor": MagicMock(return_value=extractor),
            "get_llm_service": MagicMock(),
            "TitleExtractor": MagicMock(return_value=title_extractor),
            "generate_output_filename": MagicMock(return_value="测试合同_out.docx"),
            "ContractReviewer": MagicMock(return_value=reviewer_instance),
            "default_storage": MagicMock(**{"save.return_value": "contract_review_outputs/测试合同_out.docx"}),
            # 清单落库会摸真 DB，而本类验证的是「流水线编排」（失败怎么标记、
            # error_message 怎么留痕），不是持久化内部；落库行为由
            # test_review_revision_persist 单测覆盖。
            "_persist_revisions": MagicMock(return_value=0),
        }

    def test_process_review_parallel_all_failed_marks_failed(self):
        """并行 review/report 全失败：任务必须标 FAILED 并写 error_message，不得虚报 COMPLETED。"""
        from apps.contract_review.models.review_task import TaskStatus
        from apps.contract_review.services.review.review_service import process_review

        task_id = uuid.uuid4()
        task = self._make_task(task_id)
        patches = self._patch_pipeline(
            task,
            review_behavior=Exception("review LLM 挂了"),
            report_behavior=Exception("report LLM 挂了"),
        )
        with patch.multiple("apps.contract_review.services.review.review_service", **patches):
            process_review(str(task_id))

        repo = patches["ReviewTaskRepository"].return_value
        final_update = repo.update.call_args_list[-1].kwargs
        assert final_update["status"] == TaskStatus.FAILED
        assert "并行任务均失败" in final_update["error_message"]
        assert "review LLM 挂了" in final_update["error_message"]
        assert "report LLM 挂了" in final_update["error_message"]

    def test_process_review_parallel_partial_failure_completes_with_note(self):
        """部分失败：任务仍 COMPLETED，但 error_message 必须注明失败子任务。"""
        from apps.contract_review.models.review_task import TaskStatus
        from apps.contract_review.services.review.contract_reviewer import ReviewResult
        from apps.contract_review.services.review.review_service import process_review

        task_id = uuid.uuid4()
        task = self._make_task(task_id)
        patches = self._patch_pipeline(
            task,
            review_behavior=[ReviewResult(original="旧条款", suggested="新条款", reason="风险", paragraph_index=0)],
            report_behavior=Exception("report LLM 挂了"),
        )
        with patch.multiple("apps.contract_review.services.review.review_service", **patches):
            process_review(str(task_id))

        repo = patches["ReviewTaskRepository"].return_value
        all_updates = [c.kwargs for c in repo.update.call_args_list]
        partial_notes = [u for u in all_updates if "error_message" in u]
        assert any("1 项并行子任务失败" in u["error_message"] for u in partial_notes)
        final_update = all_updates[-1]
        assert final_update["status"] == TaskStatus.COMPLETED
        assert final_update["output_file"] == "contract_review_outputs/测试合同_out.docx"

    def test_process_review_cas_claim_lost_skips_pipeline(self):
        """CAS 抢占失败（条件更新命中 0 行）：任务已被其他 worker 接管，直接退出、不入流水线。"""
        from apps.contract_review.services.review.review_service import process_review

        task_id = uuid.uuid4()
        task = self._make_task(task_id)
        patches = self._patch_pipeline(task, review_behavior=None, report_behavior=None)
        repo = patches["ReviewTaskRepository"].return_value
        # 条件更新返回 0 行：本次 worker 未抢到 PROCESSING，必须立刻早退
        repo.filter_by_status.return_value.filter.return_value.update.return_value = 0

        with patch.multiple("apps.contract_review.services.review.review_service", **patches):
            assert process_review(str(task_id)) is None

        repo.update.assert_not_called()
