"""金诚同达 OA 立案脚本 —— HTTP 立案全流程。"""

from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
from lxml import html as lxml_html

from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_httpx

from .constants import (
    _DEFAULT_HTTP_TIMEOUT,
    _FILING_URL,
    _HTTP_HEADERS,
    _LEGALUP_UPLOAD_PARAMS,
    _LEGALUP_UPLOAD_URL,
    _PROJECT_HANDLER_BASE,
)
from .filing_models import CaseInfo, ClientInfo, ConflictPartyInfo, ContractInfo, FilingFormState, ResolvedCustomer
from .submit_result import extract_alert_message, is_submit_success_text

logger = logging.getLogger("apps.oa_filing.jtn")


# ── 模块级纯函数 ────────────────────────────────────────────


def project_field_name(field: str) -> str:
    """构建 OA 立案表单字段名。"""
    return f"ctl00$ctl00$mainContentPlaceHolder$projmainPlaceHolder$project_{field}"


def handler_url(method: str) -> str:
    """构建 OA Handler 接口 URL。"""
    return f"{_PROJECT_HANDLER_BASE}/{method}"


def legalup_upload_url() -> str:
    """构建合同附件上传 URL（legalup webuploader 端点）。"""
    params = "&".join(f"{key}={value}" for key, value in _LEGALUP_UPLOAD_PARAMS.items())
    return f"{_LEGALUP_UPLOAD_URL}?{params}"


def parse_legalup_response(response_text: str, *, filename: str) -> dict[str, str]:
    """解析 LegalUp.ashx 上传响应，返回 {"original": ..., "url": ...}。

    失败（非 JSON / state != SUCCESS / 缺 url）抛 RuntimeError。
    """
    try:
        data = json.loads(response_text.strip().lstrip("﻿"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"合同附件上传响应非 JSON: {response_text[:120]}") from exc
    if not isinstance(data, dict) or str(data.get("state")) != "SUCCESS" or not str(data.get("url") or ""):
        state = data.get("state") if isinstance(data, dict) else "非对象"
        raise RuntimeError(f"合同附件上传失败（{filename}）: state={state}")
    original = str(data.get("original") or "").strip() or filename
    return {"original": original, "url": str(data.get("url")).strip()}


def apply_attachment_payload(payload: dict[str, str], uploads: list[dict[str, str]]) -> None:
    """把上传结果以 filenamecontract_/fileurlcontract_ 隐藏域对注入表单 payload。

    guid 为客户端随机串（页面 JS 同款语义），服务端只按字段前缀收集。
    """
    for upload in uploads:
        gid = uuid.uuid4().hex
        payload[f"filenamecontract_{gid}"] = upload["original"]
        payload[f"fileurlcontract_{gid}"] = upload["url"]


def parse_json_object(response_text: str) -> dict[str, Any]:
    """解析 OA 接口返回的 JSON 对象。"""
    text = response_text.strip().lstrip("﻿")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise RuntimeError("OA 接口返回格式异常")
    return data


def normalize_text(value: Any) -> str:
    """规范化文本（去空白、统一空格）。"""
    text = str(value or "")
    text = text.replace("\r", "\n").replace("\xa0", " ").replace("　", " ")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    return text.strip()


# 兼容旧引用：类静态薄包装已移除，语义同 normalize_text
_normalize_text = normalize_text


class HttpFilingMixin:  # pragma: no cover
    """HTTP 立案主链路 mixin。"""

    _account: str
    _password: str

    # ------------------------------------------------------------------
    # 公共入口
    # ------------------------------------------------------------------

    async def _run_via_http(  # pragma: no cover
        self: Any,
        *,
        clients: list[ClientInfo],
        case_info: CaseInfo | None,
        conflict_parties: list[ConflictPartyInfo] | None,
        contract_info: ContractInfo | None,
    ) -> None:
        """HTTP 主链路：直接提交立案草稿。"""
        if not clients:
            raise RuntimeError("HTTP 立案缺少委托方")

        async with httpx.AsyncClient(
            headers=_HTTP_HEADERS,
            follow_redirects=True,
            timeout=_DEFAULT_HTTP_TIMEOUT,
            trust_env=False,
        ) as client:
            login_response = await self._http_login(client)
            if login_response is not None:
                form_state = self._extract_filing_form_state(
                    html_text=login_response.text, base_url=str(login_response.url)
                )
            else:
                form_state = await self._load_filing_form_state(client)
            payload = dict(form_state.payload)

            resolved_customers = await self._resolve_customers_via_http(client=client, clients=clients)
            self._apply_client_payload(payload=payload, customers=resolved_customers)

            if case_info is not None:
                self._apply_case_info_payload(payload=payload, case_info=case_info, form_state=form_state)
            if conflict_parties is not None:
                self._apply_conflict_payload(payload=payload, parties=conflict_parties)
            if contract_info is not None:
                self._apply_contract_payload(payload=payload, contract_info=contract_info)
                if contract_info.attachment_paths:
                    uploads = await self._upload_contract_files_http(
                        client=client, attachment_paths=contract_info.attachment_paths
                    )
                    _apply_attachment_payload(payload=payload, uploads=uploads)

            await self._submit_filing_form_http(client=client, action_url=form_state.action_url, payload=payload)

    # ------------------------------------------------------------------
    # 登录
    # ------------------------------------------------------------------

    async def _http_login(self: Any, client: httpx.AsyncClient) -> httpx.Response | None:  # pragma: no cover
        """HTTP 登录：缓存可用直接用；失效先纯 HTTP 无感自愈，仍失败才回落 SSO 扫码。

        验活拿到的 `_FILING_URL` 响应直接返回给调用方复用，避免再白打一次整页 GET；
        仅 SSO 扫码后没有可复用响应时返回 None（由调用方补一次表单页 GET）。
        """
        cached = self._auth.load_cookies()
        if cached is not None:
            inject_to_httpx(client, cached)
            probe = await client.get(_FILING_URL)
            if "login" not in str(probe.url).lower() and "aspnetForm" in probe.text:
                logger.info("HTTP 登录成功（使用缓存 cookies）")
                return probe
            logger.info("缓存 cookies 已失效，尝试纯 HTTP 会话自愈")
            client.cookies.clear()
        else:
            logger.info("无缓存 cookies，尝试纯 HTTP 会话自愈")

        healed: httpx.Response | None = await self._try_headless_session_self_heal(client)
        if healed is not None:
            logger.info("HTTP 登录成功（飞连一键登录/账密自愈）")
            return healed

        # 无感自愈失败：走 SSO 扫码 + 凭证登录
        logger.info("SSO 登录 OA（需要扫码）")
        client.cookies.clear()
        await self._auth.sso_login()
        new_cookies = self._auth.load_cookies()
        if new_cookies is None:
            raise RuntimeError("SSO 登录后未获取到 cookies")
        inject_to_httpx(client, new_cookies)
        logger.info("HTTP 登录成功（SSO 扫码完成）")
        return None

    async def _try_headless_session_self_heal(self: Any, client: httpx.AsyncClient) -> httpx.Response | None:
        """在同一个 client 内跑 session_manager 三层自愈；失败返回 None 交调用方回落扫码。"""
        from ..session_manager import JtnSessionManager

        manager = JtnSessionManager(
            self._auth,
            account=getattr(self, "_account", ""),
            password=getattr(self, "_password", ""),
        )

        def _ready(resp: httpx.Response) -> bool:
            return "login" not in str(resp.url).lower() and "aspnetForm" in str(resp.text)

        try:
            return await manager.ensure_client_session(client, probe_url=_FILING_URL, is_ready=_ready)
        except (httpx.HTTPError, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.info("OA 纯 HTTP 会话自愈失败，准备回落 SSO 扫码: %s", exc)
            return None

    # ------------------------------------------------------------------
    # 表单加载 / 解析
    # ------------------------------------------------------------------

    async def _load_filing_form_state(self: Any, client: httpx.AsyncClient) -> FilingFormState:
        response = await client.get(_FILING_URL)
        response.raise_for_status()
        return self._extract_filing_form_state(html_text=response.text, base_url=str(response.url))  # type: ignore[no-any-return]

    def _extract_filing_form_state(self: Any, *, html_text: str, base_url: str) -> FilingFormState:
        root = lxml_html.fromstring(html_text)
        forms = root.xpath('//form[@id="aspnetForm"]')
        if not forms:
            raise RuntimeError("立案页面缺少 aspnetForm，无法执行 HTTP 立案")
        form = forms[0]

        action_attr = form.get("action") or _FILING_URL
        action_url = urljoin(base_url, action_attr)
        payload: dict[str, str] = {}

        for input_node in form.xpath(".//input[@name]"):
            name = str(input_node.get("name") or "").strip()
            if not name:
                continue
            input_type = str(input_node.get("type") or "text").strip().lower()
            if input_type in {"submit", "button", "image", "file", "reset"}:
                continue
            if input_type in {"checkbox", "radio"} and input_node.get("checked") is None:
                continue
            payload[name] = str(input_node.get("value") or "")

        for select_node in form.xpath(".//select[@name]"):
            name = str(select_node.get("name") or "").strip()
            if not name:
                continue
            selected = select_node.xpath("./option[@selected]")
            option = selected[0] if selected else (select_node.xpath("./option") or [None])[0]
            if option is None:
                payload[name] = ""
            else:
                option_value = option.get("value")
                payload[name] = str(option_value) if option_value is not None else ""

        for textarea_node in form.xpath(".//textarea[@name]"):
            name = str(textarea_node.get("name") or "").strip()
            if not name:
                continue
            payload[name] = normalize_text("".join(textarea_node.itertext()))

        return FilingFormState(action_url=action_url, payload=payload, html_text=html_text)

    # ------------------------------------------------------------------
    # 客户解析
    # ------------------------------------------------------------------

    async def _resolve_customers_via_http(
        self: Any, *, client: httpx.AsyncClient, clients: list[ClientInfo]
    ) -> list[ResolvedCustomer]:  # pragma: no cover
        resolved: list[ResolvedCustomer] = []
        for client_info in clients:
            customer = await self._search_customer_http(client=client, client_info=client_info)
            if customer is None:
                raise RuntimeError(f"OA 系统中未找到客户「{client_info.name}」，HTTP 无法创建新客户")
            resolved.append(customer)
        return resolved

    async def _search_customer_http(
        self: Any, *, client: httpx.AsyncClient, client_info: ClientInfo
    ) -> ResolvedCustomer | None:
        customer_type = "B" if client_info.client_type == "natural" else "A"
        response = await client.post(
            _handler_url("CustSeachGetList"),
            data={
                "customerType": customer_type,
                "cusName": client_info.name,
                "cusidentity": client_info.id_number or "",
            },
        )
        response.raise_for_status()
        payload = _parse_json_object(response.text)
        rows = payload.get("data") if isinstance(payload, dict) else []
        if not isinstance(rows, list) or not rows:
            return None

        exact_name = normalize_text(client_info.name)
        candidates = [row for row in rows if normalize_text(str(row.get("customer_name") or "")) == exact_name]
        if not candidates:
            logger.info("HTTP 客户搜索结果中无精确同名客户: %s", client_info.name)
            return None

        exact_id = normalize_text(client_info.id_number).upper() if client_info.client_type == "natural" else ""
        if exact_id:
            candidates = [
                row
                for row in candidates
                if normalize_text(str(row.get("customer_personcard") or "")).upper() == exact_id
            ]
            if not candidates:
                logger.info("HTTP 客户搜索结果中同名客户身份证号均不匹配: %s", client_info.name)
                return None

        if len(candidates) > 1:
            raise RuntimeError(
                f"OA 系统中名称为「{client_info.name}」的客户有 {len(candidates)} 条，无法确定委托方，请人工核对后再立案"
            )

        first = candidates[0]
        customer_id = str(first.get("customer_id") or "").strip()
        customer_name = str(first.get("customer_name") or "").strip()
        if not customer_id or not customer_name:
            return None
        return ResolvedCustomer(customer_id=customer_id, customer_name=customer_name)

    # ------------------------------------------------------------------
    # Payload 组装
    # ------------------------------------------------------------------

    def _apply_client_payload(self: Any, *, payload: dict[str, str], customers: list[ResolvedCustomer]) -> None:
        """写入委托方行，并同步写入对应行的「客户本案联系人」隐藏字段。

        OA 页的 pro_pl_*（客户本案联系人）在服务端 HTML 里只存在于 layui 模板
        （id="tempLinker"），仅当用户点「添加」才渲染为真实 input，因此
        _fetch_form_state 抓取 payload 时**永远拿不到** pro_pl_name_*——旧代码
        的 `for field_name in payload if "pro_pl_name" in field_name` 循环因此
        一条也匹配不上，联系人始终为空（2026-10-20 合同 386 立案复现）。
        此处按客户行 gid 主动生成同名键；具体值由 _apply_case_info_payload 统一回填。
        """
        if not customers:
            return
        for customer in customers:
            gid = uuid.uuid4().hex
            payload[f"pro_customer_istemp_{gid}"] = customer.istemp
            payload[f"pro_customer_id_{gid}"] = customer.customer_id
            payload[f"pro_customer_name_{gid}"] = customer.customer_name
            # 与客户行同 gid，服务端按 gid 关联联系人到委托方
            payload[f"pro_pl_name_{gid}"] = ""
            payload[f"pro_pl_phone_{gid}"] = ""

        payload["project_cus_id"] = customers[0].customer_id
        payload["project_cus_name"] = customers[0].customer_name

    def _apply_case_info_payload(
        self: Any,
        *,
        payload: dict[str, str],
        case_info: CaseInfo,
        form_state: FilingFormState,
    ) -> None:
        manager_field = _project_field_name("manager_id")
        if case_info.manager_id:
            payload[manager_field] = case_info.manager_id
        elif case_info.manager_name:
            manager_value = self._resolve_manager_id_from_form(
                html_text=form_state.html_text,
                manager_name=case_info.manager_name,
            )
            if manager_value:
                payload[manager_field] = manager_value

        payload[_project_field_name("category_id")] = case_info.category
        if case_info.stage:
            payload[_project_field_name("stage_id")] = case_info.stage
            payload[_project_field_name("which_side")] = case_info.which_side

        if case_info.kindtype:
            payload[_project_field_name("kindtype_id")] = case_info.kindtype
        if case_info.kindtype_sed:
            payload[_project_field_name("kindtypeSed_id")] = case_info.kindtype_sed
        payload[_project_field_name("kindtypeThr_id")] = case_info.kindtype_thr or ""

        payload[_project_field_name("resource_id")] = case_info.resource
        payload[_project_field_name("language_id")] = case_info.language
        payload[_project_field_name("is_foreign")] = case_info.is_foreign
        payload[_project_field_name("is_help")] = case_info.is_help
        payload[_project_field_name("is_publicgood")] = case_info.is_publicgood
        payload[_project_field_name("is_factory")] = case_info.is_factory
        payload[_project_field_name("is_secret")] = case_info.is_secret
        # 是否加急 / 理由：旧实现硬编码在本文件里（2026-11-23 审计 P08-02 删过一次），
        # 2026-11-30 产品确认恢复「默认加急」但改成显式字段：值由 adapter 从
        # SystemConfig 读入 CaseInfo，不加急时理由强制留空。
        is_emergency = case_info.is_emergency or "0"
        payload[_project_field_name("is_emergency")] = is_emergency
        payload[_project_field_name("urgentmemo")] = case_info.urgentmemo if is_emergency == "1" else ""
        payload[_project_field_name("isunion")] = case_info.isunion
        payload[_project_field_name("isforeigncoop")] = case_info.isforeigncoop
        # 特殊案件：OA 字段 project_is_teshu（0=否 1=是）与 project_special_reason。
        # 选「是」时 OA 前端 ChangeTeshu 才显示特殊案件原因 textarea；非特殊案件原因强制留空。
        is_special = case_info.is_special or "0"
        payload[_project_field_name("is_teshu")] = is_special
        payload[_project_field_name("special_reason")] = case_info.special_reason if is_special == "1" else ""

        payload[_project_field_name("name")] = case_info.case_name
        payload[_project_field_name("desc")] = case_info.case_desc
        if case_info.criminal_party_name:
            payload[_project_field_name("fzxyr")] = case_info.criminal_party_name
        if case_info.criminal_client_relation:
            payload[_project_field_name("wtr_relation")] = case_info.criminal_client_relation

        from django.utils import timezone as _timezone

        payload[_project_field_name("date")] = case_info.start_date or _timezone.localdate().isoformat()

        for field_name in list(payload.keys()):
            if "pro_pl_name" in field_name:
                # 必填项：联系人姓名缺失时填 "/"（用户明确要求）
                payload[field_name] = case_info.contact_name or "/"
            elif "pro_pl_phone" in field_name:
                payload[field_name] = case_info.contact_phone or "/"

    def _apply_conflict_payload(self: Any, *, payload: dict[str, str], parties: list[ConflictPartyInfo]) -> None:
        for party in parties:
            gid = uuid.uuid4().hex
            payload[f"pro_pci_type_{gid}"] = party.category
            payload[f"pro_pci_relation_{gid}"] = party.legal_position
            payload[f"pro_pci_customertype_{gid}"] = party.customer_type
            payload[f"pro_pci_payment_{gid}"] = party.is_payer
            payload[f"pro_pci_name_{gid}"] = party.name
            payload[f"pro_pci_enname_{gid}"] = ""
            payload[f"pro_pci_linker_{gid}"] = party.contact_name or ""
            payload[f"pro_pci_no_{gid}"] = party.id_number or ""
            payload[f"pro_pci_phone_{gid}"] = party.contact_phone or ""

    def _apply_contract_payload(self: Any, *, payload: dict[str, str], contract_info: ContractInfo) -> None:
        payload[_project_field_name("rec_type")] = contract_info.rec_type
        payload[_project_field_name("currency")] = contract_info.currency
        payload[_project_field_name("contract_type")] = contract_info.contract_type
        payload[_project_field_name("IsFree")] = contract_info.is_free
        payload[_project_field_name("stamp_count")] = str(contract_info.stamp_count)

        if contract_info.start_date:
            payload[_project_field_name("start_date")] = contract_info.start_date
        if contract_info.end_date:
            payload[_project_field_name("end_date")] = contract_info.end_date
        if contract_info.amount:
            payload[_project_field_name("amount")] = contract_info.amount

    async def _upload_contract_files_http(
        self: Any,
        *,
        client: httpx.AsyncClient,
        attachment_paths: list[str],
    ) -> list[dict[str, str]]:  # pragma: no cover
        """逐个上传合同附件到 LegalUp.ashx，返回 [{"original", "url"}, ...]。

        任一文件失败即抛错——整体回退 Playwright 链路（既有 HTTP→Playwright
        兜底语义），避免出现"表单已提交但附件缺失"的半成品草稿。
        """
        uploads: list[dict[str, str]] = []
        for path_str in attachment_paths:
            file_path = Path(path_str)
            if not file_path.is_file():
                raise RuntimeError(f"合同附件不存在: {path_str}")
            logger.info("HTTP 上传合同附件: %s", file_path.name)
            with file_path.open("rb") as fh:
                response = await client.post(
                    legalup_upload_url(),
                    files={"upfile": (file_path.name, fh, "application/octet-stream")},
                )
            response.raise_for_status()
            upload = parse_legalup_response(response.text, filename=file_path.name)
            uploads.append(upload)
            logger.info("合同附件上传成功: %s -> %s", upload["original"], upload["url"])
        return uploads

    # ------------------------------------------------------------------
    # 提交
    # ------------------------------------------------------------------

    async def _submit_filing_form_http(
        self: Any, *, client: httpx.AsyncClient, action_url: str, payload: dict[str, str]
    ) -> None:
        save_button_name = "ctl00$ctl00$mainContentPlaceHolder$projmainPlaceHolder$btnSave"
        payload[save_button_name] = "　存草稿　"

        response = await client.post(action_url, data=payload)
        response.raise_for_status()
        self._assert_http_submit_success(response.text)

    def _assert_http_submit_success(self: Any, response_text: str) -> None:
        # OA 实际响应形如：
        # <script>alert('案件已保存未提交，您可至【我的申请列表】中编辑后重新提交！');</script>
        # 先解析 alert 文案（失败时把 OA 真正的原因抛出来），再判断保存成功。
        alert_message = extract_alert_message(response_text)
        if alert_message is not None:
            if is_submit_success_text(alert_message):
                return
            raise RuntimeError(f"HTTP 立案失败: {alert_message}")

        if is_submit_success_text(response_text):
            return

        raise RuntimeError("HTTP 立案失败：未检测到成功标记")

    def _resolve_manager_id_from_form(self: Any, *, html_text: str, manager_name: str) -> str | None:
        root = lxml_html.fromstring(html_text)
        manager_field = _project_field_name("manager_id")
        options = root.xpath(f'//select[@name="{manager_field}"]/option')
        target_name = normalize_text(manager_name)
        if not target_name:
            return None
        for option in options:
            text = normalize_text("".join(option.itertext()))
            if text == target_name:
                value = option.get("value")
                return str(value).strip() if value else None
        return None

    # ------------------------------------------------------------------
    # 工具方法（也由其他 mixin 使用）
    # ------------------------------------------------------------------


# ↓↓ 由 HttpFilingMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _apply_attachment_payload(payload: dict[str, str], uploads: list[dict[str, str]]) -> None:
    apply_attachment_payload(payload, uploads)


# ↓↓ 由 HttpFilingMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _project_field_name(field: str) -> str:
    return project_field_name(field)


# ↓↓ 由 HttpFilingMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _handler_url(method: str) -> str:
    return handler_url(method)


# ↓↓ 由 HttpFilingMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _parse_json_object(response_text: str) -> dict[str, Any]:
    return parse_json_object(response_text)
