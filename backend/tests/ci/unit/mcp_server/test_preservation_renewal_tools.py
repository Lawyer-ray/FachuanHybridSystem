"""续封申请书 MCP tools 的单元测试。

这组工具的契约是「agent 只能抽/改/算/渲染，四个动作都落到确定性实现上」，所以测试的
重心不是 HTTP，而是：改字段有没有真的重算到期日、算期限有没有跟后端口径一致、
非法路径会不会被静默吞掉（吞掉是设计：agent 猜错字段名不该 500）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from mcp_server.tools.documents import preservation_renewal as tools


class _FakeClient:
    def __init__(self) -> None:
        self.uploaded: list[Any] = []
        self.downloaded: list[tuple[str, str, dict[str, Any]]] = []
        self.requested: list[tuple[str, dict[str, Any]]] = []

    def upload(self, path: str, files: Any, data: dict[str, Any] | None = None) -> Any:
        self.uploaded.append((path, files))
        return {"court_name": "佛山市南海区人民法院", "measures": []}

    def download(self, path: str, *, method: str = "GET", **kwargs: Any) -> tuple[bytes, str, str]:
        self.downloaded.append((path, method, kwargs.get("json") or {}))
        return (
            b"DOCXBYTES",
            "续封申请书.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def get(self, path: str, **kwargs: Any) -> Any:
        self.requested.append((path, kwargs.get("params") or {}))
        return {"items": [], "total": 0}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> _FakeClient:
    client = _FakeClient()
    monkeypatch.setattr(tools, "client", client)
    return client


@pytest.fixture
def file_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """把允许读取的根收敛到 tmp_path。

    默认白名单只放收件箱/上传目录（``FACHUAN_MCP_FILE_ROOTS`` 不配时），测试文件的 tmp 路径
    不在里面，所以需要测试用到的用例都显式配上。
    """
    monkeypatch.setenv("FACHUAN_MCP_FILE_ROOTS", str(tmp_path))
    return tmp_path


def _draft() -> dict[str, Any]:
    return {
        "court_name": "佛山市南海区人民法院",
        "execution_number": "（20XX）粤01执恢1号",
        "ruling_number": "",
        "ruling_date": "2025-05-08",
        "applicant": {
            "name": "某某公司",
            "client_type": "legal",
            "id_number": "",
            "address": "",
            "credit_code": "",
            "legal_rep": "",
            "phone": "",
        },
        "respondents": [],
        "measures": [
            {
                "debtor": "王五",
                "asset_type": "bank_deposit",
                "institution": "广东南海农村商业银行",
                "account_tail": "1800",
                "asset_detail": "",
                "freeze_start": "2025-01-16",
                "term_months": 12,
                "freeze_end": "2026-01-15",
                "derivation": "text",
            }
        ],
        "facts_paragraph": "",
        "missing": [],
        "warnings": [],
        "degraded": False,
    }


def test_extract_uploads_every_file_under_files_field(fake: _FakeClient, file_root: Path) -> None:
    first = file_root / "裁定书.pdf"
    second = file_root / "告知书.pdf"
    first.write_bytes(b"%PDF-1")
    second.write_bytes(b"%PDF-2")

    result = tools.extract_renewal_draft([str(first), str(second)])

    assert result["court_name"] == "佛山市南海区人民法院"
    path, files = fake.uploaded[0]
    assert path == "/documents/preservation-renewal/extract"
    # 后端收的是列表字段 `files`，两份都要在里面
    assert [entry[0] for entry in files] == ["files", "files"]
    assert {entry[1][0] for entry in files} == {"裁定书.pdf", "告知书.pdf"}


def test_extract_rejects_path_outside_allowed_roots(
    fake: _FakeClient, file_root: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "案件卷宗.pdf"
    outside.write_bytes(b"%PDF-1")

    with pytest.raises(ValueError, match="不在允许读取的目录内"):
        tools.extract_renewal_draft([str(outside)])

    assert fake.uploaded == []


def test_extract_rejects_symlink_escaping_allowed_root(fake: _FakeClient, file_root: Path) -> None:
    outside = file_root.parent / "根外文件.pdf"
    outside.write_bytes(b"%PDF-1")
    link = file_root / "便捷方式.pdf"
    link.symlink_to(outside)

    # 根内的链接指向根外：解析后校验会拦，链接本身也直接拒
    with pytest.raises(ValueError, match="符号链接"):
        tools.extract_renewal_draft([str(link)])

    assert fake.uploaded == []


def test_extract_rejects_when_total_bytes_exceeded(
    fake: _FakeClient, file_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert tools._MAX_FILE_BYTES == 20 * 1024 * 1024
    assert tools._MAX_TOTAL_BYTES == 40 * 1024 * 1024
    monkeypatch.setattr(tools, "_MAX_TOTAL_BYTES", 10)
    first = file_root / "裁定书.pdf"
    second = file_root / "告知书.pdf"
    first.write_bytes(b"12345678")
    second.write_bytes(b"12345678")

    with pytest.raises(ValueError, match="合计不能超过"):
        tools.extract_renewal_draft([str(first), str(second)])

    assert fake.uploaded == []


def test_extract_rejects_single_file_over_limit(
    fake: _FakeClient, file_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools, "_MAX_FILE_BYTES", 4)
    too_big = file_root / "扫描件.pdf"
    too_big.write_bytes(b"%PDF-1")

    with pytest.raises(ValueError, match="单个文书不能超过"):
        tools.extract_renewal_draft([str(too_big)])

    assert fake.uploaded == []


def test_update_recomputes_end_date_when_start_moves(fake: _FakeClient) -> None:
    result = tools.update_renewal_draft(_draft(), [{"path": "measures[0].freeze_start", "value": "2026-01-16"}])

    assert result["measures"][0]["freeze_start"] == "2026-01-16"
    # 旧止点必须被丢掉重算，否则律师改了起始日、纸上还印着去年的到期日
    assert result["measures"][0]["freeze_end"] == "2027-01-16"
    assert result["measures"][0]["derivation"] == "computed"
    assert result["changed"] == ["measures[0].freeze_start"]


def test_update_keeps_explicit_end_for_unrelated_field(fake: _FakeClient) -> None:
    result = tools.update_renewal_draft(_draft(), [{"path": "court_name", "value": "佛山市中级人民法院"}])

    assert result["court_name"] == "佛山市中级人民法院"
    assert result["measures"][0]["freeze_end"] == "2026-01-15"
    assert result["measures"][0]["derivation"] == "text"


def test_update_ignores_unknown_path_instead_of_raising(fake: _FakeClient) -> None:
    result = tools.update_renewal_draft(
        _draft(),
        [{"path": "measures[9].freeze_start", "value": "2026-01-16"}, {"path": "nope.nope", "value": 1}],
    )
    assert result["changed"] == []
    assert result["measures"][0]["freeze_start"] == "2025-01-16"


def test_resolve_window_matches_backend_rules() -> None:
    computed = tools.resolve_renewal_window(asset_type="real_estate", freeze_start="2025-01-16")
    assert computed["freeze_end"] == "2028-01-16"
    assert computed["term_text"] == "三年"
    assert computed["derivation"] == "computed"

    written = tools.resolve_renewal_window(
        asset_type="bank_deposit", freeze_start="2025-01-16", freeze_end="2026-01-15"
    )
    assert written["derivation"] == "text"
    assert written["term_months"] == 12
    assert written["contradicts"] is False


def test_resolve_window_flags_contradiction() -> None:
    result = tools.resolve_renewal_window(
        asset_type="bank_deposit",
        freeze_start="2025-01-16",
        freeze_months=12,
        freeze_end="2027-01-16",
    )
    assert result["contradicts"] is True


def test_render_returns_base64_and_hits_render_endpoint(fake: _FakeClient) -> None:
    result = tools.render_renewal_application(_draft())

    assert result["data_base64"] == "RE9DWEJZVEVT"
    assert result["filename"].endswith(".docx")
    path, method, payload = fake.downloaded[0]
    assert (path, method) == ("/documents/preservation-renewal/render", "POST")
    assert payload["execution_number"] == "（20XX）粤01执恢1号"


def test_list_records_passes_status_filter(fake: _FakeClient) -> None:
    tools.list_renewal_records(status="success", limit=5)

    path, params = fake.requested[0]
    assert path == "/documents/preservation-renewal/records"
    assert params == {"limit": 5, "status": "success"}
