"""TeamService.create_team 跨律所创建的越权防护（审计 b-0248-f2）。"""

from __future__ import annotations

import json

import pytest
from django.core.cache import cache
from django.test import Client

from apps.organization.models import LawFirm, Lawyer, Team


@pytest.fixture(autouse=True)
def _clear_cache():
    """Clear cache before each test to avoid rate limiting."""
    cache.clear()
    yield


def _post_team_as(username: str, firm: LawFirm, target: LawFirm, *, is_superuser: bool):
    user = Lawyer.objects.create_user(
        username=username, password="testpass123", is_admin=True, is_superuser=is_superuser, law_firm=firm
    )
    client = Client()
    client.force_login(user)
    return client.post(
        "/api/v1/organization/teams",
        data=json.dumps({"name": "跨所团队", "team_type": "lawyer", "law_firm_id": target.id}),
        content_type="application/json",
    )


@pytest.mark.django_db
def test_admin_cannot_create_team_in_other_law_firm():
    firm_a = LawFirm.objects.create(name="合成律所A")
    firm_b = LawFirm.objects.create(name="合成律所B")
    resp = _post_team_as("firm_a_admin", firm_a, firm_b, is_superuser=False)
    assert resp.status_code == 403
    assert resp.json()["code"] == "CROSS_FIRM_FORBIDDEN"
    assert not Team.objects.filter(law_firm=firm_b).exists()


@pytest.mark.django_db
def test_superuser_can_create_team_in_other_law_firm():
    firm_a = LawFirm.objects.create(name="合成律所C")
    firm_b = LawFirm.objects.create(name="合成律所D")
    resp = _post_team_as("platform_admin", firm_a, firm_b, is_superuser=True)
    assert resp.status_code == 200
    assert Team.objects.filter(law_firm=firm_b).exists()
