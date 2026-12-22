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

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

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
