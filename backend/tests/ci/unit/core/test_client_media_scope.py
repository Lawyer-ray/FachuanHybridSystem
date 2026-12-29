"""受保护媒体的案件范围只能收紧现有决策。"""

from unittest.mock import Mock

import pytest
from django.test import override_settings

from apiSystem import media_acl as acl


@pytest.mark.parametrize("root", ["client_docs", "client_id_cards", "property_clue_attachments", "gsxt_reports"])
@pytest.mark.parametrize(
    "owners,visible,allowed",
    [(set(), True, False), ({None}, True, False), ({1, 2}, True, False), ({1}, False, False), ({1}, True, True)],
)
@override_settings(CLIENT_MEDIA_REQUIRE_CASE_ACCESS=True)
def test_client_scope(monkeypatch, root, owners, visible, allowed):
    ctx = Mock(parts=[root, "document.pdf"])
    cases = Mock(return_value=visible)
    monkeypatch.setattr(acl, "_client_media_owners", lambda _: set(owners))
    monkeypatch.setattr(acl, "_client_has_visible_case", cases)
    assert acl._apply_client_media_scope(ctx, acl._allow("view")).allowed is allowed
    if owners == {1}:
        cases.assert_called_once_with(ctx, 1)
    else:
        cases.assert_not_called()


@pytest.mark.parametrize(
    "enabled,root,allowed", [(False, "client_docs", True), (True, "client_docs", False), (True, "cases", True)]
)
def test_preserves_base_decision(monkeypatch, enabled, root, allowed):
    lookup = Mock()
    monkeypatch.setattr(acl, "_client_media_owners", lookup)
    decision = acl.MediaAccessDecision(allowed, "existing")
    with override_settings(CLIENT_MEDIA_REQUIRE_CASE_ACCESS=enabled):
        assert acl._apply_client_media_scope(Mock(parts=[root]), decision) is decision
    lookup.assert_not_called()
