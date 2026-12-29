"""`oa_data_models` 中性 DTO 契约测试（多律所 OA P2）。

钉住两件事：
- `OAListCaseCandidate` 字段顺序 / 默认值 / 等值语义（上提到 `oa_data_models` 后保持原样）；
- `jtn/case_import/models.py` 的 `OAListCaseCandidate` 是同一类对象的 re-export
  （原 import 路径继续可用，且与中性模块解析到同一个 `is` 对象）。
"""

from __future__ import annotations

from dataclasses import MISSING, fields
from typing import Any

from apps.oa_filing.services import oa_data_models
from apps.oa_filing.services.oa_data_models import OAListCaseCandidate
from apps.oa_filing.services.oa_scripts.jtn.case_import import models as jtn_case_import_models
from apps.oa_filing.services.oa_scripts.jtn.case_import.models import OAListCaseCandidate as JtnOAListCaseCandidate

# 全部为占位示例数据
_CASE_NO = "demo-case-no-1"
_CASE_NAME = "示例案件名称"
_KEYID = "key-1"
_DETAIL_URL = "https://oa.example.com/case/key-1"


def _make_candidate(**overrides: Any) -> OAListCaseCandidate:
    payload: dict[str, Any] = {
        "case_no": _CASE_NO,
        "case_name": _CASE_NAME,
        "keyid": _KEYID,
        "detail_url": _DETAIL_URL,
    }
    payload.update(overrides)
    return OAListCaseCandidate(**payload)


class TestOAListCaseCandidateDTO:
    def test_fields_order_and_defaults_match_legacy_dataclass(self) -> None:
        """字段顺序与默认值保持与 JTN 侧原定义一致（全部必填、无默认）。"""
        candidates = fields(OAListCaseCandidate)
        assert [f.name for f in candidates] == ["case_no", "case_name", "keyid", "detail_url"]
        for f in candidates:
            assert f.default is MISSING
            assert f.default_factory is MISSING
            assert f.type == "str" or f.type is str

    def test_equality_and_construction(self) -> None:
        left = _make_candidate()
        right = OAListCaseCandidate(
            case_no=_CASE_NO,
            case_name=_CASE_NAME,
            keyid=_KEYID,
            detail_url=_DETAIL_URL,
        )
        assert left == right
        assert left != _make_candidate(keyid="key-2")


class TestJtnReExportIdentity:
    def test_jtn_models_reexports_same_class_object(self) -> None:
        """`jtn.case_import.models.OAListCaseCandidate` 必须是中性类的同一对象。"""
        assert jtn_case_import_models.OAListCaseCandidate is oa_data_models.OAListCaseCandidate
        assert JtnOAListCaseCandidate is OAListCaseCandidate

    def test_jtn_package_reexport_also_resolves_to_same_class_object(self) -> None:
        """`jtn.case_import` 包级 re-export 也指向同一类对象（原 import 路径全兼容）。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_import import OAListCaseCandidate as pkg_reexport

        assert pkg_reexport is oa_data_models.OAListCaseCandidate
