"""OnlyOffice 演示域：建会话 → 取文件 → 演示身份签 config → 证据面板。

**为什么整链一起测**：演示的真实性来自四件事同时成立——会话目录里有一份可编辑
副本、DS 能取到它、config 里的 user 是演示身份（修订才署名 Somchai）、证据面板
能从落盘 docx 里读回 `w:ins`/`w:del`/批注。任何一环断开，演示都会退化成录屏。

**边界也是重点**：`demo_actor` 是仓库里唯一的「代签身份」，只能作用于 demo 域；
真实合同路径带它必须 400，非法角色也必须 400。sid 32 hex 不可枚举，过期即 404。
"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import get_user_model

from apps.onlyoffice.config import OnlyOfficeConfig
from apps.onlyoffice.services import demo_session
from apps.onlyoffice.services.demo_session import DEMO_TTL_SECONDS, session_dir
from apps.onlyoffice.services.domain_registry import get_domain

CFG = OnlyOfficeConfig(
    docserver_url="http://ds.example:9980",
    internal_url="http://backend.example:8002",
    jwt_secret="unit-test-dummy-hs256-key-long-enough",  # pragma: allowlist secret
)

DISPLAY_NAME = "泰国工厂保安服务合同（中英双语）.docx"

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


@pytest.fixture
def user(db: Any) -> Any:
    return get_user_model().objects.create_user(username="demo-lawyer", password="x")


@pytest.fixture
def api_client() -> Any:
    from ninja.testing import TestClient

    from apiSystem.api import api_v1

    return TestClient(api_v1)


@pytest.fixture
def async_api_client() -> Any:
    from ninja.testing import TestAsyncClient

    from apiSystem.api import api_v1

    return TestAsyncClient(api_v1)


@pytest.fixture
def enabled_onlyoffice(monkeypatch: Any) -> None:
    """把 OnlyOffice 连接参数打桩成「已配置」，其余链路全走生产代码。"""
    from apps.onlyoffice.api import onlyoffice_api

    async def _cfg() -> OnlyOfficeConfig:
        return CFG

    monkeypatch.setattr(onlyoffice_api, "aget_config", _cfg)


def _create_session(api_client: Any, user: Any) -> dict[str, Any]:
    response = api_client.post("/onlyoffice/demo-session", user=user)
    assert response.status_code == 200, response.content
    body: dict[str, Any] = response.json()
    return body


def _session_directory(sid: str) -> Path:
    return Path(settings.MEDIA_ROOT) / "demo-sessions" / sid


def _editor_config(
    async_api_client: Any,
    user: Any,
    *,
    file_url: str,
    file_name: str = DISPLAY_NAME,
    actor: str = "",
) -> Any:
    params = {"file_url": file_url, "file_name": file_name, "mode": "edit"}
    if actor:
        params["demo_actor"] = actor
    path = "/onlyoffice/editor-config?" + urlencode(params)
    return async_to_sync(async_api_client.get)(path, user=user)


def _write_docx_with_evidence(path: Path) -> None:
    """写一份最小 docx（zip）：一条删除、一条插入、两条批注。

    不依赖 python-docx 的修订 API（它没有），直接写 OOXML part——证据端点读的
    就是这两个 part。批注 2 故意超长，用来锁 120 字截断。
    """
    document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="{_W}">
  <w:body>
    <w:p>
      <w:del w:id="2" w:author="王敏（协办）" w:date="2026-11-29T09:15:00Z">
        <w:r><w:delText>自交付日起五十年。</w:delText></w:r>
      </w:del>
      <w:ins w:id="1" w:author="Somchai（泰国顾问）" w:date="2026-11-29T10:20:00Z">
        <w:r><w:t>三十年，可续约一次</w:t></w:r>
      </w:ins>
    </w:p>
  </w:body>
</w:document>
""".encode()
    comments_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:comments xmlns:w="{_W}">
  <w:comment w:id="0" w:author="Somchai（泰国顾问）" w:date="2026-11-29T10:24:00Z">
    <w:p><w:r><w:t>ป.พ.พ. มาตรา 540 จำกัดการเช่าไม่เกิน 30 ปี</w:t></w:r></w:p>
  </w:comment>
  <w:comment w:id="1" w:author="张伟（主办）" w:date="2026-11-29T10:31:00Z">
    <w:p><w:r><w:t>{"长" * 150}</w:t></w:r></w:p>
  </w:comment>
</w:comments>
""".encode()
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/comments.xml", comments_xml)


@pytest.mark.django_db
class TestDemoMainPath:
    def test_create_file_config_evidence(
        self, api_client: Any, async_api_client: Any, enabled_onlyoffice: None, user: Any
    ) -> None:
        created = _create_session(api_client, user)
        sid = created["sid"]

        assert re.fullmatch(r"[0-9a-f]{32}", sid), "sid 必须是 uuid4().hex（32 hex）"
        assert created["file_url"] == f"/api/v1/onlyoffice/demo/{sid}/file"
        assert created["file_name"] == DISPLAY_NAME
        assert datetime.fromisoformat(created["expires_at"])

        directory = _session_directory(sid)
        assert (directory / "contract.docx").is_file()
        meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
        created_at = datetime.fromisoformat(meta["created_at"])
        expires_at = datetime.fromisoformat(meta["expires_at"])
        assert (expires_at - created_at).total_seconds() == DEMO_TTL_SECONDS

        file_response = api_client.get(f"/onlyoffice/demo/{sid}/file", user=user)
        assert file_response.status_code == 200
        assert file_response.content[:2] == b"PK", "返回的应是一份 docx"

        config_response = _editor_config(async_api_client, user, file_url=created["file_url"], actor="somchai")
        assert config_response.status_code == 200, config_response.content
        payload = config_response.json()
        assert payload["enabled"] is True
        assert payload["config"]["editorConfig"]["user"] == {
            "id": "demo:somchai",
            "name": "Somchai（泰国顾问）",
        }

        _write_docx_with_evidence(directory / "contract.docx")
        evidence_response = api_client.get(f"/onlyoffice/demo/{sid}/evidence", user=user)
        assert evidence_response.status_code == 200
        evidence = evidence_response.json()

        # 按 w:date 升序：王敏的删除(09:15) → Somchai 的插入(10:20) → 两条批注
        assert [item["kind"] for item in evidence["items"]] == ["del", "ins", "comment", "comment"]
        assert [item["author"] for item in evidence["items"]] == [
            "王敏（协办）",
            "Somchai（泰国顾问）",
            "Somchai（泰国顾问）",
            "张伟（主办）",
        ]
        assert evidence["items"][0]["text"] == "自交付日起五十年。", "w:del 的文本在 w:delText 里"
        assert evidence["items"][1]["text"] == "三十年，可续约一次"
        assert evidence["items"][2]["text"] == "ป.พ.พ. มาตรา 540 จำกัดการเช่าไม่เกิน 30 ปี"
        assert len(evidence["items"][3]["text"]) == 120, "证据文本截断 120 字"
        assert evidence["file_size"] > 0
        assert evidence["saved_at"]

    def test_two_actors_share_document_key(
        self, api_client: Any, async_api_client: Any, enabled_onlyoffice: None, user: Any
    ) -> None:
        """两个演示身份同开一份：DS 必须认为是同一文档（同 key），但 user 不同。"""
        created = _create_session(api_client, user)
        keys: dict[str, str] = {}
        names: dict[str, str] = {}
        for actor in ("zhang", "somchai"):
            response = _editor_config(async_api_client, user, file_url=created["file_url"], actor=actor)
            assert response.status_code == 200
            config = response.json()["config"]
            keys[actor] = config["document"]["key"]
            names[actor] = config["editorConfig"]["user"]["name"]

        assert keys["zhang"] == keys["somchai"], "同 key 才有 DS 实时协同"
        assert names["zhang"] == "张律师（主办）"
        assert names["somchai"] == "Somchai（泰国顾问）"


@pytest.mark.django_db
class TestDemoActorBoundary:
    def test_demo_actor_rejected_for_real_contract(self, async_api_client: Any, user: Any) -> None:
        """代签身份绝不能落到真实合同路径上。"""
        response = _editor_config(
            async_api_client,
            user,
            file_url=f"/api/v1/contract-review/{uuid4()}/download",
            file_name="真实合同.docx",
            actor="zhang",
        )
        assert response.status_code == 400
        assert "demo_actor" in response.json()["message"]

    def test_unknown_actor_rejected(self, api_client: Any, async_api_client: Any, user: Any) -> None:
        created = _create_session(api_client, user)
        response = _editor_config(async_api_client, user, file_url=created["file_url"], actor="hacker")
        assert response.status_code == 400
        assert "未知的演示角色" in response.json()["message"]


@pytest.mark.django_db
class TestDemoSessionExpiry:
    def test_expired_sid_is_404(self, api_client: Any, user: Any) -> None:
        created = _create_session(api_client, user)
        sid = created["sid"]
        meta_path = _session_directory(sid) / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["expires_at"] = "2000-01-01T00:00:00+08:00"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

        assert session_dir(sid) is None
        assert api_client.get(f"/onlyoffice/demo/{sid}/file", user=user).status_code == 404
        assert api_client.get(f"/onlyoffice/demo/{sid}/evidence", user=user).status_code == 404

    @pytest.mark.parametrize("sid", ["not-a-sid", "f" * 31, "F" * 32, "g" * 32])
    def test_malformed_sid_is_404(self, api_client: Any, user: Any, sid: str) -> None:
        assert api_client.get(f"/onlyoffice/demo/{sid}/file", user=user).status_code == 404
        # 还要确认没有磁盘副作用：畸形 sid 不该被当成目录名建出来
        assert session_dir(sid) is None


@pytest.mark.django_db
class TestDemoDomainHooks:
    def test_resolve_for_proxy_returns_session_copy(self, api_client: Any, user: Any) -> None:
        created = _create_session(api_client, user)
        domain = get_domain("demo")
        assert domain is not None and domain.resolve_for_proxy is not None

        path = domain.resolve_for_proxy(user, created["sid"], "")
        assert path is not None
        assert path.name == "contract.docx"

    def test_resolve_for_proxy_rejects_unknown_sid(self, user: Any) -> None:
        domain = get_domain("demo")
        assert domain is not None and domain.resolve_for_proxy is not None
        assert domain.resolve_for_proxy(user, "a" * 32, "") is None

    def test_adopt_edited_overwrites_copy_not_template(self, api_client: Any, user: Any) -> None:
        created = _create_session(api_client, user)
        sid = created["sid"]
        template_before = demo_session.DEMO_SOURCE_FILE.read_bytes()

        class _Session:
            source_path = f"/api/v1/onlyoffice/demo/{sid}/file"

        domain = get_domain("demo")
        assert domain is not None
        saved = domain.adopt_edited(_Session(), b"edited-bytes", 1)

        assert saved == f"{sid}:contract.docx"
        assert (_session_directory(sid) / "contract.docx").read_bytes() == b"edited-bytes"
        assert demo_session.DEMO_SOURCE_FILE.read_bytes() == template_before

    def test_adopt_edited_rejects_cross_domain_session(self) -> None:
        class _Session:
            source_path = "/api/v1/contracts/318/folder-file?subpath=a.docx"

        domain = get_domain("demo")
        assert domain is not None
        with pytest.raises(RuntimeError):
            domain.adopt_edited(_Session(), b"x", 1)
