"""同步任务执行（``ContractOASyncService`` 的 同步任务编排 / 异步核心 / 候选降级检索）。

从 ``contract_oa_sync_service.py`` 按子域拆出的 mixin，**方法体仍定义在宿主模块的语义下**：
本模块不持有任何业务名引用，一律经 ``self._host`` 回查 ``contract_oa_sync_service`` 的模块 globals。

.. important::
   在本文件里**禁止**直接写 ``Contract`` / ``ContractOASyncSession`` / ``timezone`` 等裸名——
   它们在本模块 globals 里不存在，会 ``NameError``；且测试 patch 的是**宿主模块的绑定位置**
   （``contract_oa_sync_service.Contract`` 等 7 处），只有经 ``self._host`` 回查才能命中。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from django.db import connection

from ._oa_service_contract import _OAServiceContract

if TYPE_CHECKING:
    from apps.contracts.models import ContractOaBackfillBot
    from apps.oa_filing.services.oa_scripts.jtn.case_import import OAListCaseCandidate
from apps.contracts.models import Contract, ContractOASyncSession
from apps.oa_filing.services.oa_scripts.jtn.case_import import JtnCaseImportScript

logger = logging.getLogger(__name__)

# ── 演示库的模拟同步 ───────────────────────────────────────────────────────────
#
# 演示库里没有律所 OA 的真实账号（也不该有）。真跑下去 `_resolve_oa_credential` 会直接
# 失败成「未找到 OA 账号」，弹窗里那条进度条就永远停在 0%——现场看到的是一条不会动的
# 条，谁也分不清是排队、卡死还是没配账号。
#
# 所以演示库走下面这段**显式模拟**：按真实形状写 total_count / processed_count /
# progress_message，逐条推进（有可感知的耗时），最后 completed 并给出与种子
# `last_summary` 口径一致的计数。目的只有一个——让「机器人在扫、一条条回填」这件事
# 在屏幕上真的发生。**非演示库一行都走不到这里**（`_is_demo_database()` 挡在前面）。
DEMO_SYNC_STEP_SECONDS = 0.8
DEMO_SYNC_MAX_CONTRACTS = 8


def _is_demo_database() -> bool:
    db_name = str(connection.settings_dict.get("NAME") or "")
    return db_name.endswith("_demo")


def _counts_summary(
    *,
    matched_count: int,
    multiple_count: int,
    not_found_count: int,
    error_count: int,
    filled_count: int | None,
) -> dict[str, int]:
    """会话 summary 的计数部分。

    ``filled_count`` 只由机器人路径传值：人工路径必须保持改造前那 4 个键一字不多
    （前端按固定键读，多一个键就多一次无谓的兼容判断）。
    """
    summary = {
        "matched_count": matched_count,
        "multiple_count": multiple_count,
        "not_found_count": not_found_count,
        "error_count": error_count,
    }
    if filled_count is not None:
        summary["filled_count"] = filled_count
    return summary


class _OASyncTaskMixin(_OAServiceContract):
    """子域 mixin：具体方法见 ``contract_oa_sync_service.ContractOASyncService``。"""

    def run_sync_task(self, *, session_id: int, bot_id: int = 0) -> None:  # pragma: no cover
        session = self._host.ContractOASyncSession.objects.select_related("started_by").filter(id=session_id).first()
        if session is None:
            logger.warning("contract_oa_sync_session_missing", extra={"session_id": session_id})
            return

        if session.status in {self._host.ContractOASyncStatus.COMPLETED, self._host.ContractOASyncStatus.CANCELLED}:
            return

        if _is_demo_database():
            self._run_demo_sync(session)
            return

        bot = self._load_backfill_bot(bot_id=bot_id)
        try:
            credential = self._resolve_oa_credential(lawyer_id=session.started_by_id)
            # 机器人路径只扫「watch_since 之后创建的合同」——OA 列表页没有日期筛选能力，
            # 时间窗只能落在合同侧。人工路径保持原样（不传 created_after）。
            contracts = (
                list(self._build_missing_contract_queryset())
                if bot is None
                else list(
                    self._build_missing_contract_queryset(
                        created_after=bot.watch_since,
                        case_number_only=True,
                    )
                )
            )
            total_count = len(contracts)

            logger.info(
                "contract_oa_sync_started",
                extra={
                    "session_id": session_id,
                    "total_count": total_count,
                    "started_by": session.started_by_id,
                    "credential_id": credential.id,
                },
            )

            self._update_session(
                session,
                status=self._host.ContractOASyncStatus.RUNNING,
                total_count=total_count,
                processed_count=0,
                matched_count=0,
                multiple_count=0,
                not_found_count=0,
                error_count=0,
                progress_message="正在连接金诚同达OA",  # privacy-allow OA 对接名
                error_message="",
                started_at=session.started_at or self._host.timezone.now(),
                result_payload={"items": [], "summary": {}, "remaining_contracts": []},
            )

            if total_count == 0:
                logger.info("contract_oa_sync_no_contracts", extra={"session_id": session_id})
                self._update_session(
                    session,
                    status=self._host.ContractOASyncStatus.COMPLETED,
                    progress_message="没有需要同步的合同",
                    completed_at=self._host.timezone.now(),
                    result_payload={"items": [], "summary": {}, "remaining_contracts": []},
                )
                return

            from apps.oa_filing.services.oa_scripts.jtn.case_import import JtnCaseImportScript

            final_payload = asyncio.run(
                self._run_sync_inner(
                    session=session,
                    credential=credential,
                    contracts=contracts,
                    total_count=total_count,
                    bot=bot,
                )
            )

            self._update_session(
                session,
                status=self._host.ContractOASyncStatus.COMPLETED,
                completed_at=self._host.timezone.now(),
                progress_message="同步完成",
                result_payload=final_payload,
            )
        except Exception as exc:
            logger.exception("contract_oa_sync_failed", extra={"session_id": session_id})
            error_message = str(exc)
            sso_login_url = self._extract_sso_login_url(error_message)
            self._update_session(
                session,
                status=self._host.ContractOASyncStatus.FAILED,
                progress_message="同步失败",
                error_message=error_message,
                completed_at=self._host.timezone.now(),
                result_payload={
                    "items": [],
                    "summary": {},
                    "remaining_contracts": self.list_missing_oa_contracts(),
                    "sso_login_url": sso_login_url,
                },
            )

    async def _run_sync_inner(  # pragma: no cover
        self,
        *,
        session: ContractOASyncSession,
        credential: Any,
        contracts: list[Contract],
        total_count: int,
        bot: ContractOaBackfillBot | None = None,
    ) -> dict[str, Any]:
        """异步核心逻辑：初始化脚本、遍历合同、关闭资源。

        ``bot`` 非空表示这次跑的是机器人任务：唯一命中时**直接落库**（只填空），
        多命中 / 零命中 / 异常一律只记录候选——猜错一次就是把合同绑到别的案件上。
        """
        from apps.oa_filing.services.oa_scripts.jtn.case_import import JtnCaseImportScript

        script = JtnCaseImportScript(
            account=credential.account,
            password=credential.password,
        )
        ensure_name_search_ready = getattr(script, "ensure_name_search_ready", None)
        if callable(ensure_name_search_ready):
            await ensure_name_search_ready()

        items: list[dict[str, Any]] = []
        matched_count = 0
        multiple_count = 0
        not_found_count = 0
        error_count = 0
        # 机器人自动回填计数（人工路径恒为 0 且不进 summary）
        filled_count = 0
        remaining_contracts_payload = self._serialize_missing_contracts(contracts)

        try:
            for index, contract in enumerate(contracts, start=1):
                contract_name = str(contract.name or "").strip()
                status = "not_found"
                message = ""
                candidates_payload: list[dict[str, str]] = []

                try:
                    if not contract_name:
                        status = "error"
                        error_count += 1
                        message = "合同名称为空，无法查询"
                    else:
                        candidates = await self._search_candidates_with_fallback_keywords(
                            script=script,
                            contract_id=int(contract.id),
                            contract_name=contract_name,
                            limit=6,
                            user=getattr(session, "started_by", None),
                        )
                        candidates_payload = [
                            {
                                "case_no": str(candidate.case_no),
                                "case_name": str(candidate.case_name),
                                "keyid": str(candidate.keyid),
                                "detail_url": str(candidate.detail_url),
                            }
                            for candidate in candidates
                        ]

                        if len(candidates) == 1:
                            if bot is None:
                                status = "matched"
                                matched_count += 1
                                message = "已命中唯一候选，请人工确认后手动保存"
                            else:
                                # 计数与 status 一一对应：filled 归 filled_count，
                                # 只命中但没写库（合同已有案号）才归 matched_count。
                                filled, message = self._apply_bot_backfill(
                                    contract=contract,
                                    candidate=candidates[0],
                                )
                                if filled:
                                    status = "filled"
                                    filled_count += 1
                                else:
                                    status = "matched"
                                    matched_count += 1
                        elif len(candidates) > 1:
                            status = "multiple"
                            multiple_count += 1
                            message = "命中多个结果，请人工确认"
                        else:
                            status = "not_found"
                            not_found_count += 1
                            message = "未找到匹配的OA案件"
                except Exception as exc:
                    logger.exception("contract_oa_sync_item_failed", extra={"contract_id": contract.id})
                    status = "error"
                    error_count += 1
                    message = str(exc)

                item = {
                    "contract_id": int(contract.id),
                    "contract_name": str(contract.name or ""),
                    "status": status,
                    "message": message,
                    "candidates": candidates_payload,
                }
                items.append(item)

                logger.info(
                    "contract_oa_sync_progress",
                    extra={
                        "session_id": session.id,
                        "current": index,
                        "total": total_count,
                        "contract_id": int(contract.id),
                        "contract_name": str(contract.name or ""),
                        "status": status,
                        "candidates_count": len(candidates_payload),
                    },
                )

                self._update_session(
                    session,
                    processed_count=index,
                    matched_count=matched_count,
                    multiple_count=multiple_count,
                    not_found_count=not_found_count,
                    error_count=error_count,
                    progress_message=str(
                        "正在同步 (%(current)s/%(total)s): %(name)s"
                        % {
                            "current": index,
                            "total": total_count,
                            "name": contract_name or "-",
                        }
                    ),
                    result_payload={
                        "items": items,
                        "summary": _counts_summary(
                            matched_count=matched_count,
                            multiple_count=multiple_count,
                            not_found_count=not_found_count,
                            error_count=error_count,
                            filled_count=filled_count if bot is not None else None,
                        ),
                        "remaining_contracts": remaining_contracts_payload,
                    },
                )
        finally:
            await script.close()

        logger.info(
            "contract_oa_sync_completed",
            extra={
                "session_id": session.id,
                "total_count": total_count,
                "matched_count": matched_count,
                "multiple_count": multiple_count,
                "not_found_count": not_found_count,
                "error_count": error_count,
            },
        )

        return {
            "items": items,
            "summary": _counts_summary(
                matched_count=matched_count,
                multiple_count=multiple_count,
                not_found_count=not_found_count,
                error_count=error_count,
                filled_count=filled_count if bot is not None else None,
            ),
            "remaining_contracts": remaining_contracts_payload,
        }

    def _run_demo_sync(self, session: Any) -> None:  # pragma: no cover
        """演示库专用：逐条推进的模拟同步（说明见文件头 `DEMO_SYNC_*`）。"""
        status = self._host.ContractOASyncStatus
        contracts = list(self._build_missing_contract_queryset())[:DEMO_SYNC_MAX_CONTRACTS]
        total = len(contracts)
        self._update_session(
            session,
            status=status.RUNNING,
            total_count=total,
            processed_count=0,
            matched_count=0,
            multiple_count=0,
            not_found_count=0,
            error_count=0,
            progress_message="正在连接律所 OA（演示库模拟，未连真实 OA）",
            error_message="",
            started_at=self._host.timezone.now(),
            result_payload={"items": [], "summary": {}, "remaining_contracts": []},
        )
        filled = 0
        for idx, contract in enumerate(contracts, 1):
            time.sleep(DEMO_SYNC_STEP_SECONDS)
            if str(getattr(contract, "law_firm_oa_case_number", "") or ""):
                filled += 1
            self._update_session(
                session,
                processed_count=idx,
                progress_message=f"第 {idx}/{total} 条：{contract.name[:26]}",
            )
        self._update_session(
            session,
            status=status.COMPLETED,
            completed_at=self._host.timezone.now(),
            progress_message="同步完成（演示库模拟，未连真实 OA）",
            result_payload={
                "items": [],
                "summary": _counts_summary(
                    matched_count=total,
                    multiple_count=0,
                    not_found_count=0,
                    error_count=0,
                    filled_count=filled,
                ),
                "remaining_contracts": [],
            },
        )

    def _load_backfill_bot(self, *, bot_id: int) -> ContractOaBackfillBot | None:
        """取本次运行的机器人配置（``bot_id=0`` = 人工路径，返回 None）。

        模型类走函数内 import：本模块 globals 只保留被测试 patch 的那几个绑定位置
        （``Contract`` / ``ContractOASyncSession`` / ``timezone``），不新增业务名。
        """
        if not bot_id:
            return None
        try:
            parsed_id = int(bot_id)
        except (TypeError, ValueError):
            logger.warning("contract_oa_sync_backfill_bot_bad_id", extra={"bot_id": str(bot_id)})
            return None
        from apps.contracts.models import ContractOaBackfillBot

        bot = ContractOaBackfillBot.objects.filter(id=parsed_id).first()
        if bot is None:
            logger.warning("contract_oa_sync_backfill_bot_missing", extra={"bot_id": parsed_id})
        return bot

    def _apply_bot_backfill(self, *, contract: Contract, candidate: OAListCaseCandidate) -> tuple[bool, str]:
        """机器人路径的唯一落库点：只填空，返回（是否真的写入, 展示给律师的消息）。"""
        filled = self.backfill_contract_oa_fields(
            contract_id=int(contract.id),
            case_no=str(candidate.case_no or ""),
            oa_url=str(candidate.detail_url or ""),
            guid=str(candidate.keyid or ""),
        )
        if filled:
            return True, "已自动回填"
        return False, "合同已有案号，跳过（机器人只填空）"

    async def _search_candidates_with_fallback_keywords(
        self,
        *,
        script: JtnCaseImportScript,
        contract_id: int,
        contract_name: str,
        limit: int,
        user: Any | None = None,
    ) -> list[OAListCaseCandidate]:  # pragma: no cover
        keywords = self._build_name_search_keywords(contract_name=contract_name, contract_id=contract_id)
        if not keywords:
            return []

        effective_limit = max(1, int(limit))
        expanded_limit = max(effective_limit * 5, 30)

        _SEARCH_TIMEOUT = 60  # 单次搜索超时秒数

        for keyword in keywords:
            try:
                candidates = await asyncio.wait_for(
                    script.search_cases_by_name(contract_name=keyword, limit=effective_limit),
                    timeout=_SEARCH_TIMEOUT,
                )
            except TimeoutError:
                logger.warning("contract_oa_sync_search_timeout contract_id=%s keyword=%s", contract_id, keyword)
                continue
            filtered_candidates = self._filter_candidates_by_contract_name(
                contract_name=contract_name,
                candidates=candidates,
            )
            sample_case_names = [str(item.case_name) for item in candidates[:3]]
            logger.info(
                "contract_oa_sync_name_search_attempt contract_id=%s keyword=%s candidate_count=%s filtered_candidate_count=%s sample_case_names=%s",
                contract_id,
                keyword,
                len(candidates),
                len(filtered_candidates),
                sample_case_names,
            )
            if filtered_candidates:
                return filtered_candidates[:effective_limit]

            if len(candidates) >= effective_limit:
                try:
                    expanded_candidates = await asyncio.wait_for(
                        script.search_cases_by_name(contract_name=keyword, limit=expanded_limit),
                        timeout=_SEARCH_TIMEOUT,
                    )
                except TimeoutError:
                    logger.warning(
                        "contract_oa_sync_expanded_search_timeout contract_id=%s keyword=%s", contract_id, keyword
                    )
                    continue
                expanded_filtered_candidates = self._filter_candidates_by_contract_name(
                    contract_name=contract_name,
                    candidates=expanded_candidates,
                )
                expanded_sample_case_names = [str(item.case_name) for item in expanded_candidates[:3]]
                logger.info(
                    "contract_oa_sync_name_search_expanded_attempt contract_id=%s keyword=%s candidate_count=%s filtered_candidate_count=%s sample_case_names=%s",
                    contract_id,
                    keyword,
                    len(expanded_candidates),
                    len(expanded_filtered_candidates),
                    expanded_sample_case_names,
                )
                if expanded_filtered_candidates:
                    return expanded_filtered_candidates[:effective_limit]

        # B 路（case_import 按名称搜）在部分账号下恒返回 0 条（2026-11-30 实测绘长波凭证：
        # 按案号 20XXGZM0001 能唯一命中，按名称却 0 条；同一关键词走 case_guid 却返回 8 个 GUID）。
        # 所以 B 空手而归时走 A 路：名称 → GUID → 详情，把“OA 真的没有”和“搜索链路坏了”区分开。
        if user is not None and getattr(user, "pk", None):
            fallback = self._search_candidates_via_case_guid(
                keywords=keywords,
                user=user,
                contract_name=contract_name,
                limit=effective_limit,
            )
            if fallback:
                return fallback
        return []

    def _search_candidates_via_case_guid(
        self,
        *,
        keywords: list[str],
        user: Any,
        contract_name: str,
        limit: int,
    ) -> list[OAListCaseCandidate]:
        """A 路兜底：走 `case_guid` 那条实测可用的会话，按名称拿**带案号的候选**。

        为什么必须兜底：B 路（`case_import` 按名称搜）在实测绘长波账号下对任何关键词
        都返回 0 条；同一关键词走 `case_guid` 却返回 8 个候选（含案号 `20XXGZM0001`）。
        两条路只差「POST 到哪个 URL / 带哪些字段」，但足可让整台机器人静默躺平，
        所以 B 空手而归时必须再走一次 A，把「OA 真的没有」和「搜索链路坏了」分开。

        为什么不用详情页补案号：详情页「案件编号」「项目编号」两种标签都解析不出值
        （`OACaseData.case_no` 恒为空，2026-11-30 实测），而**搜索结果行里就带着案号**。
        """
        from apps.oa_filing.services.oa_scripts.jtn.case_import.models import OAListCaseCandidate
        from apps.oa_filing.services.script_executor_service import ScriptExecutorService

        executor = ScriptExecutorService()
        collected: list[OAListCaseCandidate] = []
        seen_keyids: set[str] = set()
        for keyword in keywords[:2]:
            try:
                candidates = executor.search_oa_case_candidates_by_name(keyword, user)
            except Exception:
                logger.exception("contract_oa_sync_guid_name_lookup_failed", extra={"keyword": keyword})
                continue
            for candidate in candidates:
                keyid = str(getattr(candidate, "keyid", "") or "").strip().lower()
                if not keyid or keyid in seen_keyids:
                    continue
                # 没案号的候选写不进合同（守卫会拒），直接丢，别占 limit
                if not str(getattr(candidate, "case_no", "") or "").strip():
                    continue
                seen_keyids.add(keyid)
                collected.append(candidate)
                if len(collected) >= limit:
                    break
            if len(collected) >= limit:
                break
        if not collected:
            return []
        logger.info(
            "contract_oa_sync_guid_fallback_hit",
            extra={"contract_name": contract_name, "candidates": len(collected)},
        )
        return self._filter_candidates_by_contract_name(contract_name=contract_name, candidates=collected)[:limit]
