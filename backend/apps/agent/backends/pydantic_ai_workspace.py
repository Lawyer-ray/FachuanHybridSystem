"""每轮、每栏独享的业务状态。只在调用点读 deps，不向连接池写入用户或会话对象。"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from asgiref.sync import sync_to_async

from ..sse_types import CheckedQuote, Delivery, RenewalCheck, WorkReport
from .base import RunContext
from .pydantic_ai_brief import LegalBrief, render_brief
from .pydantic_ai_work import start_report, task_hint, update_steps

_FILE_READERS = {"read_agent_attachment", "read_folder_file"}


def _file_hits(name: str, args: dict[str, Any], result: Any) -> list[dict[str, Any]]:
    """只给确实返回的页图 / 已读取的文本段编号；不把字符位置当 PDF 页码。"""
    if not isinstance(result, list) or len(result) < 2:
        return []
    meta = result[0]
    if not isinstance(meta, dict) or meta.get("error") or not meta.get("filename"):
        return []
    base: dict[str, Any] = {"kind": "file", "name": str(meta["filename"])[:200]}
    if name == "read_agent_attachment":
        try:
            key = UUID(str(args.get("attachment_id")))
            if key != UUID(str(meta.get("attachment_id"))):
                return []
        except ValueError:
            return []
        base["attachment_id"] = str(key)
    hits = []
    if meta.get("strategy") in ("text", "mixed") and isinstance(result[1], str):
        content = result[1]
        # 用当前分段内的序号而非打印页码定位；脱敏可能改变字符数。
        for index in range(0, min(len(content), 24000), 1200):
            excerpt = content[index : index + 1200]
            if excerpt.strip():
                hits.append(
                    {
                        **base,
                        "clause": f"从字符 {args.get('start', 0)} 读取 · 第 {index // 1200 + 1} 段",
                        "text": excerpt,
                    }
                )
    pages = meta.get("pages_returned")
    if isinstance(pages, list):
        for page in pages[:10]:
            if type(page) is int and page > 0:
                hits.append({**base, "clause": f"原件第 {page} 页"})
    return hits


class TurnWorkspace:
    def __init__(self, ctx: RunContext, emit: Callable[[dict[str, Any]], None]) -> None:
        from ..services.chat.citations import CitationCollector

        self.ctx = ctx
        self.emit = emit
        self.citations = CitationCollector()
        self.report = WorkReport(topic="", steps=[], artifacts=[], quotes=[])

    def warn(self, message: str) -> None:
        if message not in self.report.notice:
            self.report.notice = (self.report.notice + " " + message).strip()[:600]
            self.publish()

    def review_answer(self, text: str) -> None:
        if self.ctx.isolated or self.ctx.system_prompt is not None:
            return
        available = {ref.cite_no for ref in self.citations.all}
        numbers = {int(n) for n in re.findall(r"\[K([0-9]{1,8})\]", text)}
        if numbers - available:
            self.warn("有引用编号未对应到本轮材料，请勿直接采信。")

    def publish(self) -> None:
        self.emit({"type": "activity", "status": "work", "work": self.report.model_dump(mode="json")})

    async def prepare(self) -> str:
        if self.ctx.isolated or self.ctx.system_prompt is not None:
            return ""
        self.report = await start_report(self.ctx)
        if self.report.topic:
            self.publish()
        return task_hint(self.report)

    async def check_evidence(self, cite_no: int, quote: str) -> str:
        """核对本轮某段引文是否逐字出自对应 K 号；只证明逐字匹配，不证明结论正确。"""
        from pydantic_ai import ModelRetry

        snippet = quote.strip()
        ref = next((r for r in self.citations.all if r.cite_no == cite_no), None)
        if not ref or not 4 <= len(snippet) <= 300 or snippet not in ref.text:
            raise ModelRetry("未能逐字定位。仅提交本轮已读来源的原文 4–300 字；否则注明未核实。")
        item = CheckedQuote(cite_no=cite_no, quote=snippet)
        if item not in self.report.quotes and len(self.report.quotes) < 8:
            self.report.quotes.append(item)
            self.publish()
        return f"本轮 [K{cite_no}] 原文匹配，仅核对了引文。"

    async def create_review_draft(self, brief: LegalBrief) -> dict[str, Any]:
        """应律师明确要求，把带本轮材料原文的分析导出为 Word 复核稿。只保存到当前会话，不递交或外发。"""
        from pydantic_ai import ModelRetry

        from ..services.artifacts import deliver_artifact

        try:
            document = await asyncio.to_thread(render_brief, brief, self.citations.all)
        except ValueError as exc:
            raise ModelRetry(str(exc)) from exc
        receipt = await sync_to_async(deliver_artifact)(
            session=self.ctx.session,
            user_id=self.ctx.user_id,
            result={"filename": brief.title + "（复核稿）.docx", "data_base64": base64.b64encode(document).decode()},
        )
        if receipt.get("status") == "ready":
            self.report.artifacts.append(Delivery.model_validate(receipt))
        else:
            self.report.notice = "复核稿未能保存，不要重复提交，请稍后核对。"
        self.publish()
        return receipt

    async def execute(self, name: str, args: dict[str, Any], call: Any) -> Any:
        result = await self._run(name, args, call)
        if self.ctx.isolated:
            return result
        data = result if isinstance(result, dict) else {}
        review = bool(data.get("error") or data.get("_truncated") or data.get("success") is False)
        if name in _FILE_READERS and isinstance(result, list) and result and isinstance(result[0], dict):
            review = review or bool(result[0].get("error") or result[0].get("truncated"))
        if name in ("verify_citations", "check_law_references"):
            refs = data.get("references")
            review = (
                review
                or bool(data.get("needs_review"))
                or data.get("coverage") == "format_only"
                or (
                    not isinstance(refs, list)
                    or not refs
                    or any(
                        not isinstance(ref, dict)
                        or ref.get("status") not in ("verified", "valid", "ok")
                        or ref.get("validity") in ("invalid", "repealed", "abolished")
                        for ref in refs
                    )
                )
            )
            if review:
                self.warn("法条或案号未全部核实，写入正式文书前请人工复核。")
        if name == "dispatch_research" and data.get("status") != "succeeded":
            self.warn("子任务未完整返回，不能据此认定未检索到相关资料。")
        changed = False
        if (
            data.get("status") == "ready"
            and data.get("artifact_id")
            and (name.startswith("download_") or name in ("render_renewal_application", "convert_document"))
        ):
            self.report.artifacts.append(Delivery.model_validate(data))
            changed = True
        if data.get("status") == "delivery_failed":
            self.warn("文件未交付，请核对文件格式、大小及会话权限。")
        if (
            name
            in ("render_renewal_application", "resolve_renewal_window", "extract_renewal_draft", "update_renewal_draft")
            and "renewal_check" in data
        ):
            self.report.renewal = RenewalCheck.model_validate(data["renewal_check"])
            review = review or self.report.renewal.blocked or self.report.renewal.degraded
            changed = True
        if update_steps(self.report, name, review=review) or changed:
            self.publish()
        return result

    async def _run(self, name: str, args: dict[str, Any], call: Any) -> Any:
        from .pydantic_ai_mcp import guard_tool_result
        from .pydantic_ai_renewal import check_draft, renewal_result

        if name == "render_renewal_application":
            check = check_draft(args.get("draft"))
            if check.blocked:
                return {
                    "status": "blocked",
                    "renewal_check": check.model_dump(),
                    "error": "未生成，请先核对缺项和冲突。",
                }
            self.report.renewal = check
        raw = await call(name, args)
        if (
            isinstance(raw, dict)
            and "data_base64" in raw
            and (name.startswith("download_") or name in ("render_renewal_application", "convert_document"))
        ):
            if self.ctx.isolated or self.ctx.user_id is None:
                return {"status": "delivery_failed", "error": "隔离运行不保存文件，请在律师会话中生成。"}
            from ..services.artifacts import deliver_artifact

            receipt = await sync_to_async(deliver_artifact)(
                session=self.ctx.session, user_id=self.ctx.user_id, result=raw
            )
            if receipt.get("filename"):
                # 只清洗人读的名称，避免 UUID 中的数字串被当成号码损坏。
                receipt["filename"] = guard_tool_result(receipt["filename"])
            return receipt

        guarded = guard_tool_result(raw)
        if self.ctx.isolated:
            return guarded
        guarded = renewal_result(name, raw, guarded)
        return self.annotate(name, args, guarded)

    def annotate(self, name: str, args: dict[str, Any], guarded: Any) -> Any:
        from ..services.chat.citations import CITABLE_TOOLS

        if name in _FILE_READERS:
            refs = self.citations.allocate(_file_hits(name, args, guarded))
        elif name in ("get_case", "get_contract") and isinstance(guarded, dict) and guarded.get("id"):
            # 当前实体详情与列表共用投影；不改其它运行时沿用的计数协议。
            list_name = "list_cases" if name == "get_case" else "list_contracts"
            refs = self.citations.ingest(
                tool_name=list_name, result=json.dumps({"items": [guarded]}, ensure_ascii=False, default=str)
            )
        elif name in CITABLE_TOOLS:
            result = guarded if isinstance(guarded, str) else json.dumps(guarded, ensure_ascii=False, default=str)
            refs = self.citations.ingest(tool_name=name, result=result)
        else:
            return guarded
        if not refs:
            return guarded
        self.emit({"type": "citations", "citations": self.citations.wire(refs)})
        # 先分号，再把同一张映射表交给模型。附件保留 SDK 原生多模态块。
        markers = {f"[K{ref.cite_no}]": [ref.name, ref.clause, ref.ref_id] for ref in refs}
        if name in _FILE_READERS:
            return [{**guarded[0], "_sources": markers}, *guarded[1:]]
        if isinstance(guarded, dict):
            return {**guarded, "_sources": markers}
        return {"result": guarded, "_sources": markers}
