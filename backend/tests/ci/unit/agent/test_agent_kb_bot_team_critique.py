"""知识库（私有文档库 + 外部数据库 MCP 源）、多 Bot 同窗编排、BotTeam 与受控交叉质证测试。"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from django.contrib.auth import get_user_model

from apps.agent.models import AgentBot, AgentKnowledgeBase, AgentMcpServer, AgentMessage, AgentSession
from apps.agent.services import bot_service, bot_team_service
from apps.agent.services import kb as kb_service
from apps.agent.services.chat.knowledge_scope import combine_tool_selection
from apps.agent.services.chat.multi import normalize_agents
from apps.agent.services.kb.chunker import chunk_text, score_chunk, tokenize
from apps.agent.services.review.critique import parse_critique_reply, run_cross_critique


def test_chunker_and_scoring_cjk_and_ascii():
    text = "第一条 建设工程施工合同无效，但建设工程经验收合格的，可以参照合同关于工程价款的约定折价补偿。\n\n" * 12
    chunks = chunk_text(text, chunk_size=220, overlap=40)
    assert len(chunks) >= 2
    q_tokens = tokenize("建设工程施工合同 验收合格 工程价款")
    hit = score_chunk(q_tokens, title="建工司法解释", content=chunks[0])
    miss = score_chunk(q_tokens, title="无关文档", content="今天天气晴朗适合郊游")
    assert hit > 0
    assert miss == 0.0


def test_combine_tool_selection_merges_scope_and_mcp_kb_patterns():
    base = "mcp__fachuan__*,tool_search"
    # 两者都空时原样返回
    assert combine_tool_selection(base, None, ()) == base
    # 仅外部 MCP（如北大法宝）
    pkulaw = combine_tool_selection(base, None, ("mcp__ext_pkulaw__*",))
    assert pkulaw == "mcp__ext_pkulaw__*,tool_search"
    # 知识域 + 内置威科工具合并去重
    merged = combine_tool_selection(base, "contracts", ("mcp__fachuan__*weike*", "mcp__fachuan__verify_citations"))
    assert merged is not None
    parts = merged.split(",")
    assert "mcp__fachuan__*contract*" in parts
    assert "mcp__fachuan__*weike*" in parts
    assert "tool_search" in parts


def test_normalize_agents_allows_same_backend_with_distinct_bot_ids():
    bot_a = str(uuid.uuid4())
    bot_b = str(uuid.uuid4())
    specs = normalize_agents(
        [
            {"kind": "pi", "bot_id": bot_a, "label": "威科合同官", "knowledge_base_ids": ["kb-1"]},
            {"kind": "pi", "bot_id": bot_b, "label": "法宝对抗官", "knowledge_base_ids": ["kb-2"]},
        ]
    )
    assert len(specs) == 2
    assert specs[0].effective_lane_id != specs[1].effective_lane_id
    assert specs[0].effective_lane_id.startswith("bot:")
    assert specs[0].knowledge_base_ids == ("kb-1",)
    assert specs[1].knowledge_base_ids == ("kb-2",)

    # 裸 kind 仍然保持按 kind 去重
    bare = normalize_agents(["pi", "pi", "dsh"])
    assert [s.effective_lane_id for s in bare] == ["pi", "dsh"]


def test_parse_critique_reply_json_and_fallback():
    c, o, r = parse_critique_reply(
        '```json\n{"consensus": "认可方案A的时效分析", "objections": "方案B漏看违约金上限", "revision": "维持原结论并补充利息起算日"}\n```'
    )
    assert "时效分析" in c
    assert "违约金上限" in o
    assert "补充利息起算日" in r

    c2, o2, r2 = parse_critique_reply("非结构化质证正文")
    assert c2 == ""
    assert o2 == "非结构化质证正文"
    assert r2 == ""


@pytest.mark.django_db(transaction=True)
def test_kb_documents_and_mcp_source_and_bot_team_end_to_end():
    User = get_user_model()
    user = User.objects.create_user(username=f"kb_u_{uuid.uuid4().hex[:6]}", password="x")

    async def _run():
        # 1. 内置法律/商业数据库自动就位（威科 / 聚法 / 企查查 / 天眼查）
        kbs = await kb_service.list_kbs(user=user)
        keys = {k.builtin_key for k in kbs if k.is_builtin}
        assert {"weike_legal", "jufa_cases", "qichacha_enterprise", "tianyancha_enterprise"} <= keys
        weike = next(k for k in kbs if k.builtin_key == "weike_legal")
        qcc = next(k for k in kbs if k.builtin_key == "qichacha_enterprise")
        tyc = next(k for k in kbs if k.builtin_key == "tianyancha_enterprise")

        # 2. 创建私有文档知识库 + 写入文档 + 检索召回
        doc_kb = await kb_service.create_kb(
            {"name": "客户合规内控库", "kb_type": "documents", "scope": "lawyer"},
            user=user,
        )
        doc = await kb_service.add_text_document(
            str(doc_kb.kb_id),
            title="违约金审批红线",
            content="本企业对外签署采购合同时，违约金上限不得超过合同总价的10%，且不得约定连带责任。",
            user=user,
        )
        assert doc.chunk_count >= 1
        hits = await kb_service.search_knowledge_bases(
            kb_ids=[str(doc_kb.kb_id)],
            query="违约金上限 连带责任",
            user=user,
        )
        assert len(hits) == 1
        assert "10%" in hits[0].content

        # 3. 绑定外部 MCP 服务（例如北大法宝 MCP）作为 MCP 源知识库
        from apps.organization.models import Lawyer

        lawyer = await Lawyer.objects.filter(pk=user.pk).afirst()
        ext_kb = None
        if lawyer is not None:
            mcp_srv = await AgentMcpServer.objects.acreate(
                scope=AgentMcpServer.Scope.LAWYER,
                lawyer=lawyer,
                name="pkulaw",
                title="北大法宝 MCP",
                url="https://example.invalid/mcp",
            )
            ext_kb = await kb_service.create_kb(
                {
                    "name": "北大法宝（外部 MCP）",
                    "kb_type": "mcp_source",
                    "mcp_server_id": str(mcp_srv.id),
                    "provider_hint": "pkulaw",
                    "source_instructions": "优先使用北大法宝检索案例。",
                },
                user=user,
            )

        # 4. 为两个不同 Agent 解析各自的知识库上下文（企查查+私有库 vs 天眼查+外部MCP）
        ctx_a = await kb_service.resolve_lane_kb_context(
            kb_ids=[str(qcc.kb_id), str(doc_kb.kb_id)],
            query="违约金上限",
            user_id=user.pk,
        )
        assert 'provider="qichacha"' in ctx_a.prompt_block
        assert "10%" in ctx_a.prompt_block
        assert any("search_companies" in p for p in ctx_a.tool_patterns)

        kb_ids_b = [str(tyc.kb_id)] + ([str(ext_kb.kb_id)] if ext_kb else [str(weike.kb_id)])
        ctx_b = await kb_service.resolve_lane_kb_context(
            kb_ids=kb_ids_b,
            query="违约金上限",
            user_id=user.pk,
        )
        assert 'provider="tianyancha"' in ctx_b.prompt_block
        if ext_kb:
            assert "mcp__ext_pkulaw__*" in ctx_b.tool_patterns

        # 5. 创建不同知识库/不同岗位的 Bot 并编组为前店后厂产线
        bot_a = await bot_service.create_bot(
            {
                "name": "企查查风控官",
                "stage_role": AgentBot.StageRole.PRODUCER,
                "agent_kind": "pi",
                "model": "claude-sonnet",
                "scope_origin": "global",
                "approval_tier": "ask_risky",
                "knowledge_base_ids": [str(qcc.kb_id), str(doc_kb.kb_id)],
                "instructions": "从企查查与企业内控角度审阅。",
            },
            user=user,
        )
        bot_b = await bot_service.create_bot(
            {
                "name": "天眼查对抗官",
                "stage_role": AgentBot.StageRole.PRODUCER,
                "agent_kind": "pi",
                "model": "deepseek-reasoner",
                "scope_origin": "global",
                "approval_tier": "ask_risky",
                "knowledge_base_ids": kb_ids_b,
                "instructions": "从天眼查与对抗视角挑刺。",
            },
            user=user,
        )
        bot_rev = await bot_service.create_bot(
            {
                "name": "合同质检评审官",
                "stage_role": AgentBot.StageRole.REVIEWER,
                "agent_kind": "pi",
                "scope_origin": "global",
                "default_rubric_id": "contract_answer_v1",
            },
            user=user,
        )
        assert bot_rev.approval_tier == AgentBot.ApprovalTier.OBSERVE_ONLY

        team = await bot_team_service.create_team(
            {
                "name": "前店后厂·双库合同审查组",
                "producer_bot_ids": [str(bot_a.bot_id), str(bot_b.bot_id)],
                "reviewer_bot_ids": [str(bot_rev.bot_id)],
                "enable_cross_critique": True,
                "rubric_id": "contract_answer_v1",
            },
            user=user,
        )
        assert len(team.producer_bot_ids) == 2
        assert team.reviewer_bot_ids == [str(bot_rev.bot_id)]

        # 6. 受控 1 轮交叉质证（匿名互评 + 落库）
        session = await AgentSession.objects.acreate(title="双库圆桌测试", user=user, agent_kind="pi")
        await AgentMessage.objects.acreate(session=session, role=AgentMessage.Role.USER, content="审阅违约金条款", turn_no=1)
        lane_a = f"bot:{bot_a.bot_id.hex[:12]}"
        lane_b = f"bot:{bot_b.bot_id.hex[:12]}"
        await AgentMessage.objects.acreate(
            session=session,
            role=AgentMessage.Role.ASSISTANT,
            agent_kind=lane_a,
            content="违约金 20% 超过内控 10% 红线，建议压降。",
            turn_no=1,
            metadata={"model": "claude-sonnet", "lane_label": "企查查风控官"},
        )
        await AgentMessage.objects.acreate(
            session=session,
            role=AgentMessage.Role.ASSISTANT,
            agent_kind=lane_b,
            content="同时应核查对方涉诉风险与履约能力。",
            turn_no=1,
            metadata={"model": "deepseek-reasoner", "lane_label": "天眼查对抗官"},
        )

        async def _fake_llm(prompt: str, model: str) -> str:
            assert "方案 A" in prompt
            return '{"consensus": "同意压降违约金", "objections": "补充履行保障", "revision": "合并双方要点"}'

        critique = await run_cross_critique(
            session=session,
            user_id=user.pk,
            turn=1,
            lanes=[lane_a, lane_b],
            caller=_fake_llm,
        )
        assert len(critique.entries) == 2
        assert critique.entries[0]["label"] == "企查查风控官"
        assert critique.entries[1]["label"] == "天眼查对抗官"
        assert "同意压降违约金" in critique.entries[0]["consensus"]

    asyncio.run(_run())
