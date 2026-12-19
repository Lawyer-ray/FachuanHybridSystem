"""续封申请书 API：五个端点与留痕三态（draft / success / failed）+ 属主可见性。

不依赖 `apiSystem` 的全局装配（路由由主会话挂在 `/documents` 下），这里用一个独立的
`NinjaAPI` 挂同一个 router，并接上仓库**真实**异常处理器——状态码映射
（ValidationException→400、NotFoundError→404、未预期异常→500）走的是生产同一套
handler，而不是测试里另写一套。

W2/W3 的实现（extractor / facts / render）在本分支上可能尚未落地，所以统一用
`monkeypatch.setattr` 打在 API 模块的模块级接缝上——那三个工厂函数存在的目的就是它
（见 `apps/documents/api/preservation_renewal_api.py` 的模块注释）。

走 `TestAsyncClient` + `async_to_sync`：端点全是 async，真正的 ORM 写在
`sync_to_async(thread_sensitive=False)` 的线程里，所以全文件用
`django_db(transaction=True)`——否则测试事务里的数据在别的连接/线程上根本看不见。
"""

from __future__ import annotations

import gc
import io
import json
import urllib.parse
import zipfile
from datetime import date, timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from django.utils.datastructures import MultiValueDict
from ninja import NinjaAPI
from ninja.testing import TestAsyncClient

from apps.cases.models import CaseAssignment
from apps.contacts.models import CaseContact
from apps.core.exceptions import register_exception_handlers
from apps.core.models.enums import ContactRole
from apps.documents.api import preservation_renewal_api as renewal_api
from apps.documents.models import PreservationRenewalRecord
from apps.documents.services.generation.preservation_renewal.schema import Measure, Person, RenewalDraft
from apps.documents.services.preservation_renewal_record_service import create_extract_record, create_failure_record
from apps.testing.factories import CaseFactory, LawyerFactory

pytestmark = pytest.mark.django_db(transaction=True)

PREFIX = "/documents/preservation-renewal"

#: 全部为示例数据（真实卷宗里的姓名 / 案号 / 账号一律不进测试）
APPLICANT_NAME = "示例申请人科技有限公司"
RESPONDENT_NAMES = ("示例被执行人甲", "示例被执行人乙公司")


# ──────────────────────────────────────────────
# 夹具
# ──────────────────────────────────────────────


@pytest.fixture(scope="module")
def client() -> TestAsyncClient:
    api = NinjaAPI(urls_namespace="preservation_renewal_api_test")
    register_exception_handlers(api)
    api.add_router(PREFIX, renewal_api.router)
    return TestAsyncClient(api)


@pytest.fixture(autouse=True)
def _release_async_executor_connections() -> Any:
    """回收 async_to_sync 每次新建事件循环留下的工作线程。

    端点的 ORM 跑在 ``sync_to_async(thread_sensitive=False)`` 的执行器线程里，
    asgiref 关事件循环时不会 join 那些线程；不主动回收，测试库 teardown 会报
    「database ... is being accessed by other users」。GC 掉执行器 → 线程退出 →
    线程上的 psycopg 连接随之关闭。
    """
    yield
    gc.collect()


@pytest.fixture
def media_root(tmp_path: Any) -> Any:
    """隔离 MEDIA_ROOT：产物 docx 落 tmp，不污染仓库 media/。"""
    media = tmp_path / "media"
    with override_settings(MEDIA_ROOT=str(media)):
        yield media


# ──────────────────────────────────────────────
# 辅助
# ──────────────────────────────────────────────


def _draft() -> RenewalDraft:
    return RenewalDraft(
        court_name="示例人民法院",
        execution_number="（20XX）示例执恢1号",
        ruling_number="（20XX）示例执恢1号之三",
        ruling_date=date(2024, 5, 8),
        applicant=Person(name=APPLICANT_NAME, client_type="legal", address="示例省示例市示例路1号"),
        respondents=[
            Person(name=RESPONDENT_NAMES[0], client_type="natural"),
            Person(name=RESPONDENT_NAMES[1], client_type="legal"),
        ],
        measures=[
            Measure(
                debtor=RESPONDENT_NAMES[0],
                asset_type="online_funds",
                institution="示例支付",
                account_tail="0001",
                freeze_start=date(2024, 1, 16),
                term_months=12,
                freeze_end=date(2025, 1, 15),
                derivation="text",
            )
        ],
        facts_paragraph="",
        degraded=True,
    )


def _pdf(name: str = "示例裁定书.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"%PDF-1.4 example", content_type="application/pdf")


def _post_files(
    client: TestAsyncClient, files: list[SimpleUploadedFile], *, user: Any, case_id: int | None = None
) -> Any:
    data = {"case_id": str(case_id)} if case_id is not None else None
    return async_to_sync(client.post)(f"{PREFIX}/extract", data=data, user=user, FILES=MultiValueDict({"files": files}))


def _post_json(client: TestAsyncClient, path: str, payload: Any, *, user: Any) -> Any:
    return async_to_sync(client.post)(path, json=payload, user=user)


def _get(client: TestAsyncClient, path: str, *, user: Any) -> Any:
    return async_to_sync(client.get)(path, user=user)


def _delete(client: TestAsyncClient, path: str, *, user: Any) -> Any:
    return async_to_sync(client.delete)(path, user=user)


def _facts_returning(paragraph: str = "示例事实与理由正文。") -> Any:
    def _fake(_draft: RenewalDraft) -> tuple[str, list[str], bool]:
        return paragraph, ["已按规则兜底"], False

    return _fake


def _respondent_suffix() -> str:
    return "、".join(RESPONDENT_NAMES)


def _expected_file_name() -> str:
    return f"续封申请书（{APPLICANT_NAME}与{_respondent_suffix()}）V1_{timezone.localdate():%Y%m%d}.docx"


def _attachment_name(response: Any) -> str:
    disposition = response["Content-Disposition"]
    assert disposition.startswith("attachment; filename*=UTF-8''")
    return urllib.parse.unquote(disposition.split("filename*=UTF-8''", 1)[1])


# ──────────────────────────────────────────────
# /extract
# ──────────────────────────────────────────────


def test_extract_records_draft_and_fills_facts_paragraph(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """识别成功落 draft：facts 段由组合根补齐，warnings / degraded 合回 draft。"""
    monkeypatch.setattr(renewal_api, "_extract_draft", lambda files: _draft())
    monkeypatch.setattr(renewal_api, "_build_facts_paragraph", _facts_returning())

    response = _post_files(client, [_pdf()], user=lawyer)

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["facts_paragraph"] == "示例事实与理由正文。"
    assert body["warnings"] == ["已按规则兜底"]
    assert body["degraded"] is True, "抽取层标了 degraded，组合根不能把它改回 False"
    assert body["execution_number"] == "（20XX）示例执恢1号"

    record = PreservationRenewalRecord.objects.get()
    assert record.status == PreservationRenewalRecord.Status.DRAFT
    assert record.original_names == ["示例裁定书.pdf"]
    assert record.source_files[0]["name"] == "示例裁定书.pdf"
    assert record.source_files[0]["size"] > 0
    assert record.source_files[0]["mime"] == "application/pdf"
    assert record.draft_json["facts_paragraph"] == "示例事实与理由正文。"
    assert record.draft_json["measures"][0]["freeze_end"] == "2025-01-15"
    assert record.created_by == lawyer
    assert not record.output_file, "draft 阶段不该有产物"


def test_extract_keeps_facts_paragraph_from_extractor(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """抽取层已经写好的正文不再被覆盖（facts 段只在空的时候补）。"""
    draft = _draft().model_copy(update={"facts_paragraph": "抽取层已给正文"})
    monkeypatch.setattr(renewal_api, "_extract_draft", lambda files: draft)

    def _must_not_run(_draft: RenewalDraft) -> tuple[str, list[str], bool]:
        raise AssertionError("facts 段不该被调用")

    monkeypatch.setattr(renewal_api, "_build_facts_paragraph", _must_not_run)

    response = _post_files(client, [_pdf()], user=lawyer)

    assert response.status_code == 200, response.content
    assert response.json()["facts_paragraph"] == "抽取层已给正文"


def test_extract_rejects_unsupported_file_type(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    """扩展名不在白名单：400 + 业务错误码，并落一条 failed 留痕。"""
    response = _post_files(client, [SimpleUploadedFile("说明.txt", b"text", content_type="text/plain")], user=lawyer)

    assert response.status_code == 400
    assert response.json()["code"] == "PRESERVATION_RENEWAL_UNSUPPORTED_TYPE"

    record = PreservationRenewalRecord.objects.get()
    assert record.status == PreservationRenewalRecord.Status.FAILED
    assert record.original_names == ["说明.txt"]
    assert "不支持的文书格式" in record.error_message


def test_extract_rejects_too_many_files(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    """超过 10 份：400 + 业务错误码（契约 §1 的上传上限）。"""
    files = [_pdf(f"示例裁定书{i}.pdf") for i in range(renewal_api.MAX_FILE_COUNT + 1)]

    response = _post_files(client, files, user=lawyer)

    assert response.status_code == 400
    assert response.json()["code"] == "PRESERVATION_RENEWAL_TOO_MANY_FILES"
    assert PreservationRenewalRecord.objects.get().status == PreservationRenewalRecord.Status.FAILED


def test_extract_pipeline_failure_records_failed(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """抽取层炸了也要留痕：先落 failed，再按原异常类型出 500。"""

    def _boom(_files: list[tuple[str, bytes]]) -> RenewalDraft:
        raise RuntimeError("抽取层炸了")

    monkeypatch.setattr(renewal_api, "_extract_draft", _boom)

    response = _post_files(client, [_pdf()], user=lawyer)

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"

    record = PreservationRenewalRecord.objects.get()
    assert record.status == PreservationRenewalRecord.Status.FAILED
    assert "抽取层炸了" in record.error_message


# ──────────────────────────────────────────────
# /render + /records/{id}/download
# ──────────────────────────────────────────────


def test_render_records_success_and_download_returns_docx(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(renewal_api, "_render_draft", lambda draft: b"PK-fake-docx")

    response = _post_json(client, f"{PREFIX}/render", _draft().model_dump(mode="json"), user=lawyer)

    assert response.status_code == 200, response.content
    assert response.content == b"PK-fake-docx"
    assert response["Content-Type"] == renewal_api.DOCX_CONTENT_TYPE
    assert _attachment_name(response) == _expected_file_name()

    record = PreservationRenewalRecord.objects.get()
    assert record.status == PreservationRenewalRecord.Status.SUCCESS
    assert record.created_by == lawyer
    assert record.draft_json["execution_number"] == "（20XX）示例执恢1号"
    assert record.output_file
    assert (media_root / record.output_file.name).exists(), "产物必须真的落进 MEDIA_ROOT"

    download = _get(client, f"{PREFIX}/records/{record.id}/download", user=lawyer)
    assert download.status_code == 200
    assert download.content == b"PK-fake-docx"
    assert download["Content-Type"] == renewal_api.DOCX_CONTENT_TYPE
    assert _attachment_name(download) == _expected_file_name()

    listing = _get(client, f"{PREFIX}/records", user=lawyer)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == record.id
    assert body["items"][0]["status"] == PreservationRenewalRecord.Status.SUCCESS
    assert body["items"][0]["error_message"] == ""


def test_render_failure_records_failed(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(_draft: RenewalDraft) -> bytes:
        raise RuntimeError("模板缺失")

    monkeypatch.setattr(renewal_api, "_render_draft", _boom)

    response = _post_json(client, f"{PREFIX}/render", _draft().model_dump(mode="json"), user=lawyer)

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"

    record = PreservationRenewalRecord.objects.get()
    assert record.status == PreservationRenewalRecord.Status.FAILED
    assert "模板缺失" in record.error_message
    assert not record.output_file


def test_download_rejects_record_without_output(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    """只识别过（draft）的记录没有产物：404，而不是 500 或空文件。"""
    record = create_extract_record(
        draft=_draft(), original_names=["示例裁定书.pdf"], source_files=[], created_by=lawyer
    )

    response = _get(client, f"{PREFIX}/records/{record.id}/download", user=lawyer)

    assert response.status_code == 404
    assert response.json()["code"] == "PRESERVATION_RENEWAL_NO_OUTPUT"


# ──────────────────────────────────────────────
# /records 可见性 + 过滤
# ──────────────────────────────────────────────


def test_records_are_scoped_to_owner(
    client: TestAsyncClient, lawyer: Any, admin_lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """普通律师只看自己建的；管理员看全量；别人的记录下载/删除都是 404。"""
    monkeypatch.setattr(renewal_api, "_extract_draft", lambda files: _draft())
    monkeypatch.setattr(renewal_api, "_build_facts_paragraph", _facts_returning())
    other = LawyerFactory()

    assert _post_files(client, [_pdf("自己的.pdf")], user=lawyer).status_code == 200
    assert _post_files(client, [_pdf("别人的.pdf")], user=other).status_code == 200
    foreign = PreservationRenewalRecord.objects.get(created_by=other)

    mine = _get(client, f"{PREFIX}/records", user=lawyer).json()
    assert mine["total"] == 1
    assert mine["items"][0]["original_names"] == ["自己的.pdf"]

    everyone = _get(client, f"{PREFIX}/records", user=admin_lawyer).json()
    assert everyone["total"] == 2

    assert _get(client, f"{PREFIX}/records/{foreign.id}/download", user=lawyer).status_code == 404
    assert _delete(client, f"{PREFIX}/records/{foreign.id}", user=lawyer).status_code == 404
    assert PreservationRenewalRecord.objects.filter(pk=foreign.id).exists(), "越权删除不能真的删掉"


def test_records_status_filter_and_limit(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    """`status` 只筛状态、`limit` 生效；`total` 反映筛选后的总数。"""
    for index in range(3):
        create_failure_record(
            original_names=[f"示例{index}.pdf"], source_files=[], error_message="示例失败", created_by=lawyer
        )

    only_failed = _get(client, f"{PREFIX}/records?status=failed&limit=2", user=lawyer)
    assert only_failed.status_code == 200
    body = only_failed.json()
    assert body["total"] == 3, "total 是筛选后的总数，不受 limit 影响"
    assert len(body["items"]) == 2

    assert _get(client, f"{PREFIX}/records?status=success", user=lawyer).json()["total"] == 0


# ──────────────────────────────────────────────
# /records/{id} 删除
# ──────────────────────────────────────────────


def test_delete_record_removes_row_and_output_file(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(renewal_api, "_render_draft", lambda draft: b"PK-fake-docx")
    assert _post_json(client, f"{PREFIX}/render", _draft().model_dump(mode="json"), user=lawyer).status_code == 200
    record = PreservationRenewalRecord.objects.get()
    stored = media_root / record.output_file.name
    assert stored.exists()

    response = _delete(client, f"{PREFIX}/records/{record.id}", user=lawyer)

    assert response.status_code == 200
    assert response.json() == {"success": True}
    assert not PreservationRenewalRecord.objects.filter(pk=record.id).exists()
    assert not stored.exists(), "删记录不能把产物文件留在 media 里"


def test_draft_record_can_be_reopened_for_editing(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`status=draft` 的记录要能取回要素——否则律师识别完关掉弹窗就再也回不去了。

    （历史弹窗原来对这类记录只剩「删除」一个动作，就是因为没有取回的端点。）
    """
    monkeypatch.setattr(renewal_api, "_extract_draft", lambda files: _draft())
    monkeypatch.setattr(renewal_api, "_build_facts_paragraph", _facts_returning())

    assert _post_files(client, [_pdf("裁定书.pdf")], user=lawyer).status_code == 200
    record = PreservationRenewalRecord.objects.get()
    assert record.status == PreservationRenewalRecord.Status.DRAFT

    response = _get(client, f"{PREFIX}/records/{record.id}/draft", user=lawyer)

    assert response.status_code == 200
    payload = response.json()
    assert payload["execution_number"] == "（20XX）示例执恢1号"
    assert payload["measures"], "取回的要素里必须带上保全措施，否则重开也生成不了"


def test_draft_endpoint_is_owner_scoped(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    other = LawyerFactory()
    record = PreservationRenewalRecord.objects.create(
        original_names=["别人的.pdf"],
        source_files=[],
        draft_json=_draft().model_dump(mode="json"),
        status=PreservationRenewalRecord.Status.DRAFT,
        created_by=other,
    )

    response = _get(client, f"{PREFIX}/records/{record.id}/draft", user=lawyer)

    assert response.status_code == 404
    # 只断状态码等于什么都没验：还要确认「错误体里有 code」且「记录本身没被动过」
    assert response.json().get("code")
    record.refresh_from_db()
    assert record.draft_json, "越权读取不该动到别人的记录"


def test_render_attached_endpoint_appends_originals(lawyer: Any, media_root: Any) -> None:
    """带附录的渲染端点：multipart（draft JSON + 原件），产物里必须有贴进去的图片。

    这条**走真实 Django 客户端**而不是 ninja 的 TestAsyncClient：后者不会把 ``files=``
    转成 multipart，测出来永远是「附件 0 份」——那是测试假阴性，不是端点坏。
    """
    import fitz
    from django.test import Client

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 100), "attachment")
    pdf = document.tobytes()
    document.close()

    draft = _draft().model_dump(mode="json")
    draft["facts_paragraph"] = "示例正文。"
    # 正文只写窗口内的措施，所以到期日要落在未来 45 天内
    draft["measures"][0]["freeze_end"] = (date.today() + timedelta(days=20)).isoformat()

    client = Client()
    client.force_login(lawyer)
    response = client.post(
        f"/api/v1{PREFIX}/render/attached",
        data={
            "draft": json.dumps(draft, ensure_ascii=False),
            "files": SimpleUploadedFile("示例裁定书.pdf", pdf, content_type="application/pdf"),
        },
    )

    assert response.status_code == 200, response.content[:400]
    package = zipfile.ZipFile(io.BytesIO(response.content))
    assert any("word/media/" in name for name in package.namelist()), "原件没有被贴进 docx"


def test_render_without_files_uses_stored_originals(
    lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """从历史记录重新生成时前端没有 File 对象——原件必须从留痕里取回，否则附录静默丢失。"""
    import fitz
    from django.test import Client

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 100), "attachment")
    pdf = document.tobytes()
    document.close()

    client = Client()
    client.force_login(lawyer)

    # 1) 识别时把原件存进留痕
    monkeypatch.setattr(renewal_api, "_extract_draft", lambda files: _draft())
    monkeypatch.setattr(renewal_api, "_build_facts_paragraph", _facts_returning())
    extract = client.post(
        f"/api/v1{PREFIX}/extract",
        data={"files": SimpleUploadedFile("示例裁定书.pdf", pdf, content_type="application/pdf")},
    )
    assert extract.status_code == 200, extract.content[:300]

    record = PreservationRenewalRecord.objects.first()
    assert record is not None
    assert any(item.get("path") for item in record.source_files), "原件没有落盘"

    # 2) 再生成一次，**不带任何文件**，附录仍要在
    draft = _draft().model_dump(mode="json")
    draft["facts_paragraph"] = "示例正文。"
    draft["measures"][0]["freeze_end"] = (date.today() + timedelta(days=20)).isoformat()
    again = client.post(
        f"/api/v1{PREFIX}/render/attached",
        data={"draft": json.dumps(draft, ensure_ascii=False), "record_id": record.id},
    )

    assert again.status_code == 200, again.content[:400]
    package = zipfile.ZipFile(io.BytesIO(again.content))
    assert any("word/media/" in name for name in package.namelist()), "没带原件时附录丢了"


# ──────────────────────────────────────────────
# 案件访问权 + 「正文不写收件人」
# ──────────────────────────────────────────────


def _assigned_case(lawyer: Any) -> Any:
    """一个指派给 ``lawyer`` 的案件（续封留痕挂案件用，正文不取任何联系人）。"""
    case = CaseFactory()
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    return case


def test_extract_rejects_foreign_case_id(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    """IDOR：他人案件的 case_id 一律 403，也不落留痕。"""
    other = LawyerFactory()
    case = CaseFactory()
    CaseAssignment.objects.create(case=case, lawyer=other)

    response = _post_files(client, [_pdf()], user=lawyer, case_id=case.id)

    assert response.status_code == 403, response.content
    assert response.json().get("code")
    assert not PreservationRenewalRecord.objects.exists(), "无权限的请求连失败留痕都不该落"


def test_extract_stream_rejects_foreign_case_id(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    """流式端点同一口径：访问权在开流之前校验，无权直接 403 而不是流里回 error 行。"""
    other = LawyerFactory()
    case = CaseFactory()
    CaseAssignment.objects.create(case=case, lawyer=other)

    response = async_to_sync(client.post)(
        f"{PREFIX}/extract/stream",
        data={"case_id": str(case.id)},
        user=lawyer,
        FILES=MultiValueDict({"files": [_pdf()]}),
    )

    assert response.status_code == 403, response.content
    assert response.json().get("code")


def test_extract_stream_disables_proxy_buffering(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NDJSON 流必须禁 nginx 缓冲（X-Accel-Buffering: no），否则进度行会憋在代理缓冲区里。"""
    draft = _draft().model_copy(update={"facts_paragraph": "抽取层已给正文"})
    monkeypatch.setattr(renewal_api, "_extract_draft_stream", lambda payload, on_stage: draft)

    response = async_to_sync(client.post)(
        f"{PREFIX}/extract/stream",
        data={},
        user=lawyer,
        FILES=MultiValueDict({"files": [_pdf()]}),
    )

    assert response.status_code == 200, response.content
    assert response["Content-Type"].startswith("application/x-ndjson")
    assert response["Cache-Control"] == "no-store"
    assert response["X-Accel-Buffering"] == "no"

    # 只锁响应头：_lines() 是异步生成器，同步上下文里迭代它不产出数据（真实消费走 ASGI）


def test_extract_writes_no_court_contacts(
    client: TestAsyncClient, lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """草稿里不存在法院联系人——正文不写收件人，这个字段就不该出现在契约里。

    ``case_id`` 仍然只负责「留痕挂哪个案件」，不负责往下发档案里的人。
    """
    case = _assigned_case(lawyer)
    CaseContact.objects.create(case=case, name="示例书记员", role=ContactRole.CLERK)
    CaseContact.objects.create(case=case, name="示例法官", role=ContactRole.JUDGE)
    monkeypatch.setattr(renewal_api, "_extract_draft", lambda files: _draft())
    monkeypatch.setattr(renewal_api, "_build_facts_paragraph", _facts_returning())

    response = _post_files(client, [_pdf()], user=lawyer, case_id=case.id)

    assert response.status_code == 200, response.content
    body = response.json()
    assert "court_contacts" not in body, "续封草稿不该再带法院联系人"
    assert "示例书记员" not in response.text and "示例法官" not in response.text
    assert PreservationRenewalRecord.objects.get().case_id == case.id, "case_id 仍要落到留痕上"


def _docx_paragraphs(content: bytes) -> list[str]:
    """docx 正文段落文本（只取 ``word/document.xml`` 的段落，不含附录图片）。"""
    from docx import Document

    return [paragraph.text for paragraph in Document(io.BytesIO(content)).paragraphs]


def test_render_attached_never_prints_court_contacts(lawyer: Any, media_root: Any) -> None:
    """正文到法院名称就结束：**不写收件人 / 电话 / 收件地址**（2026-12-03 用户定）。

    锁的是**文本级**断言：以前只有「contacts 必须被补齐」的字段级断言，把这行印进
    寄回法院的纸质文书这件事，一直没有一条会红的回归。
    """
    from django.test import Client

    draft = _draft().model_dump(mode="json")
    draft["facts_paragraph"] = "示例正文。"
    draft["measures"][0]["freeze_end"] = (date.today() + timedelta(days=20)).isoformat()

    client = Client()
    client.force_login(lawyer)
    response = client.post(
        f"/api/v1{PREFIX}/render/attached",
        data={"draft": json.dumps(draft, ensure_ascii=False)},
    )

    assert response.status_code == 200, response.content[:400]
    paragraphs = _docx_paragraphs(response.content)
    body = "".join(paragraphs)
    assert "示例人民法院" in body, "法院名称本身要写"
    for banned in ("联系人", "收件地址", "电话："):
        assert banned not in body, f"续封申请书正文不该出现「{banned}」"


def test_render_attached_ignores_legacy_court_contacts_in_draft(lawyer: Any, media_root: Any) -> None:
    """老草稿里残留的 ``court_contacts`` 一律不渲染：字段已从契约删除，历史数据不能漏进正文。"""
    from django.test import Client

    draft = _draft().model_dump(mode="json")
    draft["facts_paragraph"] = "示例正文。"
    draft["measures"][0]["freeze_end"] = (date.today() + timedelta(days=20)).isoformat()
    draft["court_contacts"] = [
        {"role": ContactRole.CLERK.value, "name": "示例书记员", "phone": "010-00000000", "address": "示例路1号"}
    ]

    client = Client()
    client.force_login(lawyer)
    response = client.post(
        f"/api/v1{PREFIX}/render/attached",
        data={"draft": json.dumps(draft, ensure_ascii=False)},
    )

    assert response.status_code == 200, response.content[:400]
    body = "".join(_docx_paragraphs(response.content))
    assert "示例书记员" not in body and "联系人" not in body


def test_record_list_has_no_court_contacts(client: TestAsyncClient, lawyer: Any, media_root: Any) -> None:
    """留痕列表不再下发 ``contacts``；老 ``draft_json`` 里存过也不发、不报错。"""
    draft = _draft().model_dump(mode="json")
    draft["court_contacts"] = [{"role": ContactRole.CLERK.value, "name": "示例书记员"}]
    record = PreservationRenewalRecord.objects.create(
        original_names=["示例裁定书.pdf"],
        source_files=[],
        draft_json=draft,
        status=PreservationRenewalRecord.Status.DRAFT,
        created_by=lawyer,
    )

    response = _get(client, f"{PREFIX}/records", user=lawyer)

    assert response.status_code == 200, response.content
    item = next(entry for entry in response.json()["items"] if entry["id"] == record.id)
    assert "contacts" not in item
    assert "示例书记员" not in response.text
