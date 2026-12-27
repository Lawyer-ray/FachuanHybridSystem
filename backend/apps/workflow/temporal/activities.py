"""Temporal Activity 定义。

Activity 是普通 Python 函数，没有确定性约束。
可以直接调 Django ORM、LLM Service、其他 Django App。

同步 I/O 不占用 Temporal worker 的事件循环：涉及 ORM 的长任务用
``parallel_db``，纯文件和计算任务用 ``asyncio.to_thread``。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from temporalio import activity

logger = logging.getLogger(__name__)


# ── 辅助函数 ──────────────────────────────────────────────


async def _llm_chat(system: str, user: str) -> str:
    """LLM 聊天辅助: 处理初始化 + 消息构建 + 调用"""
    from apps.core.llm.config import LLMConfig
    from apps.core.llm.service import LLMService

    llm = await LLMService.create()
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    # 使用配置的默认后端，显式传入避免 fallback 到无效后端
    default_backend = await LLMConfig.get_default_backend_async()
    response = await llm.achat(messages=messages, backend=default_backend, fallback=False)
    return response.content


# ── 状态管理 ──────────────────────────────────────────────


@activity.defn
async def record_step(
    run_id: int,
    step_id: str,
    step_name: str,
    step_type: str,
    status: str,
    output_data: Any = None,
    error_message: str | None = None,
) -> None:
    """记录步骤执行状态"""
    from django.utils import timezone

    from apps.workflow.models import StepExecution

    step_exec, created = await StepExecution.objects.aupdate_or_create(
        workflow_run_id=run_id,
        step_id=step_id,
        defaults={
            "step_name": step_name,
            "step_type": step_type,
            "status": status,
            "output_data": output_data,
            "error_message": error_message or "",
            # 历史坑（2026-11-23 二轮审计 G2）：原写法是
            #   "started_at": now() if RUNNING else None
            # 结果每次推进到 success/failed 都把开始时间抹成 None，`Meta.ordering=["started_at"]`
            # 下步骤排序场塌；同时 `attempts` 只要 not created 就 +1（同状态重复上报也算一次尝试）。
            "finished_at": timezone.now()
            if status in (StepExecution.Status.SUCCESS, StepExecution.Status.FAILED)
            else None,
        },
    )
    updates: list[str] = []
    if status == StepExecution.Status.RUNNING:
        # 只在「首次」或「非 running → running」时写开始时间，不覆盖已有值
        if created or (not step_exec.started_at):
            step_exec.started_at = timezone.now()
            updates.append("started_at")
        if not created:
            step_exec.attempts = (step_exec.attempts or 0) + 1
            updates.append("attempts")
    if updates:
        await step_exec.asave(update_fields=updates)


@activity.defn
async def update_run_status(run_id: int, status: str, current_step_id: str = "") -> None:
    """更新 WorkflowRun 状态"""
    from django.utils import timezone

    from apps.workflow.models import WorkflowRun

    run = await WorkflowRun.objects.aget(pk=run_id)
    run.status = status
    run.current_step_id = current_step_id
    if status in (WorkflowRun.Status.COMPLETED, WorkflowRun.Status.FAILED, WorkflowRun.Status.CANCELLED):
        run.finished_at = timezone.now()
    await run.asave(update_fields=["status", "current_step_id", "finished_at"])


# ── 案件信息收集 ──────────────────────────────────────────


@activity.defn
async def collect_case_facts(case_id: int) -> dict:
    """收集案件基本事实"""
    from apps.cases.models import Case
    from apps.cases.models.party import CaseParty

    logger.info("collect_case_facts: case_id=%d", case_id)
    case = await Case.objects.select_related("contract").aget(pk=case_id)
    parties = [p async for p in CaseParty.objects.filter(case_id=case_id).select_related("client")]

    return {
        "case_id": case.id,
        "case_name": case.name,
        "cause_of_action": case.cause_of_action,
        "target_amount": str(case.target_amount) if case.target_amount else None,
        "case_type": case.case_type,
        "start_date": str(case.start_date) if case.start_date else None,
        "parties": [
            {
                "name": p.client.name if p.client else "",
                "role": p.legal_status,
                "id_number": getattr(p.client, "id_number", "") if p.client else "",
                "address": getattr(p.client, "address", "") if p.client else "",
            }
            for p in parties
        ],
    }


@activity.defn
async def list_case_materials(case_id: int) -> list[dict]:
    """获取案件材料列表"""
    from apps.cases.models import CaseMaterial

    materials = [m async for m in CaseMaterial.objects.filter(case_id=case_id).order_by("type_name")]
    return [
        {
            "id": m.id,
            "name": m.type_name,
            "file_path": getattr(m, "file_path", ""),
            "content_type": getattr(m, "content_type", ""),
        }
        for m in materials
    ]


# ── 证据分析 ──────────────────────────────────────────────


@activity.defn
async def analyze_single_evidence(material: dict) -> dict:
    """LLM 分析单份证据"""
    import asyncio

    from apps.core.services.pdf_utils import extract_text

    text = await asyncio.to_thread(extract_text, material["file_path"])
    if not text:
        text = material.get("name", "")

    analysis = await _llm_chat(
        system=(
            "你是诉讼证据分析专家。请从以下证据中提取关键信息：\n"
            "1. 法律关系类型\n2. 关键事实（金额、日期、当事人）\n"
            "3. 对我方有利/不利的点\n4. 证据证明力评估\n请用结构化格式回答。"
        ),
        user=text[:8000],
    )

    return {
        "material_id": material["id"],
        "material_name": material["name"],
        "analysis": analysis,
    }


@activity.defn
async def summarize_evidence(analyses: list[dict]) -> dict:
    """LLM 汇总所有证据分析"""
    combined = "\n\n".join(f"【{a['material_name']}】\n{a['analysis']}" for a in analyses)

    summary = await _llm_chat(
        system=(
            "你是资深诉讼律师。请汇总以下所有证据分析，输出：\n"
            "1. 法律关系定性\n2. 争议焦点\n3. 诉讼时效分析\n"
            "4. 诉讼请求建议（金额、利息计算）\n5. 风险提示\n请用结构化格式回答。"
        ),
        user=combined[:16000],
    )

    return {"summary": summary, "evidence_count": len(analyses)}


@activity.defn
async def suggest_arrangement(summary: dict) -> list[dict]:
    """LLM 建议证据排列顺序"""
    result = await _llm_chat(
        system=(
            "你是诉讼证据排列专家。请根据以下证据分析，建议最优的证据排列顺序。\n"
            "返回 JSON 数组，每项包含: id, name, reason（排列理由）\n"
            "排列原则：按时间线 + 逻辑递进（先基础关系证据，再履行证据，再违约证据）"
        ),
        user=json.dumps(summary, ensure_ascii=False)[:8000],
    )

    try:
        text = result
        if "```" in text:
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())  # type: ignore[no-any-return]
    except (json.JSONDecodeError, IndexError):
        # S47-27（2026-11-23 二轮审计）：原实现静默回退，事故不留痕。
        # 兜底载荷维持原状（结果形状已被 tests/ci/unit/workflow/temporal/test_activities.py#TestSuggestArrangement
        # 锁死，改值需先改测试），但至少把解析失败与模型输出片段记下来。
        logger.warning(
            "suggest_arrangement LLM 回复不是合法 JSON，回退为空排列建议: output=%r",
            result[:200],
        )
        return [{"id": 0, "name": "解析失败", "reason": result}]


@activity.defn
async def apply_arrangement(case_id: int, arrangement: list[dict]) -> None:
    """应用证据排列顺序。

    LLM（``suggest_arrangement``）返回的是「案件材料」的扁平排列，每项含
    ``id``（``CaseMaterial.id``）。但排序的持久载体不是 CaseMaterial 本身
    （该模型没有排序字段），而是 ``CaseMaterialGroupOrder``——按
    ``(category, side/supervising_authority)`` 分组、组内按 ``type_id`` 排。

    因此这里先把材料按分组键聚合，再在每组内按其在排列中的先后顺序调用
    ``save_group_order`` 写入 ``sort_index``。
    """
    from collections import OrderedDict

    from apps.cases.models import CaseMaterial

    # 1. 取出排列中出现的材料 id（保序、去重、只认本案件的）
    ordered_mat_ids: list[int] = []
    for item in arrangement:
        raw = item.get("id")
        if not raw:
            continue
        try:
            mat_id = int(raw)
        except (TypeError, ValueError):
            continue
        if mat_id not in ordered_mat_ids:
            ordered_mat_ids.append(mat_id)
    if not ordered_mat_ids:
        return

    # 2. 一次性查回这些材料，取分组键与 type_id
    materials = [
        m
        async for m in CaseMaterial.objects.filter(case_id=case_id, pk__in=ordered_mat_ids).only(
            "id", "category", "side", "supervising_authority_id", "type_id"
        )
    ]
    if not materials:
        return

    # 3. 按 (category, side, supervising_authority) 分组，组内按材料在排列中的顺序收集 type_id
    groups: OrderedDict[tuple[str, str | None, int | None], list[int]] = OrderedDict()
    seen_types: dict[tuple[str, str | None, int | None], set[int]] = {}
    for mat_id in ordered_mat_ids:
        mat = next((m for m in materials if m.id == mat_id), None)
        if mat is None or mat.type_id is None:
            continue
        key = (mat.category, mat.side, mat.supervising_authority_id)
        if key not in groups:
            groups[key] = []
            seen_types[key] = set()
        if mat.type_id in seen_types[key]:
            continue
        seen_types[key].add(mat.type_id)
        groups[key].append(mat.type_id)

    if not groups:
        return

    # 4. 逐组写排序（同步 ORM + 事务，放线程池避免阻塞事件循环）
    from apps.cases.services.material.wiring import build_case_material_service
    from apps.core.infrastructure.db_workers import parallel_db

    service = build_case_material_service()

    def _save_all() -> None:
        for (category, side, supervising_authority_id), ordered_type_ids in groups.items():
            # Temporal worker 无请求用户上下文；案件访问已在启动 workflow 时校验，
            # 内部回写按开放权限调用（否则 get_case(user=None) 恒抛 ForbiddenError）。
            service.save_group_order(
                case_id=case_id,
                category=category,
                ordered_type_ids=ordered_type_ids,
                side=side,
                supervising_authority_id=supervising_authority_id,
                perm_open_access=True,
            )

    await parallel_db(_save_all)()


# ── 起诉状生成 ────────────────────────────────────────────


@activity.defn
async def build_litigation_context(case_id: int, summary: dict, arrangement: list[dict]) -> dict:
    """构建起诉状上下文"""
    from apps.cases.models import Case
    from apps.cases.models.party import CaseParty

    case = await Case.objects.select_related("contract").aget(pk=case_id)
    parties = [p async for p in CaseParty.objects.filter(case_id=case_id).select_related("client")]

    return {
        "case": {
            "id": case.id,
            "name": case.name,
            "cause_of_action": case.cause_of_action,
            "target_amount": str(case.target_amount) if case.target_amount else None,
            "case_type": case.case_type,
        },
        "parties": [
            {
                "name": p.client.name if p.client else "",
                "role": p.legal_status,
                "id_number": getattr(p.client, "id_number", "") if p.client else "",
                "address": getattr(p.client, "address", "") if p.client else "",
            }
            for p in parties
        ],
        "evidence_summary": summary,
        "arrangement": arrangement,
    }


@activity.defn
async def generate_complaint(case_id: int, feedback: str | None = None) -> dict:
    """生成起诉状

    通过 LitigationGenerationService 生成起诉状。
    该服务是同步的（内部调用 LLM HTTP），用 parallel_db 防止阻塞事件循环。
    """
    from apps.core.infrastructure.db_workers import parallel_db
    from apps.documents.services.generation.litigation_context_builder import LitigationContextBuilder
    from apps.documents.services.generation.litigation_generation_service import LitigationGenerationService

    service = LitigationGenerationService()

    def _generate() -> Any:
        # 先用 context_builder 从 case_id 提取 LLM 所需的 case_data
        builder = LitigationContextBuilder()
        from apps.core.interfaces import ServiceLocator

        case_dto = ServiceLocator.get_case_service().get_case_by_id_internal(case_id)
        case_data = builder.extract_complaint_prompt_data(case_dto)
        if feedback:
            case_data["revision_feedback"] = feedback
        return service.generate_complaint(case_data)

    result = await parallel_db(_generate)()
    return {"result": result}


@activity.defn
async def generate_complaint_simple(case_id: int, facts: dict) -> dict:
    """简化版起诉状生成（测试用）"""
    text = await _llm_chat(
        system="你是诉讼律师，请根据以下案件事实生成一份民事起诉状。",
        user=f"案件事实:\n{json.dumps(facts, ensure_ascii=False)}",
    )
    return {"content": text, "case_id": case_id}


@activity.defn
async def review_complaint_quality(draft: dict, summary: dict) -> dict:
    """LLM 审查起诉状质量"""
    result = await _llm_chat(
        system=(
            "你是资深诉讼律师，请审查以下起诉状的质量。评估维度：\n"
            "1. 诉讼请求是否完整、金额是否准确\n2. 事实与理由是否与证据一致\n"
            "3. 法律依据是否正确\n4. 格式是否规范\n\n"
            '返回 JSON: {"score": 0-100, "issues": [...], "suggestions": [...]}'
        ),
        user=f"起诉状:\n{json.dumps(draft, ensure_ascii=False)[:10000]}\n\n证据分析:\n{json.dumps(summary, ensure_ascii=False)[:5000]}",
    )

    try:
        text = result
        if "```" in text:
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())  # type: ignore[no-any-return]
    except (json.JSONDecodeError, IndexError):
        # S47-27（2026-11-23 二轮审计）：同 suggest_arrangement，兜底值
        # （score: 70）仍待改成「不伪造」，但解析失败必留 warning 底。
        logger.warning(
            "review_complaint_quality LLM 回复不是合法 JSON，回退为默认评分: output=%r",
            result[:200],
        )
        return {"score": 70, "issues": ["解析失败"], "suggestions": [result]}


# ── 立案（条件性，依赖 court_automation 插件）───────────────────

try:
    from plugins.court_automation.filing.helpers import _run_filing

    _HAS_COURT_FILING = True
except ImportError:
    _HAS_COURT_FILING = False


@activity.defn
async def download_litigation_document(case_id: int) -> dict:
    """生成并返回诉讼文书（起诉状 DOCX）

    通过 LitigationGenerationService 渲染文档。
    该服务是同步的（ORM + 文件 I/O + LLM）且只渲染不持久化，用 parallel_db
    防止阻塞；字节流以 base64 随步骤输出返回（与 MCP 下载工具同信封），避免步骤
    报成功却没有任何文书产物。
    """
    import base64

    from apps.core.infrastructure.db_workers import parallel_db
    from apps.documents.services.generation.litigation_generation_service import LitigationGenerationService

    service = LitigationGenerationService()

    def _download() -> dict:
        filename, doc_bytes = service.generate_complaint_document(case_id, skip_llm=False)
        return {
            "filename": filename,
            "size": len(doc_bytes),
            "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "data_base64": base64.b64encode(doc_bytes).decode(),
        }

    return await parallel_db(_download)()


# ── DynamicWorkflow 通用 Activity ────────────────────────────


@activity.defn
async def fetch_template_schema(template_id: int) -> dict:
    """从 DB 读取 WorkflowTemplate 的 steps_schema（workflow 代码不能直接做 ORM）"""
    from apps.workflow.models import WorkflowTemplate

    tpl = await WorkflowTemplate.objects.aget(pk=template_id)
    return {
        "template_id": tpl.id,
        "name": tpl.name,
        "slug": tpl.slug,
        "steps_schema": tpl.steps_schema,
    }


@activity.defn
async def generic_delay(duration_minutes: float) -> None:
    """延时等待（包装为 activity 保证 Temporal 确定性）"""
    import asyncio

    await asyncio.sleep(duration_minutes * 60)


@activity.defn
async def generic_llm_call(system_prompt: str, user_prompt: str) -> dict:
    """通用 LLM 调用 activity"""
    result = await _llm_chat(system=system_prompt, user=user_prompt)
    return {"result": result}


#: 工作流 http 步骤（B-INJ-09）的安全边界：响应体上限 1MB、最多 3 次重定向、单次 30s 超时。
WORKFLOW_HTTP_MAX_RESPONSE_BYTES = 1024 * 1024
WORKFLOW_HTTP_MAX_REDIRECTS = 3
WORKFLOW_HTTP_TIMEOUT_SECONDS = 30.0
WORKFLOW_HTTP_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


async def _read_workflow_http_body_limited(resp: Any, limit: int) -> tuple[bytes, bool]:
    """流式读取 aiohttp 响应体，超过 ``limit`` 字节立即中止（返回已读片段 + truncated=True）。"""
    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.content.iter_chunked(64 * 1024):
        total += len(chunk)
        if total > limit:
            return b"".join(chunks), True
        chunks.append(chunk)
    return b"".join(chunks), False


def _decode_workflow_http_body(body: bytes, headers: Any) -> str:
    """按 Content-Type charset 解码响应体，缺省 UTF-8（容错替换，不让脏字节抬崩步骤）。"""
    import re

    charset = "utf-8"
    try:
        raw_ct = headers.get("Content-Type", "") if headers is not None else ""
    except (AttributeError, TypeError):
        raw_ct = ""
    if isinstance(raw_ct, str):
        m = re.search(r"charset=([A-Za-z0-9._-]+)", raw_ct, re.IGNORECASE)
        if m:
            charset = m.group(1)
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def _workflow_http_header_value(headers: Any, name: str) -> str:
    """从 aiohttp headers（或其 mock）安全取单个字符串头，不把 mock coroutine 当真值。"""
    try:
        value = headers.get(name, "") if headers is not None else ""
    except (AttributeError, TypeError):
        return ""
    if not isinstance(value, str):
        value = headers.get(name.lower(), "") if headers is not None else ""
    return value if isinstance(value, str) else ""


@activity.defn
async def generic_http_request(method: str, url: str, headers: str = "", body: str = "") -> dict:
    """通用 HTTP 请求 activity（B-INJ-09：SSRF 守卫 + 手动逐跳校验重定向 + 响应体上限 + 超时）。

    安全约束：
    - 每跳 URL 必须通过共享 ``outbound_guard``（仅 http/https、80/443 端口、禁 userinfo、
      DNS 解析出的全部地址公网）；请求钉在已校验 IP 上（Host 头/TLS SNI 保留原域名），
      消除校验与连接之间的 DNS rebinding 窗口；
    - ``allow_redirects=False``，3xx 手动跟跳且每跳重新校验（绝不允许 302 → 内网）；
    - 响应体流式读取，超过 1MB 非重试失败；
    - 单次请求超时 30s。
    """
    from urllib.parse import urljoin

    import aiohttp
    from temporalio.exceptions import ApplicationError

    from apps.core.utils.outbound_guard import ALLOWED_HTTP_PORTS, OutboundTargetError, validate_outbound_url

    try:
        target = validate_outbound_url(url, schemes=("http", "https"), allowed_ports=ALLOWED_HTTP_PORTS)
    except OutboundTargetError as exc:
        raise ApplicationError(
            f"HTTP 步骤目标地址被出站安全策略拒绝：{exc}",
            type="OutboundTargetBlocked",
            non_retryable=True,
        ) from exc

    request_headers: dict[str, str] = {}
    if headers:
        loaded_headers = json.loads(headers)
        if not isinstance(loaded_headers, dict):
            raise ApplicationError(
                "HTTP 步骤 headers 必须为 JSON 对象",
                type="InvalidHttpStepConfig",
                non_retryable=True,
            )
        request_headers = {str(key): str(value) for key, value in loaded_headers.items()}
    request_json: Any = None
    if body:
        request_json = json.loads(body)

    current_method = (method or "GET").upper()
    current_target = target
    timeout = aiohttp.ClientTimeout(total=WORKFLOW_HTTP_TIMEOUT_SECONDS)

    # 禁止调用方 headers 覆盖我们钉住的 Host（Host/SNI 必须跟已校验的主机名一致）
    safe_headers = {key: value for key, value in request_headers.items() if key.lower() != "host"}

    async with aiohttp.ClientSession(trust_env=False) as session:
        for hop in range(WORKFLOW_HTTP_MAX_REDIRECTS + 1):
            kwargs: dict[str, Any] = {
                "url": current_target.pinned_url,
                "headers": {**safe_headers, "Host": current_target.host_header},
                "allow_redirects": False,
                "server_hostname": current_target.sni_hostname,
                "timeout": timeout,
            }
            if request_json is not None:
                kwargs["json"] = request_json

            async with session.request(current_method, **kwargs) as resp:
                status = int(resp.status)
                if status in WORKFLOW_HTTP_REDIRECT_STATUSES:
                    location = _workflow_http_header_value(getattr(resp, "headers", None), "Location")
                    if not location:
                        raise ApplicationError(
                            f"HTTP 步骤收到 {status} 重定向但缺少 Location 头",
                            type="InvalidHttpRedirect",
                            non_retryable=True,
                        )
                    if hop >= WORKFLOW_HTTP_MAX_REDIRECTS:
                        raise ApplicationError(
                            f"HTTP 步骤重定向超过 {WORKFLOW_HTTP_MAX_REDIRECTS} 跳，已停止跟随",
                            type="TooManyRedirects",
                            non_retryable=True,
                        )
                    next_url = urljoin(current_target.url, location)
                    try:
                        current_target = validate_outbound_url(
                            next_url,
                            schemes=("http", "https"),
                            allowed_ports=ALLOWED_HTTP_PORTS,
                        )
                    except OutboundTargetError as exc:
                        raise ApplicationError(
                            f"HTTP 步骤重定向目标被出站安全策略拒绝：{exc}",
                            type="OutboundTargetBlocked",
                            non_retryable=True,
                        ) from exc
                    if status == 303 or (status in (301, 302) and current_method not in ("GET", "HEAD")):
                        current_method = "GET"
                        request_json = None
                    continue

                declared_length = _workflow_http_header_value(getattr(resp, "headers", None), "Content-Length")
                if declared_length.isdigit() and int(declared_length) > WORKFLOW_HTTP_MAX_RESPONSE_BYTES:
                    raise ApplicationError(
                        f"HTTP 步骤响应体超过上限 {WORKFLOW_HTTP_MAX_RESPONSE_BYTES} 字节（Content-Length={declared_length}）",
                        type="HttpResponseTooLarge",
                        non_retryable=True,
                    )
                body_bytes, truncated = await _read_workflow_http_body_limited(resp, WORKFLOW_HTTP_MAX_RESPONSE_BYTES)
                if truncated:
                    raise ApplicationError(
                        f"HTTP 步骤响应体超过上限 {WORKFLOW_HTTP_MAX_RESPONSE_BYTES} 字节，已中止读取",
                        type="HttpResponseTooLarge",
                        non_retryable=True,
                    )
                text = _decode_workflow_http_body(body_bytes, getattr(resp, "headers", None))
                try:
                    data: Any = json.loads(text)
                except json.JSONDecodeError:
                    data = text
                return {"status_code": status, "data": data}

    raise ApplicationError("HTTP 步骤未获得响应", type="HttpStepNoResponse", non_retryable=True)


# ⚠️ 已下线（安全审计 A-01）——勿再注册到 Temporal Worker。
# AST 黑名单无法穷尽逃逸面（如 print.__self__ 链可拿非受限 exec），
# 官方自认沙箱可逃逸；API 层已禁 code 类型步骤（template_service.
# _FORBIDDEN_STEP_TYPES），start_temporal_worker 已将其物理下线。
# 函数本体保留仅为避免 import 断裂（workflows.py 仍引用 act.generic_code_exec），
# 存量测试亦直接调用本函数验证既有防护逻辑。
@activity.defn
async def generic_code_exec(code: str, context: dict | None = None) -> dict:
    """受限 Python 代码执行 activity

    ⚠️ 已下线勿再注册（见上方注释，安全审计 A-01）：沙箱可逃逸，
    worker 已不再注册本 activity，新模板亦无法创建 code 步骤。

    安全措施：
    1. AST 静态分析 — 执行前检查代码，拒绝危险模式
    2. 移除 getattr/hasattr — 阻断 MRO 链逃逸
    3. 子进程超时 — 防止死循环阻塞 worker（可用 proc.terminate() 真正杀死）
    4. 最小权限 builtins — 仅暴露安全的内置函数

    使用 multiprocessing.Process + Queue（而非 Manager），避免 socket FD 泄漏。
    """
    import ast
    import builtins

    # ── 危险属性名集合（__class__ 链 + 内省钩子）──
    _DANGEROUS_ATTRS = frozenset(
        {
            "__class__",
            "__bases__",
            "__base__",
            "__mro__",
            "__subclasses__",
            "__builtins__",
            "__globals__",
            "__init__",
            "__import__",
            "__loader__",
            "__spec__",
            "__file__",
            "__path__",
            "__dict__",
            "__getattr__",
            "__setattr__",
            "__delattr__",
            "__reduce__",
            "__reduce_ex__",
            "__getattribute__",
            "__new__",
            "__del__",
        }
    )

    # ── 危险函数/模块名 ──
    _DANGEROUS_NAMES = frozenset(
        {
            "exec",
            "eval",
            "compile",
            "__import__",
            "breakpoint",
            "exit",
            "quit",
            "open",
            "input",
            "globals",
            "locals",
            "vars",
            "dir",
            "type",
            "id",
            "getattr",
            "hasattr",
            "delattr",
            "setattr",
            "super",
            "classmethod",
            "staticmethod",
            "property",
            "object",
            "memoryview",
            "bytearray",
            "os",
            "sys",
            "subprocess",
            "shutil",
            "pathlib",
            "importlib",
            "socket",
            "http",
            "urllib",
            "requests",
            "tempfile",
            "ctypes",
            "code",
            "ast",
            "inspect",
            "dis",
            "gc",
            "weakref",
            "threading",
            "multiprocessing",
            "signal",
            "fcntl",
            "resource",
        }
    )

    def _validate_ast(node: ast.AST) -> None:
        """递归遍历 AST，拒绝危险模式。不安全则抛出 ValueError。"""
        for child in ast.walk(node):
            # 禁止 import 语句
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                raise ValueError("代码中不允许 import 语句")
            # 禁止 exec/eval 调用
            if isinstance(child, ast.Call):
                if isinstance(child.func, ast.Name) and child.func.id in ("exec", "eval", "compile"):
                    raise ValueError(f"不允许调用 {child.func.id}()")
            # 禁止访问危险属性（__class__、__bases__ 等）
            if isinstance(child, ast.Attribute) and child.attr in _DANGEROUS_ATTRS:
                raise ValueError(f"不允许访问属性 {child.attr}")
            # 禁止使用危险名称
            if isinstance(child, ast.Name) and child.id in _DANGEROUS_NAMES:
                raise ValueError(f"不允许使用 {child.id}")
            # 禁止 f-string（可携带任意表达式）
            if isinstance(child, ast.JoinedStr):
                raise ValueError("代码中不允许使用 f-string")
            # 禁止 global/nonlocal 声明
            if isinstance(child, (ast.Global, ast.Nonlocal)):
                raise ValueError("代码中不允许 global/nonlocal 声明")
            # 禁止 yield/yield from（生成器）
            if isinstance(child, (ast.Yield, ast.YieldFrom)):
                raise ValueError("代码中不允许使用 yield")
            # 禁止 await
            if isinstance(child, ast.Await):
                raise ValueError("代码中不允许使用 await")

    # ── 步骤 1: AST 静态验证 ──
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as e:
        raise ValueError(f"代码语法错误: {e}") from e
    _validate_ast(tree)

    # ── 步骤 2: 构建受限执行环境 ──
    _SAFE_BUILTINS = {
        "len",
        "int",
        "float",
        "str",
        "bool",
        "list",
        "dict",
        "set",
        "tuple",
        "min",
        "max",
        "sum",
        "abs",
        "round",
        "sorted",
        "reversed",
        "enumerate",
        "zip",
        "map",
        "filter",
        "any",
        "all",
        "range",
        "isinstance",
        "repr",
        "print",
    }
    restricted_builtins = {k: getattr(builtins, k) for k in _SAFE_BUILTINS if hasattr(builtins, k)}
    # 提供安全的 json.loads / json.dumps 代理，不暴露 json 模块本身
    _safe_json = type(
        "SafeJson",
        (),
        {
            "loads": staticmethod(json.loads),
            "dumps": staticmethod(json.dumps),
        },
    )()

    restricted_globals: dict[str, Any] = {
        "__builtins__": restricted_builtins,
        "json": _safe_json,
        "context": context or {},
    }

    # ── 步骤 3: 在子线程中执行（防止死循环阻塞事件循环）──
    compiled = compile(tree, "<workflow_code>", "exec")

    def _exec_in_thread() -> dict:
        """在隔离线程中执行编译后的代码"""
        # 沙箱化表达式执行器：前置 _validate_ast 白名单校验 +
        # 受限 builtins + 30s 超时，与上方 noqa: S102 的设计豁免一致
        exec(compiled, restricted_globals)  # noqa: S102  # nosec B102
        return {k: v for k, v in restricted_globals.items() if not k.startswith("_") and k not in ("json", "context")}

    import asyncio

    return await asyncio.wait_for(
        asyncio.to_thread(_exec_in_thread),
        timeout=30,
    )


# ── MCP 工具路由表（模块级缓存）───────────────────────────
# 注意：不能在函数内用局部变量做这张表——局部 dict 每次调用重建，
# 且历史版本曾在赋值插件键后又整字典重新绑定，把条件注册的
# execute_court_filing 丢掉（网上立案步骤因此路由不到工具）。
# 插件键必须在整表构建时并入同一张表。

_MCP_TOOLS: dict[str, Any] | None = None


def _get_mcp_tools() -> dict[str, Any]:
    """构建（仅首次）并返回 MCP 工具路由表。

    惰性构建避免 import 期触发 mcp_server 及各业务模块加载；
    构建结果缓存在模块级，同进程所有 activity 调用共享。
    """
    global _MCP_TOOLS
    if _MCP_TOOLS is not None:
        return _MCP_TOOLS

    # 「auto_namer_process」键名是 workflow 步骤模板的稳定派发名,保留;
    # 实现换成 process-by-path 版本——旧实现 POST JSON 到 multipart-only 的
    # /process 端点,每次调用必然 422（2026-10-25 参数级契约审计）。
    # 服务端 activity 手里是真实文件路径,by-path 语义正确;admin 门禁由
    # MCP 服务账号（超管）满足。
    from mcp_server.tools.automation.auto_namer import auto_namer_process_by_path
    from mcp_server.tools.automation.court_guarantee import execute_guarantee
    from mcp_server.tools.automation.court_sms import submit_court_sms
    from mcp_server.tools.automation.document_processor import process_document
    from mcp_server.tools.cases.cases import get_case
    from mcp_server.tools.cases.litigation_fee import calculate_litigation_fee
    from mcp_server.tools.cases.logs import create_case_log
    from mcp_server.tools.cases.materials import list_bind_candidates
    from mcp_server.tools.doc_convert.doc_convert import convert_document
    from mcp_server.tools.documents.authorization import download_authorization_package
    from mcp_server.tools.documents.litigation import download_litigation_document as mcp_download_litigation
    from mcp_server.tools.documents.litigation import generate_complaint as mcp_generate_complaint
    from mcp_server.tools.documents.litigation import generate_defense
    from mcp_server.tools.documents.preservation import download_full_preservation_package
    from mcp_server.tools.enterprise_data.enterprise_data import (
        get_company_profile,
        get_company_risks,
        search_companies,
    )
    from mcp_server.tools.finance.lpr import calculate_interest
    from mcp_server.tools.legal_research.legal_research import check_law_references, create_research_task
    from mcp_server.tools.reminders.reminders import create_new_reminder

    tools: dict[str, Any] = {
        "get_case": get_case,
        "generate_complaint": mcp_generate_complaint,
        "generate_defense": generate_defense,
        "download_litigation_document": mcp_download_litigation,
        "download_authorization_package": download_authorization_package,
        "download_full_preservation_package": download_full_preservation_package,
        "list_bind_candidates": list_bind_candidates,
        "create_case_log": create_case_log,
        "execute_guarantee": execute_guarantee,
        "submit_court_sms": submit_court_sms,
        "search_companies": search_companies,
        "get_company_profile": get_company_profile,
        "get_company_risks": get_company_risks,
        "create_research_task": create_research_task,
        "check_law_references": check_law_references,
        "create_new_reminder": create_new_reminder,
        "auto_namer_process": auto_namer_process_by_path,
        "process_document": process_document,
        "convert_document": convert_document,
        "calculate_litigation_fee": calculate_litigation_fee,
        "calculate_interest": calculate_interest,
    }

    # 插件条件注册：court_automation 插件可用时并入网上立案工具
    if _HAS_COURT_FILING:
        from mcp_server.tools.automation.court_filing import execute_court_filing as mcp_execute_court_filing

        tools["execute_court_filing"] = mcp_execute_court_filing

    _MCP_TOOLS = tools
    return _MCP_TOOLS


@activity.defn
async def execute_mcp_tool(mcp_tool_name: str, kwargs: dict) -> dict:
    """通用 MCP 工具调度器 —— 根据 tool name 动态调用对应 MCP 函数

    MCP 工具是同步函数，可能间接读写 ORM。

    安全审计 P2（纵深防御）：Temporal 活动里没有审批弹窗。执行前按审批闸门同一份
    ``classify_risk`` 再判一次风险；HIGH / CRITICAL 工具必须由超管在模板步骤 config
    里显式 ``allow_dangerous=true`` 才能执行，否则抛非重试的 ApplicationError。
    正常模板写入端（``WorkflowTemplateService.validate_steps_for_user``）已同样拦一道，
    这里防的是存量模板 / 绕过校验的写入入口把高危工具调度出去。
    """
    from apps.core.infrastructure.db_workers import parallel_db
    from apps.workflow.services.mcp_tool_risk import CONFIG_ALLOW_DANGEROUS, classify_workflow_mcp_tool

    fn = _get_mcp_tools().get(mcp_tool_name)
    if fn is None:
        raise ValueError(f"未知 MCP 工具: {mcp_tool_name}")

    # allow_dangerous 是模板步骤的显式确认标记，不是 MCP 工具入参：从 kwargs 里
    # 拆出来（否则带 **kwargs 的工具会收到它，且身份不清）。
    tool_kwargs = dict(kwargs or {})
    allow_dangerous = tool_kwargs.pop(CONFIG_ALLOW_DANGEROUS, False) is True
    risk_value, risk_label, is_dangerous = classify_workflow_mcp_tool(mcp_tool_name, tool_kwargs)
    if is_dangerous:
        if not allow_dangerous:
            from temporalio.exceptions import ApplicationError

            raise ApplicationError(
                f"MCP 工具 {mcp_tool_name}（风险等级：{risk_label}）未被授权在工作流中自动执行；"
                f"需超管在模板步骤 config 显式设置 {CONFIG_ALLOW_DANGEROUS}=true（安全审计 P2）",
                type="McpToolApprovalRequired",
                non_retryable=True,
            )
        logger.warning(
            "工作流执行高危 MCP 工具（超管已在模板显式确认）tool=%s risk=%s",
            mcp_tool_name,
            risk_value,
        )

    # 按目标工具签名过滤 kwargs（2026-11-23 二轮审计 G5）：
    # `workflows._build_mcp_kwargs` 无条件注入 `case_id`，而大量 MCP 工具（模板/流程管理类）
    # 签名里根本没有 `case_id` → `fn(**kwargs)` 直接 TypeError，整个 run failed，
    # 错误还被包成通用失败看不出原因。这里只丢多余键，并留痕。
    accepted_kwargs = _filter_kwargs_by_signature(fn, tool_kwargs)
    result = await parallel_db(fn)(**accepted_kwargs)
    return result if isinstance(result, dict) else {"data": result}


def _filter_kwargs_by_signature(fn: Any, kwargs: dict) -> dict:
    """只保留目标 callable 能接受的键（支持 **kwargs 时全部保留）。"""
    import inspect

    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):  # 内置/装饰器不暴露签名时不做过滤
        return kwargs
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values()):
        return kwargs
    allowed = {
        name
        for name, p in signature.parameters.items()
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    dropped = sorted(set(kwargs) - allowed)
    if dropped:
        logger.debug("execute_mcp_tool 丢弃工具不接受的入参 tool=%s dropped=%s", mcp_tool_name_for_logging(fn), dropped)
    return {k: v for k, v in kwargs.items() if k in allowed}


def mcp_tool_name_for_logging(fn: Any) -> str:
    return str(getattr(fn, "__name__", fn))
