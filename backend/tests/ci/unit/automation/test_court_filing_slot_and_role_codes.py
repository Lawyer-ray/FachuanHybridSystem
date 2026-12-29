"""一张网立案：材料槽位信号补 original_filename + 当事人诉讼地位码与前端模板一致。

回归两个真实缺陷（案件 399 一审立案）：

1. 附件落盘后的 `file.name` 是 UUID（`case_logs/2026/12/<uuid>.pdf`），
   用户能看懂的「起诉证据清单」等关键词只在 `original_filename` 里；
   `_build_material_slot_signals` 没收它，证据清单被 `_match_slot` 兜底到 slot 5
   「其他材料」，而不是 slot 3「证据目录及证据材料」。
2. `PARTY_ROLE_CODES.third_party` 用了 `1501_030109-3`，一张网前端
   `getSflxArr('1501_000001-0301')` 的映射只有 -1/-2/-5（第三人 = -5）；
   `getRylx` 对 -3 返回 undefined，完善案件信息页 `wylaTemplate[undefined]` 抛错，
   整个当事人/代理人区渲染为空（页面上全是空的）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

try:
    from plugins.court_filing_http import constants as filing_http_constants
except ImportError:
    pytest.skip("court automation plugins not installed", allow_module_level=True)


class TestMaterialSlotUsesOriginalFilename:
    def test_evidence_list_original_filename_routes_to_slot_3(self) -> None:
        """案名/type 只是泛化的「材料清单」，但原始文件名含「起诉证据清单」。"""
        from plugins.court_automation.filing.helpers import _match_slot

        attachment = SimpleNamespace(
            file=SimpleNamespace(name="case_logs/2026/12/c24a57eac9d5403c9f29c032601076c6.pdf"),
            original_filename="6-起诉证据清单（初稿-缺内档）V1_20261208.pdf",
            log=SimpleNamespace(content="自动捕获材料"),
        )
        material = SimpleNamespace(type_name="材料清单", type=None, source_attachment=attachment)
        slot = _match_slot(
            material=material,
            file_path=Path("/tmp/case_logs/2026/12/c24a57eac9d5403c9f29c032601076c6.pdf"),
            filing_type="civil",
        )
        assert slot == "3"

    def test_original_filename_does_not_break_type_name_priority(self) -> None:
        """type_name 强命中仍是最高权重（起诉状 type_name → slot 0 不变）。"""
        from plugins.court_automation.filing.helpers import _match_slot

        attachment = SimpleNamespace(
            file=SimpleNamespace(name="case_logs/2026/12/xyz.pdf"),
            original_filename="1-民事起诉状.pdf",
            log=None,
        )
        material = SimpleNamespace(type_name="起诉状", type=None, source_attachment=attachment)
        slot = _match_slot(
            material=material,
            file_path=Path("/tmp/xyz.pdf"),
            filing_type="civil",
        )
        assert slot == "0"


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("plaintiff", "1501_030109-1"),
        ("defendant", "1501_030109-2"),
        ("third_party", "1501_030109-5"),
    ],
)
def test_party_role_codes_match_court_frontend_map(role: str, expected: str) -> None:
    """民事一审诉讼地位码必须与前端 getSflxArr（-1 原告 / -2 被告 / -5 第三人）一致。"""
    assert filing_http_constants.PARTY_ROLE_CODES[role] == expected


class TestEvidenceListAndDetailSameSlot:
    """证据清单与证据明细同属 slot 3（证据目录及证据材料），不再因文件名差异掉到 slot 5。"""

    def test_evidence_list_and_detail_match_slot_3(self) -> None:
        from plugins.court_automation.filing.helpers import _match_slot

        for type_name, filename in (
            ("证据目录", "原告证据清单一（测试案件）.pdf"),
            ("证据材料", "原告证据明细一（测试案件）.pdf"),
            ("材料清单", "原告证据清单一（测试案件）.pdf"),
            ("主要证据材料", "原告证据明细一（测试案件）.pdf"),
        ):
            attachment = SimpleNamespace(
                file=SimpleNamespace(name="case_logs/2026/12/abc.pdf"),
                original_filename=filename,
                log=None,
            )
            material = SimpleNamespace(type_name=type_name, type=None, source_attachment=attachment)
            slot = _match_slot(
                material=material,
                file_path=Path("/tmp/case_logs/2026/12/abc.pdf"),
                filing_type="civil",
            )
            assert slot == "3", f"{type_name} / {filename} 应落到 slot 3，实际 {slot}"

    def test_evidence_list_and_detail_share_materials_map_slot(self, tmp_path: Path) -> None:
        """扫描归案保存下来的两份材料必须同时出现在 materials_map[\"3\"]。"""
        from plugins.court_automation.filing.helpers import _build_materials_map

        list_path = tmp_path / "stored-a.pdf"
        detail_path = tmp_path / "stored-b.pdf"
        list_path.write_bytes(b"%PDF-1.4\n")
        detail_path.write_bytes(b"%PDF-1.4\n")

        def _material(path: Path, type_name: str, original_filename: str) -> SimpleNamespace:
            attachment = SimpleNamespace(
                file=SimpleNamespace(path=str(path)),
                original_filename=original_filename,
                log=None,
            )
            return SimpleNamespace(
                source_attachment_id=1,
                source_attachment=attachment,
                type_name=type_name,
                type=None,
            )

        materials = [
            _material(list_path, "证据目录", "原告证据清单一（测试案件）.pdf"),
            _material(detail_path, "证据材料", "原告证据明细一（测试案件）.pdf"),
        ]

        class _FakeQuerySet:
            def filter(self, *a: object, **k: object) -> _FakeQuerySet:
                return self

            def select_related(self, *a: object, **k: object) -> _FakeQuerySet:
                return self

            def order_by(self, *a: object, **k: object) -> _FakeQuerySet:
                return self

            def exists(self) -> bool:
                return True

            def __iter__(self) -> object:
                return iter(materials)

        qs = _FakeQuerySet()
        with (
            patch("apps.cases.models.CaseMaterial") as mock_cm,
            patch("apps.cases.models.CaseMaterialCategory") as mock_cat,
            patch("apps.cases.models.CaseMaterialSide") as mock_side,
        ):
            mock_cat.PARTY = "party"
            mock_side.OUR = "our"
            mock_cm.objects.filter.return_value = qs
            result = _build_materials_map(case=object(), filing_type="civil")

        assert "3" in result
        names = [name for _path, name in result["3"]]
        assert names == ["原告证据清单一（测试案件）.pdf", "原告证据明细一（测试案件）.pdf"]
        assert "5" not in result


class TestHttpUploadEvidenceSameCllx:
    """HTTP 主链路：同一槽位的证据清单/证据明细用同一个 cllx 与 ssclid，xh 递增。"""

    def test_slot_3_constants_point_to_evidence_materials(self) -> None:
        assert filing_http_constants.MATERIAL_CLLX["3"] == "11800016-4"
        assert filing_http_constants.MATERIAL_CLMC["3"] == "证据目录及证据材料"

    def test_both_files_uploaded_with_same_cllx_and_ssclid(self, tmp_path: Path) -> None:
        from plugins.court_filing_http.filing_flow_mixin import FilingFlowMixin

        class _Service(FilingFlowMixin):
            def __init__(self) -> None:
                self.calls: list[dict[str, object]] = []

            async def _extract_material_slot_ids(self, layyid: str) -> dict[str, str]:
                return {"11800016-4": "ssclid-evidence"}

            async def _upload_material(
                self,
                layyid: str,
                fyid: str,
                file_path: str,
                cllx: str,
                clmc: str,
                *,
                ssclid: str | None = None,
                xh: int = 1,
                original_filename: str = "",
            ) -> None:
                self.calls.append(
                    {
                        "file_path": file_path,
                        "cllx": cllx,
                        "clmc": clmc,
                        "ssclid": ssclid,
                        "xh": xh,
                        "original_filename": original_filename,
                    }
                )

        f1 = tmp_path / "a.pdf"
        f2 = tmp_path / "b.pdf"
        f1.write_bytes(b"%PDF-1.4\n")
        f2.write_bytes(b"%PDF-1.4\n")
        svc = _Service()
        asyncio.run(
            svc._upload_materials(
                layyid="layyid-1",
                fyid="fyid-1",
                case_data={
                    "materials": {
                        "3": [
                            (str(f1), "原告证据清单一（测试案件）.pdf"),
                            (str(f2), "原告证据明细一（测试案件）.pdf"),
                        ]
                    }
                },
                is_exec=False,
            )
        )

        assert [c["cllx"] for c in svc.calls] == ["11800016-4", "11800016-4"]
        assert [c["clmc"] for c in svc.calls] == ["证据目录及证据材料", "证据目录及证据材料"]
        assert {c["ssclid"] for c in svc.calls} == {"ssclid-evidence"}
        assert sorted(int(c["xh"]) for c in svc.calls) == [1, 2]
