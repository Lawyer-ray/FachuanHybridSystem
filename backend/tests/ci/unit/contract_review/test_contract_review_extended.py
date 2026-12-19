"""Extended tests for contract_review services - format_normalizer."""

from __future__ import annotations

import ast
from pathlib import Path


class TestDocxFormatNormalizer:
    """format_normalizer 包根再导出 + DocxFormatNormalizer 构造行为。"""

    def test_package_root_reexport_derives_default_output_path(self, tmp_path):
        from apps.contract_review.services.format_normalizer import DocxFormatNormalizer

        normalizer = DocxFormatNormalizer(tmp_path / "input.docx")

        assert normalizer.output_path == tmp_path / "input_规范化.docx"


class TestContractReviewWiring:
    """wiring.get_review_service 返回 ReviewService。"""

    def test_get_review_service_returns_review_service(self):
        from apps.contract_review.services import wiring
        from apps.contract_review.services.review.review_service import ReviewService

        assert isinstance(wiring.get_review_service(), ReviewService)


class TestContractReviewExceptions:
    """exceptions 模块的异常层级。"""

    def test_specific_errors_derive_from_contract_review_error(self):
        from apps.contract_review.services import exceptions

        assert issubclass(exceptions.ExtractionError, exceptions.ContractReviewError)
        assert issubclass(exceptions.ParsingError, exceptions.ContractReviewError)


def _is_not_none_only(func: ast.FunctionDef) -> bool:
    asserts = [n for n in ast.walk(func) if isinstance(n, ast.Assert)]
    return bool(asserts) and all(
        isinstance(a.test, ast.Compare)
        and isinstance(a.test.ops[0], ast.IsNot)
        and isinstance(a.test.comparators[0], ast.Constant)
        and a.test.comparators[0].value is None
        for a in asserts
    )


def test_cases_assert_behavior_not_import_only():
    """本文件不得退回「只 import + assert X is not None」的永真用例。"""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    tautological = [
        n.name
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name.startswith("test_") and _is_not_none_only(n)
    ]
    assert not tautological, f"import-only 永真用例：{sorted(tautological)}"
