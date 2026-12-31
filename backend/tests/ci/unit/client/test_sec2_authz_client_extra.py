"""第二波安全修复（authz-client-extra）回归测试。

覆盖四条发现：
- 059-be-client-3：bind-merged 只接受 ``client_id_cards/merged_<12hex>.pdf``，同一路径不得挂到多个客户；
  媒体 ACL 对多归属歧义 fail-closed（``client_media_ambiguous``）；
- 059-be-client-4：同步证件识别要求 ``client.view_client``，客户端传入的 model 非本地平台一律清空；
- 061-be-client-2：co-parties 聚合受 ``ContractAccessPolicy`` 合同级过滤（与 related-items 同口径）。

占位数据全部虚构，不涉真实姓名/证件号/手机号。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission
from django.test import RequestFactory

from apps.client.adapters.co_party_adapter import CoPartyAdapter
from apps.client.api import clientidentitydoc_api as api
from apps.client.models import Client, ClientIdentityDoc
from apps.client.services.client_identity_doc_service import ClientIdentityDocService
from apps.core.exceptions import ValidationException
from apps.organization.models import LawFirm, Lawyer


def _user(firm: LawFirm, *, view_client: bool = True, change_client: bool = False) -> Lawyer:
    user = Lawyer.objects.create_user(username=f"sec2-{uuid4().hex[:12]}", password=None, law_firm=firm)
    if view_client:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="client", codename="view_client"))
    if change_client:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="client", codename="change_client"))
    return user


def _client(user: Lawyer | None, name: str | None = None) -> Client:
    return Client.objects.create(
        name=name or f"占位客户-{uuid4().hex[:8]}",
        client_type=Client.NATURAL,
        owner=user,
    )


# ── 059-be-client-3：bind-merged 路径白名单 + 媒体归属歧义拒绝 ──────────────


class TestBindMergedPathWhitelist:
    @pytest.mark.parametrize(
        "path,expected",
        [
            ("client_id_cards/merged_0123456789ab.pdf", True),
            ("/client_id_cards/merged_0123456789ab.pdf", True),
            ("media/client_id_cards/merged_0123456789ab.pdf", True),
            # 他人证件路径 / 任意 media 路径 / 穿越 / 非标准文件名一律拒绝
            ("client_docs/7/id_card.pdf", False),
            ("client_id_cards/merged_0123456789ab.jpg", False),
            ("client_id_cards/../client_docs/7/id_card.pdf", False),
            ("client_id_cards/merged_short.pdf", False),
            ("client_id_cards/merged_0123456789ab.pdf.exe", False),
            ("", False),
        ],
    )
    def test_path_matcher(self, path: str, expected: bool) -> None:
        assert api._is_merged_id_card_path(path) is expected

    def test_bind_merged_rejects_foreign_doc_path(self) -> None:
        """把他人证件 file_path 传给 bind-merged，必须在入口 422/Validation 拒绝。"""
        request = SimpleNamespace(auth=SimpleNamespace(id=1, is_authenticated=True), user=None)
        data = SimpleNamespace(client_id=1, pdf_path="client_docs/9/other_id_card.pdf", doc_type="id_card")
        view = getattr(api.bind_merged_doc, "__wrapped__", api.bind_merged_doc)
        with pytest.raises(ValidationException) as exc_info:
            view(request=request, data=data)
        assert exc_info.value.code == "INVALID_FILE_PATH"

    @pytest.mark.django_db
    def test_bind_merged_safe_rejects_path_owned_by_other_client(self) -> None:
        """同一合并 PDF 已被另一客户登记时，bind_merged_doc_safe 拒绝（防止媒体归属歧义）。"""
        firm = LawFirm.objects.create(name=f"Sec2-律所-{uuid4().hex[:6]}")
        user = _user(firm, change_client=True)
        other = _client(user)
        mine = _client(user)
        rel = f"client_id_cards/merged_{uuid4().hex[:12]}.pdf"
        ClientIdentityDoc.objects.create(client=other, doc_type=ClientIdentityDoc.ID_CARD, file_path=rel)

        result = ClientIdentityDocService().bind_merged_doc_safe(
            client_id=mine.pk, doc_type="id_card", file_path=rel, user=user
        )
        assert result["success"] is False
        assert ClientIdentityDoc.objects.filter(client=mine, file_path=rel).count() == 0


@pytest.mark.django_db
class TestMediaAclAmbiguousOwners:
    def test_two_client_owners_denied(self) -> None:
        """同一路径在 DB 挂到两个客户 → 媒体 ACL fail-closed 拒绝。"""
        from apiSystem.media_acl import authorize_media_access

        firm = LawFirm.objects.create(name=f"Sec2-Media-{uuid4().hex[:6]}")
        user = _user(firm)
        c1 = _client(user)
        c2 = _client(user)
        rel = f"client_id_cards/merged_{uuid4().hex[:12]}.pdf"
        ClientIdentityDoc.objects.create(client=c1, doc_type=ClientIdentityDoc.ID_CARD, file_path=rel)
        ClientIdentityDoc.objects.create(client=c2, doc_type=ClientIdentityDoc.ID_CARD, file_path=rel)

        request = RequestFactory().get(f"/media/{rel}")
        request.user = user
        decision = authorize_media_access(request=request, user=user, rel_path=rel, abs_path=Path("/tmp") / rel)
        assert decision.allowed is False
        assert decision.reason == "client_media_ambiguous"


# ── 059-be-client-4：识别入口权限 + 本地平台闸门 ────────────────────────────


_STUB_RESULT: dict[str, Any] = {
    "success": False,
    "doc_type": "auto",
    "extracted_data": {},
    "confidence": 0.0,
    "raw_text": "",
    "error": None,
}


def _upload(name: str = "id_card.jpg", size: int = 2048) -> SimpleNamespace:
    return SimpleNamespace(name=name, content_type="image/jpeg", size=size, read=MagicMock(return_value=b"img"))


def _run_recognize(monkeypatch: pytest.MonkeyPatch, request: Any, model: str | None = None) -> None:
    stub = SimpleNamespace(safe_extract=lambda *a, **kw: _STUB_RESULT)
    monkeypatch.setattr(api, "_get_identity_extraction_service", lambda: stub)
    view = getattr(api.recognize_identity_doc, "__wrapped__", api.recognize_identity_doc)
    uploaded = _upload()
    asyncio.run(view(request=request, file=uploaded, doc_type="auto", model=model))


@pytest.mark.django_db
class TestRecognizePermissionAndModelGate:
    def test_without_view_client_perm_denied_before_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """无 client.view_client 的已认证用户：入口 ForbiddenError，且不读文件、不调 OCR。"""
        from apps.core.exceptions import ForbiddenError

        firm = LawFirm.objects.create(name=f"Sec2-Rec-{uuid4().hex[:6]}")
        user = _user(firm, view_client=False)
        extracted: list[Any] = []
        stub = SimpleNamespace(safe_extract=lambda *a, **kw: extracted.append(1) or _STUB_RESULT)
        monkeypatch.setattr(api, "_get_identity_extraction_service", lambda: stub)
        uploaded = _upload()
        request = SimpleNamespace(auth=user, user=user)
        view = getattr(api.recognize_identity_doc, "__wrapped__", api.recognize_identity_doc)

        with pytest.raises(ForbiddenError):
            asyncio.run(view(request=request, file=uploaded, doc_type="auto", model=None))
        assert uploaded.read.called is False
        assert extracted == []

    def test_anonymous_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(Exception):
            _run_recognize(monkeypatch, SimpleNamespace(auth=None, user=None))

    def test_external_model_is_cleared(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """客户端指定公网平台模型时，服务端清空 model（退化为纯 OCR+规则，不外发）。"""
        seen: dict[str, Any] = {}

        def _extract(*args: Any, **kwargs: Any) -> dict[str, Any]:
            seen["model"] = kwargs.get("model")
            return _STUB_RESULT

        stub = SimpleNamespace(safe_extract=_extract)
        monkeypatch.setattr(api, "_get_identity_extraction_service", lambda: stub)
        user = SimpleNamespace(
            id=1, is_authenticated=True, is_admin=False, is_superuser=False, has_perm=lambda _p: True
        )
        request = SimpleNamespace(auth=user, user=user)
        view = getattr(api.recognize_identity_doc, "__wrapped__", api.recognize_identity_doc)

        with patch.object(api, "is_local_provider_for_model", return_value=False):
            asyncio.run(view(request=request, file=_upload(), doc_type="auto", model="external-model"))
        assert seen["model"] is None

    def test_local_model_is_kept(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: dict[str, Any] = {}

        def _extract(*args: Any, **kwargs: Any) -> dict[str, Any]:
            seen["model"] = kwargs.get("model")
            return _STUB_RESULT

        stub = SimpleNamespace(safe_extract=_extract)
        monkeypatch.setattr(api, "_get_identity_extraction_service", lambda: stub)
        user = SimpleNamespace(
            id=1, is_authenticated=True, is_admin=False, is_superuser=False, has_perm=lambda _p: True
        )
        request = SimpleNamespace(auth=user, user=user)
        view = getattr(api.recognize_identity_doc, "__wrapped__", api.recognize_identity_doc)

        with patch.object(api, "is_local_provider_for_model", return_value=True):
            asyncio.run(view(request=request, file=_upload(), doc_type="auto", model="local-model"))
        assert seen["model"] == "local-model"


# ── 061-be-client-2：co-parties 合同级 ACL ─────────────────────────────────


@pytest.mark.django_db
class TestCoPartyContractAcl:
    def test_adapter_filters_contracts_by_access_policy(self) -> None:
        """用户无权访问的合同不得出现在 co-party 行里（委托经 ContractAccessPolicy 过滤）。"""
        from apps.contracts.models import Contract, ContractParty, PartyRole
        from apps.testing.factories import ContractFactory

        firm = LawFirm.objects.create(name=f"Sec2-CoP-{uuid4().hex[:6]}")
        user = _user(firm)
        our = _client(user, "占位我方")
        opponent_visible = _client(user, "占位对方可见")
        opponent_hidden = _client(user, "占位对方隐藏")

        visible_contract = ContractFactory(name="占位合同-可见")
        hidden_contract = ContractFactory(name="占位合同-隐藏")
        for contract, opponent in ((visible_contract, opponent_visible), (hidden_contract, opponent_hidden)):
            ContractParty.objects.create(contract=contract, client=our, role=PartyRole.PRINCIPAL)
            ContractParty.objects.create(contract=contract, client=opponent, role=PartyRole.OPPOSING)

        # 只允许 visible_contract
        with patch(
            "apps.contracts.services.contract.domain.access_policy.ContractAccessPolicy.filter_queryset",
            return_value=Contract.objects.filter(pk=visible_contract.pk),
        ):
            rows = CoPartyAdapter().list_co_party_rows(client_id=our.pk, user=user)

        names = {row["name"] for row in rows}
        assert "占位对方可见" in names
        assert "占位对方隐藏" not in names

    def test_service_passes_user_to_port(self) -> None:
        from apps.client.services.client_co_party_service import ClientCoPartyService

        port = MagicMock()
        port.list_co_party_rows.return_value = []
        user = SimpleNamespace(id=5)
        ClientCoPartyService(co_party_port=port).build(client_id=1, user=user)
        port.list_co_party_rows.assert_called_once_with(client_id=1, user=user)
