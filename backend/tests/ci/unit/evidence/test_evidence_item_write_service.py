"""EvidenceItemWriteService 写服务 + reorder 页码重算回归测试。

覆盖四个写入口（新建取 Max+1、只改传入键、删除重编号、换文件）以及它们共同的
收尾动作——`recalculate_page_ranges_for_chain`。
"""

from __future__ import annotations

import hashlib

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.exceptions import ValidationException
from apps.evidence.models import EvidenceDirection, EvidenceItem, EvidenceList, ListType
from apps.evidence.services.core.page_range_calculator import EvidencePageRangeCalculator
from apps.evidence.services.mutation.evidence_item_write_service import EvidenceItemWriteService
from apps.evidence.services.mutation.evidence_mutation_service import EvidenceMutationService
from apps.testing.factories import CaseFactory


@pytest.fixture
def svc() -> EvidenceItemWriteService:
    return EvidenceItemWriteService()


@pytest.fixture
def case(db: None):
    return CaseFactory()


def _make_list(case, *, order: int = 1, list_type: str = ListType.LIST_1, previous_list=None) -> EvidenceList:
    return EvidenceList.objects.create(
        case=case,
        title=f"清单{order}",
        list_type=list_type,
        order=order,
        previous_list=previous_list,
    )


def _make_item(evidence_list: EvidenceList, *, order: int, page_count: int = 0, **kwargs) -> EvidenceItem:
    fields = {"name": f"证据{order}", "purpose": "证明目的"}
    fields.update(kwargs)
    return EvidenceItem.objects.create(
        evidence_list=evidence_list,
        order=order,
        page_count=page_count,
        **fields,
    )


@pytest.mark.django_db
class TestCreateItem:
    def test_order_is_max_plus_one(self, svc, case) -> None:
        evidence_list = _make_list(case=case)
        _make_item(evidence_list, order=3)
        _make_item(evidence_list, order=7)

        item = svc.create_item(evidence_list=evidence_list, payload={"name": " 新证据 ", "purpose": " 证明目的 "})

        assert item.order == 8
        assert (item.name, item.purpose) == ("新证据", "证明目的")
        assert EvidenceItem.objects.get(pk=item.pk).order == 8

    def test_optional_fields_and_blank_enum_are_accepted(self, svc, case) -> None:
        evidence_list = _make_list(case=case)

        item = svc.create_item(
            evidence_list=evidence_list,
            payload={
                "name": "合同",
                "purpose": "证明存在合同关系",
                "evidence_type": "",
                "direction": EvidenceDirection.OUR,
                "original_location": "档案室",
                "three_properties": {"authenticity": "原件"},
            },
        )

        assert item.evidence_type == ""
        assert item.direction == EvidenceDirection.OUR
        assert item.original_location == "档案室"
        assert item.three_properties == {"authenticity": "原件"}

    def test_blank_name_rejected(self, svc, case) -> None:
        evidence_list = _make_list(case=case)

        with pytest.raises(ValidationException) as exc_info:
            svc.create_item(evidence_list=evidence_list, payload={"name": "   ", "purpose": "证明目的"})

        assert exc_info.value.code == "EVIDENCE_ITEM_NAME_EMPTY"
        assert not EvidenceItem.objects.filter(evidence_list=evidence_list).exists()

    def test_missing_purpose_rejected(self, svc, case) -> None:
        evidence_list = _make_list(case=case)

        with pytest.raises(ValidationException) as exc_info:
            svc.create_item(evidence_list=evidence_list, payload={"name": "合同"})

        assert exc_info.value.code == "EVIDENCE_ITEM_PURPOSE_EMPTY"
        assert not EvidenceItem.objects.filter(evidence_list=evidence_list).exists()

    def test_unknown_enum_rejected(self, svc, case) -> None:
        evidence_list = _make_list(case=case)

        with pytest.raises(ValidationException) as exc_info:
            svc.create_item(
                evidence_list=evidence_list,
                payload={"name": "合同", "purpose": "证明目的", "evidence_type": "hearsay"},
            )

        assert exc_info.value.code == "EVIDENCE_ITEM_ENUM_INVALID"
        assert not EvidenceItem.objects.filter(evidence_list=evidence_list).exists()

    def test_creates_item_then_recalculates_page_ranges(self, svc, case) -> None:
        evidence_list = _make_list(case=case)
        first = _make_item(evidence_list, order=1, page_count=2, page_start=99, page_end=100)

        svc.create_item(evidence_list=evidence_list, payload={"name": "证据二", "purpose": "证明目的"})

        first.refresh_from_db()
        assert (first.page_start, first.page_end) == (1, 2)
        evidence_list.refresh_from_db()
        assert evidence_list.total_pages == 2


@pytest.mark.django_db
class TestUpdateItem:
    def test_only_provided_keys_are_written(self, svc, case) -> None:
        evidence_list = _make_list(case=case)
        item = _make_item(
            evidence_list,
            order=1,
            name="原名称",
            purpose="原证明目的",
            evidence_type="documentary",
            direction=EvidenceDirection.OUR,
            original_location="档案室",
            three_properties={"authenticity": "原件"},
        )

        updated = svc.update_item(item=item, payload={"purpose": " 新的证明目的 "})

        updated.refresh_from_db()
        assert updated.purpose == "新的证明目的"
        assert updated.name == "原名称"
        assert updated.evidence_type == "documentary"
        assert updated.direction == EvidenceDirection.OUR
        assert updated.original_location == "档案室"
        assert updated.three_properties == {"authenticity": "原件"}

    def test_blank_name_rejected(self, svc, case) -> None:
        evidence_list = _make_list(case=case)
        item = _make_item(evidence_list, order=1, name="原名称")

        with pytest.raises(ValidationException) as exc_info:
            svc.update_item(item=item, payload={"name": ""})

        assert exc_info.value.code == "EVIDENCE_ITEM_NAME_EMPTY"
        item.refresh_from_db()
        assert item.name == "原名称"

    def test_non_dict_json_field_rejected(self, svc, case) -> None:
        evidence_list = _make_list(case=case)
        item = _make_item(evidence_list, order=1)

        with pytest.raises(ValidationException) as exc_info:
            svc.update_item(item=item, payload={"cross_examination": "不是对象"})

        assert exc_info.value.code == "EVIDENCE_ITEM_JSON_FIELD_INVALID"
        item.refresh_from_db()
        assert item.cross_examination == {}


@pytest.mark.django_db
class TestDeleteItem:
    def test_renumbers_remaining_items_and_recalculates(self, svc, case) -> None:
        evidence_list = _make_list(case=case)
        first = _make_item(evidence_list, order=1, page_count=2)
        second = _make_item(evidence_list, order=2, page_count=3)
        third = _make_item(evidence_list, order=3, page_count=1)
        EvidencePageRangeCalculator().recalculate_page_ranges_for_chain(list_id=evidence_list.pk)
        second.refresh_from_db()
        assert (second.order, second.page_start, second.page_end) == (2, 3, 5)

        svc.delete_item(item=second)

        first.refresh_from_db()
        third.refresh_from_db()
        assert (first.order, third.order) == (1, 2)
        assert (third.page_start, third.page_end) == (3, 3), "删除后页码要跟着新顺序重算"
        evidence_list.refresh_from_db()
        assert evidence_list.total_pages == 3


@pytest.mark.django_db
class TestReplaceFile:
    def test_page_count_hash_and_page_ranges_updated(self, svc, case, settings, tmp_path) -> None:
        settings.MEDIA_ROOT = tmp_path
        evidence_list = _make_list(case=case)
        first = _make_item(evidence_list, order=1, page_count=3)
        second = _make_item(evidence_list, order=2, page_count=1, page_start=4, page_end=4)
        assert first.file_hash == ""

        payload = b"fake-jpeg-bytes-for-hash"
        updated = svc.replace_file(item=first, file=SimpleUploadedFile("证据一.jpg", payload))

        assert updated.page_count == 1
        assert updated.file_hash == hashlib.sha256(payload).hexdigest()
        assert updated.file_name == "证据一.jpg"
        assert (updated.page_start, updated.page_end) == (1, 1)
        second.refresh_from_db()
        assert (second.page_start, second.page_end) == (2, 2), "换文件改了页数，后续明细页码要重算"
        evidence_list.refresh_from_db()
        assert evidence_list.total_pages == 2


@pytest.mark.django_db
class TestReorderPageRangeRegression:
    def test_page_start_follows_new_order(self, case) -> None:
        """回归：体检 EVID_PAGE_RANGE_STALE —— reorder_items 只 bulk_update(order)，
        页码保持旧值，清单上的页码范围与装订顺序对不上。
        """
        evidence_list = _make_list(case=case)
        first = _make_item(evidence_list, order=1, page_count=3)
        second = _make_item(evidence_list, order=2, page_count=1)
        third = _make_item(evidence_list, order=3, page_count=2)
        EvidencePageRangeCalculator().recalculate_page_ranges_for_chain(list_id=evidence_list.pk)
        first.refresh_from_db()
        assert (first.page_start, first.page_end) == (1, 3)

        assert EvidenceMutationService().reorder_items(
            evidence_list=evidence_list, item_ids=[third.pk, first.pk, second.pk]
        )

        first.refresh_from_db()
        second.refresh_from_db()
        third.refresh_from_db()
        assert (third.order, third.page_start, third.page_end) == (1, 1, 2)
        assert (first.order, first.page_start, first.page_end) == (2, 3, 5)
        assert (second.order, second.page_start, second.page_end) == (3, 6, 6)


@pytest.mark.django_db
class TestChainRecalculation:
    def test_next_list_start_page_follows_previous_list(self, svc, case, settings, tmp_path) -> None:
        settings.MEDIA_ROOT = tmp_path
        list_1 = _make_list(case=case, order=1, list_type=ListType.LIST_1)
        list_2 = _make_list(case=case, order=2, list_type=ListType.LIST_2, previous_list=list_1)
        _make_item(list_1, order=1, page_count=2)
        tail = _make_item(list_2, order=1, page_count=1)
        EvidencePageRangeCalculator().recalculate_page_ranges_for_chain(list_id=list_1.pk)
        tail.refresh_from_db()
        assert (tail.page_start, tail.page_end) == (3, 3)

        # 第一个清单里追加一条带文件的证据（换文件触发整链重算）：清单页数 2 → 3，
        # 第二个清单的起始页必须跟着后移到 4（只算单张清单会仍停在 3）。
        added = svc.create_item(evidence_list=list_1, payload={"name": "证据二", "purpose": "证明目的"})
        svc.replace_file(item=added, file=SimpleUploadedFile("证据二.jpg", b"one-page"))

        tail.refresh_from_db()
        assert (tail.page_start, tail.page_end) == (4, 4), "第二个清单的起始页要跟着前置清单的实际页数走"
