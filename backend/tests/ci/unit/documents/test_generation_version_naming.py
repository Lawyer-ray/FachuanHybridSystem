"""生成文档版本号探测测试。

背景：文件名模板（FilenameTemplateService）默认产出全角括号「（）」，而补充协议服务的
旧探测正则用半角括号，max_version 恒 0 导致同日重生成永远 V1、云存储覆盖旧文件。
现已收敛为 pipeline/naming.find_max_doc_version 共享 helper（全角/半角均兼容）。
"""

from __future__ import annotations

from datetime import date as _date
from unittest.mock import MagicMock, patch

from apps.core.services.filename_template_service import GENERATED_DOC_DEFAULT, FilenameTemplateService
from apps.documents.services.generation.contract_generation_service import ContractGenerationService
from apps.documents.services.generation.pipeline.naming import (
    _today_compact,
    contract_docx_filename,
    find_max_doc_version,
    supplementary_agreement_docx_filename,
)
from apps.documents.services.generation.supplementary_agreement_generation_service import (
    SupplementaryAgreementGenerationService,
)

# 日期必须**在用例执行时**取（`_today_compact()`），不能在模块导入时算成一个常量。
#
# 2026-12-03 实证（本 PR 的 backend-unit-coverage 红了两次里的第二次）：
# pytest 在上海时间 23:45 **收集**测试、跑完 27 分钟、到 00:12 才**执行**到这两条 →
# 模块级 `_today_compact()` 定格在前一天，而实现调用 `_today_compact()` 拿到新的一天 →
# 造出来的文件名日期与探测用的 date_str 差一天 → 断言 'V1' == 'V2'。
# 也就是说：口径对了（都用 timezone.localdate）也照样红，因为**求值时机**不对。
# 所以这里不再存常量，用例里直接调 `_today_compact()`。


def _render_default_template():
    """文件名模板默认值（免 DB 读取，与 FilenameTemplateService 缺省行为一致）。"""
    return patch.object(FilenameTemplateService, "get_template", return_value=GENERATED_DOC_DEFAULT)


def _make_binding_service(tmp_path, get_method: str):
    """构造本地存储的 folder_binding_service 替身，子目录固定 supplementary_agreements。"""
    binding = MagicMock()
    binding.folder_path = str(tmp_path)
    binding.storage_type = "local"
    fbs = MagicMock()
    getattr(fbs, get_method).return_value = binding
    fbs._resolve_subdir_path.return_value = "subdir"
    subdir = tmp_path / "subdir"
    subdir.mkdir(exist_ok=True)
    return fbs, subdir


class TestFindMaxDocVersion:
    """共享 helper：全角/半角括号都能解析出版本号"""

    def test_fullwidth_parens(self):
        names = [f"补充协议一（王小三案件）V1_{_today_compact()}.docx"]
        assert find_max_doc_version(names=names, doc_type="补充协议一", case_name="王小三案件", date_str=_today_compact()) == 1

    def test_halfwidth_parens(self):
        names = [f"补充协议一(王小三案件)V1_{_today_compact()}.docx"]
        assert find_max_doc_version(names=names, doc_type="补充协议一", case_name="王小三案件", date_str=_today_compact()) == 1

    def test_returns_max_version(self):
        names = [
            f"补充协议一（王小三案件）V1_{_today_compact()}.docx",
            f"补充协议一（王小三案件）V3_{_today_compact()}.docx",
            f"补充协议一（王小三案件）V2_{_today_compact()}.docx",
        ]
        assert find_max_doc_version(names=names, doc_type="补充协议一", case_name="王小三案件", date_str=_today_compact()) == 3

    def test_no_match_returns_zero(self):
        names = [f"其他协议（别的案件）V5_{_today_compact()}.docx", "readme.txt"]
        assert find_max_doc_version(names=names, doc_type="补充协议一", case_name="王小三案件", date_str=_today_compact()) == 0

    def test_different_date_not_counted(self):
        names = ["补充协议一（王小三案件）V9_19990101.docx"]
        assert find_max_doc_version(names=names, doc_type="补充协议一", case_name="王小三案件", date_str=_today_compact()) == 0

    def test_mixed_parens_within_one_name(self):
        """模板渲染或手工改名可能产出半开全闭等混合形态，也应兼容。"""
        names = [f"补充协议一(王小三案件）V2_{_today_compact()}.docx"]
        assert find_max_doc_version(names=names, doc_type="补充协议一", case_name="王小三案件", date_str=_today_compact()) == 2


class TestSupplementaryAgreementNextVersion:
    """补充协议 _get_next_version：文件名模板产出的全角括号必须能被探测到"""

    def _svc(self, tmp_path):
        fbs, _subdir = _make_binding_service(tmp_path, "get_binding_for_contract")
        return SupplementaryAgreementGenerationService(folder_binding_service=fbs)

    def test_empty_folder_returns_v1(self, tmp_path):
        svc = self._svc(tmp_path)
        assert svc._get_next_version(1, "补充协议一", "王小三案件", "supplementary_agreements") == "V1"

    def test_existing_fullwidth_v1_yields_v2(self, tmp_path):
        """文件名模板默认产出全角「（）」：已有 V1 时再次生成必须得 V2（不再覆盖）。"""
        svc = self._svc(tmp_path)
        # 按真实产出链路生成文件名并落盘，保证括号形态与产线一致
        with _render_default_template():
            filename = supplementary_agreement_docx_filename(
                agreement_name="补充协议一", contract_name="王小三案件", version="V1"
            )
        assert "（" in filename  # 模板默认全角
        (tmp_path / "subdir" / filename).write_bytes(b"docx")

        assert svc._get_next_version(1, "补充协议一", "王小三案件", "supplementary_agreements") == "V2"

    def test_existing_halfwidth_v1_yields_v2(self, tmp_path):
        """历史/手工命名的半角括号文件同样要被识别。"""
        svc = self._svc(tmp_path)
        (tmp_path / "subdir" / f"补充协议一(王小三案件)V1_{_today_compact()}.docx").write_bytes(b"docx")

        assert svc._get_next_version(1, "补充协议一", "王小三案件", "supplementary_agreements") == "V2"

    def test_no_binding_service_returns_v1(self):
        svc = SupplementaryAgreementGenerationService()
        assert svc._get_next_version(1, "补充协议一", "王小三案件", "supplementary_agreements") == "V1"


class TestContractGenerationNextVersion:
    """合同生成 _get_next_version 收敛到同一 helper 后仍正确（全角主路径 + 半角兜底）"""

    def _svc(self, tmp_path):
        fbs, _subdir = _make_binding_service(tmp_path, "get_binding")
        return ContractGenerationService(folder_binding_service=fbs)

    def test_existing_fullwidth_v1_yields_v2(self, tmp_path):
        svc = self._svc(tmp_path)
        with _render_default_template():
            filename = contract_docx_filename(template_name="聘请合同", contract_name="王小三案件", version="V1")
        assert "（" in filename
        (tmp_path / "subdir" / filename).write_bytes(b"docx")

        assert svc._get_next_version(1, "聘请合同", "王小三案件", "contract_documents") == "V2"

    def test_existing_halfwidth_v1_yields_v2(self, tmp_path):
        svc = self._svc(tmp_path)
        (tmp_path / "subdir" / f"聘请合同(王小三案件)V1_{_today_compact()}.docx").write_bytes(b"docx")

        assert svc._get_next_version(1, "聘请合同", "王小三案件", "contract_documents") == "V2"


class TestTodayCompactUsesProjectTimezone:
    """日期口径必须走 ``timezone.localdate()``，不能是宿主机时区。

    回归锚点（main 上真实偶发红）：CI runner 是 UTC，本机是 Asia/Shanghai。
    在上海时间 00:00–08:00 之间，宿主机 ``date.today()`` 仍是前一天，而业务侧
    （``TIME_ZONE = Asia/Shanghai``）已经跨天 → 写入时算的文件名日期与探测时的
    日期差一天 → ``find_max_doc_version`` 匹配不到 → 版本号恒 ``V1``，
    断言 ``'V1' == 'V2'`` 失败；作业跑得快就绿、跑得慢就红。
    """

    def test_uses_localdate_not_host_date(self):
        """把 localdate 钉死成「明天」，实现必须跟着它走而不是跟着宿主机走。

        这样验的理由：直接 mock timezone.now() 对 date.today() 实现**不敏感**
        （后者压根不读 timezone），测试会假绿。改成钉 ``localdate`` 后，
        只有真正调用 ``timezone.localdate()`` 的实现才会返回钉死的值。
        """
        from unittest.mock import patch

        with patch("django.utils.timezone.localdate", return_value=_date(2099, 12, 31)):
            assert _today_compact() == "20991231", (
                "_today_compact() 没走 timezone.localdate()。若退回 date.today()，"
                "CI（UTC）在上海时间 00:00–08:00 会与业务日期差一天，导致版本号恒 V1。"
            )

    def test_agrees_with_localdate(self):
        from django.utils import timezone

        assert _today_compact() == timezone.localdate().strftime("%Y%m%d")
