"""当事人比对/写回的单测。

这个模块是本次唯一会改**业务数据**（当事人档案）的地方，所以测的重点不是"能比对出来"，
而是"不会误伤"：空值不覆盖、相同值不产生 UPDATE、未授权字段被忽略。
"""

from __future__ import annotations

import pytest

from apps.client.models import Client
from apps.documents.services.generation.preservation_renewal.schema import Person, RenewalDraft
from apps.documents.services.preservation_renewal_party_service import apply_party_updates, diff_parties

pytestmark = pytest.mark.django_db


def _client(**kwargs: object) -> Client:
    defaults: dict[str, object] = {
        "name": "示例申请人有限公司",
        "client_type": "legal",
        "id_number": "91110000MA0000000X",
        "address": "示例省示例市示例区示例路4号",
        "phone": "000-0000",  # privacy-allow 虚构座机
        "legal_representative": "赵六",
    }
    defaults.update(kwargs)
    return Client.objects.create(**defaults)


def _draft(applicant: Person, respondents: list[Person] | None = None) -> RenewalDraft:
    return RenewalDraft(applicant=applicant, respondents=respondents or [])


def test_no_diff_when_values_match_after_normalization() -> None:
    _client()
    draft = _draft(
        Person(
            name="示例申请人有限公司",
            id_number="91110000MA0000000X",
            # 只差空格与全角括号，不该报成不一致
            address="示例省示例市示例区示例路4号　",
        )
    )
    assert diff_parties(draft) == []


def test_diff_lists_only_changed_fields() -> None:
    _client()
    draft = _draft(
        Person(
            name="示例申请人有限公司",
            id_number="91110000MA0000000X",
            address="佛山市南海区西樵镇大同龙高路15号",
        )
    )

    items = diff_parties(draft)

    assert len(items) == 1
    assert items[0]["role"] == "applicant"
    assert items[0]["index"] == -1
    assert items[0]["matched_by"] == "id_number"
    assert [field["field"] for field in items[0]["fields"]] == ["address"]


def test_missing_incoming_value_is_not_a_diff() -> None:
    """识别没抽到地址 ≠ 档案错了。缺项由 missing 提示，不该在这里再报一次。"""
    _client()
    draft = _draft(
        Person(name="示例申请人有限公司", id_number="91110000MA0000000X", address="")
    )
    assert diff_parties(draft) == []


def test_unmatched_party_is_skipped() -> None:
    draft = _draft(Person(name="从未出现过的公司", id_number="91300000000000000X", address="某地"))
    assert diff_parties(draft) == []


def test_write_back_updates_only_given_fields() -> None:
    client = _client()
    draft = _draft(
        Person(
            name="示例申请人有限公司",
            id_number="91110000MA0000000X",
            address="佛山市南海区西樵镇大同龙高路15号",
        )
    )
    diff = diff_parties(draft)[0]

    result = apply_party_updates(
        [{"client_id": diff["client_id"], "fields": {"address": diff["fields"][0]["incoming"]}}]
    )

    client.refresh_from_db()
    assert result["updated"] == 1
    assert client.address == "佛山市南海区西樵镇大同龙高路15号"
    # 没传的字段必须原样保留
    assert client.legal_representative == "赵六"
    assert client.phone == "000-0000"


def test_write_back_skips_empty_and_disallowed_values() -> None:
    client = _client()
    result = apply_party_updates(
        [
            {
                "client_id": client.id,
                "fields": {"address": "   ", "phone": "", "is_our_client": "true"},
            }
        ]
    )

    client.refresh_from_db()
    assert result["updated"] == 0
    assert client.address == "示例省示例市示例区示例路4号"


def test_write_back_is_noop_when_value_already_equal() -> None:
    client = _client()
    result = apply_party_updates([{"client_id": client.id, "fields": {"address": client.address}}])
    assert result["updated"] == 0
