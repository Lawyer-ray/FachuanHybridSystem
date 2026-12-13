"""apps/insight 双源采集、防自我观测死循环、白名单摘要与离线回放解析单测。"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model

from apps.insight.domain.replay import build_observer_prompt, parse_observer_decision
from apps.insight.domain.summarizers import (
    AGENT_ACTOR_HEADER,
    MCP_SESSION_HEADER,
    extract_route_context,
    is_agent_request,
    is_ignored_api_path,
    redact_pii_text,
    summarize_api_payload,
)
from apps.insight.models import ActivityEvent
from apps.insight.services import activity_service
from apps.insight.services.capture import capture_api_response


def _fake_jwt(payload: dict[str, object]) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode("ascii").rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii").rstrip("=")
    return f"{header}.{body}.sig"


def test_is_agent_request_triple_layer_guard() -> None:
    """三道硬过滤：X-Fachuan-Actor / X-Fachuan-Session / JWT actor=agent 全部拦下。"""
    assert is_agent_request({AGENT_ACTOR_HEADER: "agent"}) is True
    assert is_agent_request({MCP_SESSION_HEADER: "sess-123"}) is True
    assert is_agent_request({"HTTP_AUTHORIZATION": f"Bearer {_fake_jwt({'user_id': 1, 'actor': 'agent'})}"}) is True

    # 普通律师登录态放行
    assert is_agent_request({"HTTP_AUTHORIZATION": f"Bearer {_fake_jwt({'user_id': 1})}"}) is False
    assert is_agent_request({}) is False


def test_whitelist_summarizer_and_pii_redaction() -> None:
    """只提取白名单字段，列表只记数量，未登记域返回空，敏感号码全部脱敏。"""
    fake_mobile = "138" + "1234" + "5678"
    fake_id = "110101" + "19900101" + "1234"
    fake_card = "622202" + "1234567890123"
    detail = {
        "id": 42,
        "name": f"某建设工程纠纷 联系{fake_mobile} 身份证{fake_id}",
        "current_stage": "first_instance",
        "internal_extra_note": "绝不能泄露的非白名单字段",
        "raw_text": "超大正文",
    }
    summary = summarize_api_payload("/api/v1/cases/42", detail, status_code=200)
    assert summary["domain"] == "case"
    assert summary["current_stage"] == "first_instance"
    assert "internal_extra_note" not in summary
    assert "raw_text" not in summary
    assert "138****5678" in summary["name"]
    assert "[ID_REDACTED]" in summary["name"]
    assert fake_mobile not in summary["name"]

    # 列表信封只记条数，不展开明细
    list_resp = {"items": [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}], "total": 58}
    list_summary = summarize_api_payload("/api/v1/cases/", list_resp, status_code=200)
    assert list_summary == {"domain": "case", "item_count": 2, "total": 58}

    # 未登记路径严禁提取任何字段
    assert summarize_api_payload("/api/v1/unknown-module/1", {"id": 1, "extra_field": "x"}, status_code=200) == {}
    assert is_ignored_api_path("/api/v1/insight/events", "POST") is True
    assert redact_pii_text(f"卡号 {fake_card}") == "卡号 [CARD_REDACTED]"


def test_extract_route_context_and_replay_parser() -> None:
    """路径坐标解析与顾问结构化输出的宽容解析/无依据降级。"""
    ctx = extract_route_context("/api/v1/cases/88/materials/", "POST", {"domain": "case"})
    assert ctx.case_id == 88
    assert ctx.target_id == 88
    assert ctx.action == "POST /api/v1/cases/:id/materials"

    # 1) Markdown 代码块 JSON 正常解析
    fenced = """```json
    {
      "decision": "nudge",
      "category": "missing_material",
      "situation": "正在整理一审材料",
      "predicted_next": "建立证据目录",
      "fact_ref": "seq#12 current_stage=first_instance",
      "reasoning": "已上传材料但尚无证据目录",
      "suggestion": "要不要直接打开证据目录补全清单？"
    }
    ```"""
    parsed = parse_observer_decision(fenced)
    assert parsed.parse_ok is True
    assert parsed.decision == "nudge"
    assert parsed.category == "missing_material"
    assert parsed.predicted_next == "建立证据目录"

    # 2) 无 fact_ref 的建议强制降级为沉默
    no_ref = json.dumps(
        {
            "decision": "nudge",
            "category": "next_step",
            "predicted_next": "导出文书",
            "fact_ref": "",
            "suggestion": "建议导出",
        },
        ensure_ascii=False,
    )
    downgraded = parse_observer_decision(no_ref)
    assert downgraded.parse_ok is True
    assert downgraded.decision == "silent"
    assert downgraded.downgraded_reason == "missing_fact_ref"

    # 3) 乱码输出安全降级为沉默且标记 parse_ok=False
    broken = parse_observer_decision("这不是 JSON 文本")
    assert broken.parse_ok is False
    assert broken.decision == "silent"
    assert broken.downgraded_reason == "parse_failed"

    prompt = build_observer_prompt(
        [{"seq": 1, "source": "server_api", "kind": "api_read", "action": "GET /api/v1/cases/:id", "case_id": 88}],
        dossier_text="一审阶段",
        memory_text="先看风险再看全文",
    )
    assert prompt.index("律师习惯与历史纠正") < prompt.index("当前案件卷宗") < prompt.index("近期办案轨迹")


@pytest.mark.django_db
def test_capture_and_lawyer_isolation() -> None:
    """服务端捕获防自激、客户端入库以及严格按律师隔离查询。"""
    user_model = get_user_model()
    lawyer_a = user_model.objects.create_user(username="insight_lawyer_a", password="x")
    lawyer_b = user_model.objects.create_user(username="insight_lawyer_b", password="x")

    # 1) 正常律师请求写入 1 条事件
    req_normal = SimpleNamespace(
        path="/api/v1/cases/77",
        method="GET",
        META={"HTTP_X_FACHUAN_TAB_ID": "tab-alpha"},
        GET={},
        auth=lawyer_a,
        user=lawyer_a,
    )
    ok = capture_api_response(
        req_normal,
        {"id": 77, "current_stage": "execution", "unlisted_field": "dropped"},
        200,
        sync=True,
    )
    assert ok is True

    # 2) Agent 自调请求被硬过滤（0 条写入）
    req_agent = SimpleNamespace(
        path="/api/v1/cases/77",
        method="GET",
        META={AGENT_ACTOR_HEADER: "agent"},
        GET={},
        auth=lawyer_a,
        user=lawyer_a,
    )
    assert capture_api_response(req_agent, {"id": 77}, 200, sync=True) is False

    # 3) 前端焦点批量入库 + 过滤非白名单 summary 键
    accepted = activity_service.record_client_events(
        lawyer_id=lawyer_a.pk,
        events=[
            {
                "kind": "dwell",
                "tab_id": "tab-alpha",
                "route": "/projects/99",
                "action": "ui:project_detail",
                "contract_id": 99,
                "dwell_ms": 4200,
                "summary": {"page_title": "项目页", "unlisted_input": "dropped"},
            }
        ],
    )
    assert accepted == 1

    events_a = activity_service.list_lawyer_events(lawyer_id=lawyer_a.pk, ascending=True)
    assert len(events_a) == 2
    assert events_a[0]["source"] == ActivityEvent.Source.SERVER_API
    assert events_a[0]["case_id"] == 77
    assert "unlisted_field" not in events_a[0]["summary"]
    assert events_a[1]["source"] == ActivityEvent.Source.FRONTEND
    assert "unlisted_input" not in events_a[1]["summary"]

    # 4) 律师 B 看不到律师 A 的任何事件
    assert activity_service.list_lawyer_events(lawyer_id=lawyer_b.pk) == []
    summary_a = activity_service.summarize_lawyer_activity(lawyer_id=lawyer_a.pk, hours=24)
    assert summary_a["total"] == 2
    assert 77 in summary_a["active_case_ids"]
