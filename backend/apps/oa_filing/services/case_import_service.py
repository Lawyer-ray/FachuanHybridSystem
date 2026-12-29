"""案件导入服务。"""

from __future__ import annotations

import logging
import os
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from apps.contracts.models import Contract
from apps.core.models.enums import CaseType
from apps.oa_filing.models import CaseImportPhase, CaseImportSession, CaseImportStatus
from apps.oa_filing.services.oa_data_models import OACaseCustomerData, OACaseData, OACaseInfoData, OAConflictData

if TYPE_CHECKING:
    from apps.client.models import Client
    from apps.organization.models import AccountCredential

logger = logging.getLogger("apps.oa_filing.case_import_service")


def _log_progress_failure(future: Any) -> None:
    exc = future.exception()
    if exc is not None:
        logger.warning("案件导入进度更新失败: %r", exc)


# ── 模块级纯函数 ────────────────────────────────────────────


def map_oa_case_type_from_text(raw: str | None) -> str | None:
    """将 OA 案件类别/业务种类文本映射为系统合同类型编码。"""
    if not raw:
        return None

    compact = "".join(str(raw).strip().lower().split())
    if not compact:
        return None

    # OA 常见枚举编码
    code_mapping: dict[str, str] = {
        "01": CaseType.ADVISOR,
        "02": CaseType.SPECIAL,
        "03": CaseType.CIVIL,
        "04": CaseType.ADMINISTRATIVE,
        "05": CaseType.CRIMINAL,
        "06": CaseType.INTL,
    }
    if compact in code_mapping:
        return code_mapping[compact]

    keyword_rules: list[tuple[tuple[str, ...], str]] = [
        (("常年法律顾问", "常法顾问", "常法", "法律顾问", "顾问"), CaseType.ADVISOR),
        (("危害公共安全罪", "犯罪", "刑事", "罪"), CaseType.CRIMINAL),
        (("行政复议", "行政处罚", "行政"), CaseType.ADMINISTRATIVE),
        (("劳动人事争议仲裁", "劳动争议仲裁", "劳动仲裁", "劳仲"), CaseType.LABOR),
        (("国际仲裁", "商事仲裁", "仲裁案件", "仲裁"), CaseType.INTL),
        (
            (
                "专项法律服务",
                "专项服务",
                "专项",
                "税法",
                "税务筹划",
                "税务",
                "筹划",
                "合规",
                "尽职调查",
                "尽调",
            ),
            CaseType.SPECIAL,
        ),
        (("民商事", "民事", "合同", "纠纷", "执行"), CaseType.CIVIL),
    ]
    for keywords, mapped in keyword_rules:
        if any(keyword in compact for keyword in keywords):
            return mapped
    return None


def parse_date(date_str: str) -> Any:
    """解析日期字符串为 date 对象。"""
    from datetime import datetime

    if not date_str:
        return None

    date_str = date_str.strip().split(" ")[0]

    formats = [
        "%Y/%m/%d",
        "%Y-%m-%d",
        "%Y年%m月%d日",
        "%m/%d/%Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str.strip(), fmt).date()
        except ValueError:
            continue

    return None


def should_create_case_for_contract_type(contract_case_type: str | None) -> bool:
    """仅争议解决类型合同允许自动建案。"""
    dispute_resolution_case_types: set[str] = {
        CaseType.CIVIL,
        CaseType.CRIMINAL,
        CaseType.ADMINISTRATIVE,
        CaseType.LABOR,
        CaseType.INTL,
    }
    return bool(contract_case_type and contract_case_type in dispute_resolution_case_types)


# ============================================================
# 数据结构
# ============================================================
@dataclass
class CasePreviewResult:
    """案件预览结果。"""

    case_no: str
    status: str  # matched / unmatched / error
    existing_contract_id: int | None = None
    customer_names: list[str] | None = None
    error_message: str = ""


@dataclass
class CaseImportResult:
    """单条案件导入结果。"""

    case_no: str
    status: str  # created / updated / skipped / error
    contract_id: int | None = None
    message: str = ""
    customer_ids: list[int] | None = None
    conflict_warnings: list[str] | None = None


# ============================================================
# 服务类
# ============================================================
class CaseImportService:
    """案件导入服务。"""

    def __init__(self, session: CaseImportSession) -> None:
        self._session = session
        self._credential: AccountCredential | None = None

    @property
    def credential(self) -> AccountCredential:
        """获取OA凭证。"""
        if self._credential is None:
            credential = self._session.credential
            if credential is None:
                raise ValueError("案件导入会话缺少 OA 凭证")
            self._credential = credential
        return self._credential

    def parse_excel(self, file_path: str) -> list[str]:
        """解析Excel文件，提取案件编号列表。

        Args:
            file_path: Excel文件路径

        Returns:
            案件编号列表
        """
        import zipfile

        import pandas as pd

        from apps.core.exceptions import ValidationException

        max_file_bytes = 10 * 1024 * 1024
        max_rows = 5000
        if os.path.exists(file_path) and os.path.getsize(file_path) > max_file_bytes:
            raise ValidationException("Excel 文件过大，请拆分后重试", code="EXCEL_TOO_LARGE")

        # 直接读取"案件编号"列
        try:
            df = pd.read_excel(file_path, header=1)  # 第二行是表头
            case_col = df["案件编号"]
        except (KeyError, OSError, ValueError, zipfile.BadZipFile) as exc:
            raise ValidationException(
                f"Excel 解析失败（需包含「案件编号」列）: {exc}", code="EXCEL_PARSE_FAILED"
            ) from exc
        if len(case_col) > max_rows:
            raise ValidationException(f"Excel 行数超过上限 {max_rows}", code="EXCEL_TOO_MANY_ROWS")
        case_nos = case_col.dropna().tolist()
        case_nos = [str(c).strip() for c in case_nos if str(c).strip()]
        case_nos = list(dict.fromkeys(case_nos))

        logger.info("从Excel解析出 %d 个案件编号", len(case_nos))
        return case_nos

    def preview_cases(self, case_nos: list[str]) -> list[CasePreviewResult]:
        """预览案件，查找哪些已存在，哪些需要从OA导入。

        先一次性按案号批量查出合同并预取当事人/客户，避免逐个案号 N+1 查询。

        Args:
            case_nos: 案件编号列表

        Returns:
            预览结果列表
        """
        results: list[CasePreviewResult] = []
        contracts_by_no: dict[str, list[Contract]] = defaultdict(list)

        try:
            if case_nos:
                contracts = Contract.objects.filter(law_firm_oa_case_number__in=case_nos).prefetch_related(
                    "contract_parties__client"
                )
                for contract in contracts:
                    contracts_by_no[str(contract.law_firm_oa_case_number or "")].append(contract)
        except Exception as exc:
            logger.warning("预览案件批量查询异常: %s", exc)
            return [CasePreviewResult(case_no=case_no, status="error", error_message=str(exc)) for case_no in case_nos]

        for case_no in case_nos:
            try:
                existing_contracts = contracts_by_no.get(str(case_no), [])
                if existing_contracts:
                    # 已存在，获取客户名称
                    customer_names: list[str] = []
                    for contract in existing_contracts:
                        for cp in contract.contract_parties.all():
                            if cp.client:
                                customer_names.append(cp.client.name)

                    results.append(
                        CasePreviewResult(
                            case_no=case_no,
                            status="matched",
                            existing_contract_id=getattr(existing_contracts[0], "id", None),
                            customer_names=list(set(customer_names)),
                        )
                    )
                else:
                    # 需要从OA导入
                    results.append(
                        CasePreviewResult(
                            case_no=case_no,
                            status="unmatched",
                        )
                    )

            except (TypeError, ValueError, AttributeError) as exc:
                logger.warning("预览案件异常 %s: %s", case_no, exc)
                results.append(
                    CasePreviewResult(
                        case_no=case_no,
                        status="error",
                        error_message=str(exc),
                    )
                )

        return results

    def run_import(  # pragma: no cover
        self,
        case_nos: list[str],
        *,
        matched_case_nos: list[str] | None = None,
        headless: bool = True,
    ) -> list[CaseImportResult]:
        """执行导入流程。

        Args:
            case_nos: 要导入的案件编号列表
            matched_case_nos: 已匹配的案件编号列表（只更新不新建）
            headless: 是否无头模式运行Playwright

        Returns:
            导入结果列表
        """
        import django

        logger.info(
            "开始导入案件，session_id=%d case_nos=%d headless=%s",
            self._session.id,
            len(case_nos),
            headless,
        )

        # 先关闭所有数据库连接，因为 Playwright 会创建 asyncio 事件循环
        django.db.connections.close_all()

        results: list[CaseImportResult] = []
        matched_set = set(matched_case_nos) if matched_case_nos else set()

        try:
            started_at = self._session.started_at or timezone.now()
            self._update_session(
                status=CaseImportStatus.IN_PROGRESS,
                phase=CaseImportPhase.DISCOVERING,
                started_at=started_at,
                total_count=len(case_nos),
                progress_message="正在连接OA系统",
            )

            # 通过适配器获取 OA 数据
            from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME, create_adapter

            site_name = self.credential.site_name if self.credential else DEFAULT_SITE_NAME
            adapter = create_adapter(
                site_name,
                str(self.credential.account),
                str(self.credential.password),
            )

            # 先批量抓取OA数据，退出Playwright上下文后再执行数据库写入，
            # 避免在Playwright运行上下文中触发Django同步ORM限制。
            oa_results = self._fetch_oa_results(case_nos=case_nos, adapter=adapter, headless=headless)

            # 批量处理案件
            total = len(case_nos)
            success_count = 0
            skip_count = 0
            error_count = 0

            for index, (case_no, oa_data) in enumerate(oa_results, start=1):
                self._update_session(
                    phase=CaseImportPhase.IMPORTING,
                    progress_message=f"正在导入案件 ({index}/{total}): {case_no}",
                )

                result = self._import_single_case_data(
                    case_no=case_no,
                    oa_data=oa_data,
                    should_exist=case_no in matched_set,
                )
                results.append(result)

                if result.status in ("created", "updated"):
                    success_count += 1
                elif result.status == "skipped":
                    skip_count += 1
                else:
                    error_count += 1

                # 每处理10条记录刷新一次会话
                if index % 10 == 0:
                    self._update_session(
                        success_count=success_count,
                        skip_count=skip_count,
                        error_count=error_count,
                    )

                logger.info("[%d/%d] 导入案件 %s: status=%s", index, total, case_no, result.status)

            # 更新最终状态
            self._update_session(
                success_count=success_count,
                skip_count=skip_count,
                error_count=error_count,
                status=CaseImportStatus.COMPLETED,
                phase=CaseImportPhase.COMPLETED,
                completed_at=timezone.now(),
                progress_message="导入完成",
                result_data={
                    "results": [
                        {
                            "case_no": r.case_no,
                            "status": r.status,
                            "contract_id": r.contract_id,
                            "message": r.message,
                        }
                        for r in results
                    ]
                },
            )

            logger.info(
                "案件导入完成，total=%d, success=%d, skipped=%d, error=%d",
                total,
                success_count,
                skip_count,
                error_count,
            )
            return results

        except Exception as exc:
            logger.exception("案件导入失败: %s", exc)
            self._update_session(
                status=CaseImportStatus.FAILED,
                phase=CaseImportPhase.FAILED,
                error_message=str(exc),
                completed_at=timezone.now(),
                progress_message="导入失败",
            )
            raise

    def _handle_script_progress(self, payload: dict[str, Any]) -> None:  # pragma: no cover
        """处理Playwright脚本的进度回调。"""
        event = str(payload.get("event") or "")
        message = str(payload.get("message") or "").strip()

        if event == "searching":
            case_no = str(payload.get("case_no", ""))
            self._update_session(
                phase=CaseImportPhase.DISCOVERING,
                progress_message=f"正在搜索案件 {case_no}",
            )

    def _resolve_search_workers(self, total_cases: int) -> int:  # pragma: no cover
        """解析OA查询并发数。"""
        if total_cases <= 1:
            return 1
        raw = os.environ.get("OA_CASE_IMPORT_SEARCH_WORKERS", "4")
        try:
            configured = int(raw)
        except ValueError:
            logger.warning("OA_CASE_IMPORT_SEARCH_WORKERS 非法值: %s，回退为 4", raw)
            configured = 4
        return max(1, min(configured, total_cases))

    def _fetch_oa_results(  # pragma: no cover
        self,
        *,
        case_nos: list[str],
        adapter: Any,
        headless: bool = True,
    ) -> list[tuple[str, OACaseData | None]]:
        """抓取OA案件数据（通过适配器）。"""
        import asyncio
        from concurrent.futures import ThreadPoolExecutor

        import django

        workers = self._resolve_search_workers(len(case_nos))
        if workers > 1:
            self._update_session(
                phase=CaseImportPhase.DISCOVERING,
                progress_message=f"正在并发抓取OA案件信息（HTTP {workers}路，Playwright兜底）",
            )

        # 进度回调在 asyncio.run 的事件循环内被同步调用；回调里的同步 ORM
        # （QuerySet.update）在运行中事件循环会抛 SynchronousOnlyOperation。
        # 用单线程 worker 串行落库：回调只入队，不阻塞事件循环也不直接碰 ORM。
        progress_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="case-import-progress")

        def _queue_progress(payload: dict[str, Any]) -> None:
            future = progress_executor.submit(self._handle_script_progress, payload)
            future.add_done_callback(_log_progress_failure)

        async def _collect() -> list[tuple[str, OACaseData | None]]:
            results: list[tuple[str, OACaseData | None]] = []
            async for case_no, oa_data in adapter.search_cases(
                case_nos,
                self._session.credential,
                workers=workers,
                headless=headless,
                progress_callback=_queue_progress,
            ):
                results.append((case_no, oa_data))
            return results

        try:
            return asyncio.run(_collect())
        finally:
            progress_executor.submit(django.db.connections.close_all)
            progress_executor.shutdown(wait=True)

    def _update_session(self, **fields: Any) -> None:  # pragma: no cover
        """更新会话状态。"""
        if not fields:
            return
        fields["updated_at"] = timezone.now()
        CaseImportSession.objects.filter(pk=self._session.pk).update(**fields)
        for key, value in fields.items():
            if key != "updated_at":
                setattr(self._session, key, value)

    def _import_single_case_data(
        self,
        case_no: str,
        oa_data: OACaseData | None,
        should_exist: bool = False,
    ) -> CaseImportResult:
        """导入单条案件数据（已获取 OA 数据）。"""
        try:
            if not oa_data:
                return CaseImportResult(
                    case_no=case_no,
                    status="error",
                    message="在OA系统中未找到该案件或提取失败",
                )

            # 检查利益冲突
            conflict_warnings = self._check_conflicts(oa_data.conflicts)

            # 创建/更新案件和合同
            contract_id = self._create_or_update_case(oa_data)

            if contract_id:
                return CaseImportResult(
                    case_no=case_no,
                    status="created" if not should_exist else "updated",
                    contract_id=contract_id,
                    message="导入成功",
                    conflict_warnings=conflict_warnings,
                )
            else:
                return CaseImportResult(
                    case_no=case_no,
                    status="error",
                    message="创建/更新合同失败",
                    conflict_warnings=conflict_warnings,
                )

        except Exception as exc:
            logger.warning("导入案件异常 %s: %s", case_no, exc)
            return CaseImportResult(
                case_no=case_no,
                status="error",
                message=str(exc),
            )

    def _check_conflicts(self, conflicts: list[OAConflictData]) -> list[str]:
        """检查利益冲突：委托方及关联方属于我方阵营，不产生冲突警告。"""
        warnings: list[str] = []
        for conflict in conflicts:
            category = getattr(conflict, "category", None)
            if isinstance(category, str) and "委托方" in category:
                continue
            conflict_type = getattr(conflict, "conflict_type", None)
            suffix = f"（{conflict_type.strip()}）" if isinstance(conflict_type, str) and conflict_type.strip() else ""
            warnings.append(f"利益冲突: {conflict.name}{suffix}")
        return warnings

    def _should_create_case_for_contract_type(self, contract_case_type: str | None) -> bool:
        return should_create_case_for_contract_type(contract_case_type)

    def _map_oa_case_type(self, oa_case_category: str | None, oa_case_type: str | None) -> str | None:
        """将 OA 案件类别/业务种类映射为系统合同类型（案件类别优先，劳动仲裁特判）。"""
        category_mapped = self._map_oa_case_type_from_text(oa_case_category)
        if oa_case_category and not category_mapped:
            logger.warning("未识别OA案件类别，继续尝试兜底字段: value=%s", oa_case_category)

        business_mapped = self._map_oa_case_type_from_text(oa_case_type)
        if oa_case_type and not business_mapped:
            logger.warning("未识别OA业务种类: value=%s", oa_case_type)

        # OA"案件类别"里的"仲裁案件"较泛化；若业务种类明确为劳动仲裁，则优先落劳动仲裁。
        if category_mapped == CaseType.INTL and business_mapped == CaseType.LABOR:
            result: str | None = CaseType.LABOR
            return result

        return category_mapped or business_mapped

    def _map_oa_case_type_from_text(self, raw: str | None) -> str | None:
        return map_oa_case_type_from_text(raw)

    def _assign_lawyer(self, contract: Contract, lawyer_name: str, is_primary: bool = False) -> None:
        """为合同指派律师。

        Args:
            contract: 合同实例
            lawyer_name: 律师姓名
            is_primary: 是否主办律师
        """
        from apps.contracts.models import ContractAssignment
        from apps.organization.models import Lawyer

        if not lawyer_name:
            return

        law_firm_id = getattr(getattr(self._session, "lawyer", None), "law_firm_id", None)
        scope: dict[str, Any] = {"law_firm_id": law_firm_id} if isinstance(law_firm_id, int) else {}
        try:
            # 按姓名查找律师（可确定所属律所时收敛到本所）
            lawyer = Lawyer.objects.filter(real_name=lawyer_name, **scope).first()
            if not lawyer:
                # 尝试按用户名查找
                lawyer = Lawyer.objects.filter(username=lawyer_name, **scope).first()

            if lawyer:
                assignment, created = ContractAssignment.objects.get_or_create(
                    contract=contract,
                    lawyer=lawyer,
                    defaults={"is_primary": is_primary},
                )
                if is_primary and not created and not assignment.is_primary:
                    assignment.is_primary = True
                    assignment.save(update_fields=["is_primary"])
                logger.info("为合同 %d 指派律师 %s (主办: %s)", contract.id, lawyer_name, is_primary)
            else:
                logger.warning("未找到律师: %s", lawyer_name)
        except Exception as exc:
            logger.warning("指派律师异常 %s: %s", lawyer_name, exc, exc_info=True)

    def _create_or_update_case(self, oa_data: OACaseData) -> int | None:  # pragma: no cover
        """创建或更新案件和合同。"""
        from apps.cases.models import Case
        from apps.client.models import Client
        from apps.contracts.models import ContractAssignment, ContractParty
        from apps.organization.models import Lawyer

        with transaction.atomic():
            # 1. 查找或创建客户
            customer_ids: list[int] = []
            for customer_data in oa_data.customers:
                # 独立 savepoint：客户写入失败不污染外层事务，也不静默丢客户。
                with transaction.atomic():
                    client = self._get_or_create_client(customer_data)
                if not client:
                    raise RuntimeError(f"客户创建/获取失败: {customer_data.name}")
                customer_ids.append(client.id)

            # 2. 获取案件信息
            case_info = oa_data.case_info
            case_name = case_info.case_name if case_info else None
            case_stage = case_info.case_stage if case_info else None
            mapped_case_type = self._map_oa_case_type(
                case_info.case_category if case_info else None,
                case_info.case_type if case_info else None,
            )
            resolved_case_type = mapped_case_type or CaseType.CIVIL

            # 构建OA详情页URL（通过适配器）
            from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME
            from apps.oa_filing.services.oa_firm_registry import create_adapter as _create_adapter

            _site = self.credential.site_name if self.credential else DEFAULT_SITE_NAME
            _adapter = _create_adapter(_site, str(self.credential.account), str(self.credential.password))
            oa_detail_url = _adapter.build_case_detail_url(oa_data)

            # 3. 查找或创建合同（先创建Contract，因为它不依赖Case）
            existing_contract = Contract.objects.filter(law_firm_oa_case_number=oa_data.case_no).order_by("id").first()

            if existing_contract:
                # 更新现有合同（只写本次改动字段，避免并发修改被整体覆盖）
                update_fields = ["law_firm_oa_url", "updated_at"]
                if case_info:
                    if case_info.acceptance_date:
                        existing_contract.start_date = _parse_date(case_info.acceptance_date)
                        update_fields.append("start_date")
                    if case_info.responsible_lawyer:
                        # 更新主办律师
                        with transaction.atomic():
                            self._assign_lawyer(existing_contract, case_info.responsible_lawyer, is_primary=True)
                if mapped_case_type and existing_contract.case_type != mapped_case_type:
                    existing_contract.case_type = mapped_case_type
                    update_fields.append("case_type")
                existing_contract.law_firm_oa_url = oa_detail_url
                existing_contract.save(update_fields=update_fields)
                contract = existing_contract
            else:
                # 创建新合同
                contract = Contract.objects.create(
                    case_type=resolved_case_type,
                    law_firm_oa_case_number=oa_data.case_no,
                    law_firm_oa_url=oa_detail_url,
                    name=case_name or f"OA案件 {oa_data.case_no}",
                    start_date=_parse_date(case_info.acceptance_date)
                    if case_info and case_info.acceptance_date
                    else None,
                )
                # 添加主办律师
                if case_info and case_info.responsible_lawyer:
                    with transaction.atomic():
                        self._assign_lawyer(contract, case_info.responsible_lawyer, is_primary=True)

            # 4. 按合同类型决定是否自动建案（Case.contract 指向 Contract）
            case = Case.objects.filter(contract=contract).first()
            if self._should_create_case_for_contract_type(contract.case_type):
                if not case:
                    case = Case.objects.create(
                        contract=contract,
                        name=case_name or f"OA案件 {oa_data.case_no}",
                        current_stage=case_stage or "一审",
                    )
            else:
                if case:
                    logger.info(
                        "合同类型不允许自动建案，保留已有案件: contract_id=%d case_id=%d case_type=%s",
                        contract.id,
                        case.id,
                        contract.case_type,
                    )
                else:
                    logger.info(
                        "合同类型不允许自动建案，跳过创建案件: contract_id=%d case_type=%s",
                        contract.id,
                        contract.case_type,
                    )

            # 5. 创建客户-合同关联
            for customer_id in customer_ids:
                client = Client.objects.get(pk=customer_id)
                # 创建 ContractParty（关联客户和合同）
                party, _ = ContractParty.objects.get_or_create(
                    contract=contract,
                    client=client,
                    defaults={"role": "PRINCIPAL"},  # 默认委托人的身份
                )

            # 6. 处理利益冲突当事人（按 OA 类别区分我方/对方阵营）
            for conflict in oa_data.conflicts:
                conflict_name = str(conflict.name or "").strip()
                if not conflict_name:
                    continue
                category = getattr(conflict, "category", None)
                is_our_side = isinstance(category, str) and "委托方" in category
                role = "PRINCIPAL" if is_our_side else "OPPOSING"
                # 尝试查找已存在的当事人
                existing_party = ContractParty.objects.filter(contract=contract, client__name=conflict_name).first()
                if not existing_party:
                    # 先尝试获取或创建这个冲突方作为Client
                    conflict_client = Client.objects.filter(name=conflict_name).order_by("id").first()
                    if not conflict_client:
                        customer_type = str(getattr(conflict, "customer_type", "") or "").lower()
                        conflict_client = Client.objects.create(
                            name=conflict_name,
                            client_type="legal" if customer_type == "legal" else "natural",
                            is_our_client=is_our_side,
                            id_number=str(getattr(conflict, "id_number", "") or "") or None,
                            phone=str(getattr(conflict, "phone", "") or ""),
                        )
                    ContractParty.objects.get_or_create(
                        contract=contract,
                        client=conflict_client,
                        defaults={"role": role},
                    )

            if case:
                logger.info("创建/更新合同成功: contract_id=%d case_id=%d", contract.id, case.id)
            else:
                logger.info(
                    "创建/更新合同成功: contract_id=%d（未创建案件）case_type=%s",
                    contract.id,
                    contract.case_type,
                )
            result_id: int | None = contract.id
            return result_id

    def _get_or_create_client(self, customer_data: OACaseCustomerData) -> Client | None:  # pragma: no cover
        """获取或创建客户。"""
        from apps.client.models import Client

        try:
            # 按名称查找（有证件号时一并匹配，避免同名不同主体被误合并）
            lookup: dict[str, Any] = {"name": customer_data.name}
            if customer_data.id_number:
                lookup["id_number"] = customer_data.id_number
            client = Client.objects.filter(**lookup).first()
            if client:
                # 只补空字段并限定 update_fields，避免覆盖并发修改
                update_fields: list[str] = []
                if not client.phone and customer_data.phone:
                    client.phone = customer_data.phone
                    update_fields.append("phone")
                if not client.address and customer_data.address:
                    client.address = customer_data.address
                    update_fields.append("address")
                if not client.id_number and customer_data.id_number:
                    client.id_number = customer_data.id_number
                    update_fields.append("id_number")
                if update_fields:
                    client.save(update_fields=[*update_fields, "updated_at"])
                return client

            # 创建新客户
            return Client.objects.create(
                name=customer_data.name,
                client_type="legal" if customer_data.customer_type == "legal" else "natural",
                phone=customer_data.phone or "",
                address=customer_data.address or "",
                id_number=customer_data.id_number or "",
                legal_representative=customer_data.legal_representative or "",
                is_our_client=True,  # OA客户都是我方当事人
            )

        except Exception as exc:
            logger.warning("创建/更新客户异常 %s: %s", customer_data.name, exc, exc_info=True)
            return None


# ↓↓ 由 CaseImportService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _parse_date(date_str: str) -> Any:
    return parse_date(date_str)
