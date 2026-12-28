"""金诚同达 OA 适配器。

实现 FilingAdapter / StampAdapter / ArchiveAdapter / CaseImportAdapter / ClientImportAdapter，
包含所有 JTN 特有的字段映射、数据组装和脚本调度逻辑。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from decimal import Decimal
from typing import Any

import httpx
from django.apps import apps as django_apps
from django.core.cache import cache

from apps.core.services.browser import BrowserSessionHandle, close_browser_session

# 保持"打开并留给用户操作"的浏览器会话存活，防止 GC 回收。
# 每个元素是浏览器工厂返回的 BrowserSessionHandle（长生命周期会话句柄）。
_active_browser_sessions: list[BrowserSessionHandle] = []

# 半自动浏览器开着时，framenavigated 事件轻量防抖回写 cookies 的最小间隔（秒）
_SESSION_COOKIE_SAVE_DEBOUNCE_SECONDS = 30.0

# OA 业务子类字典（ProCategoryGetList level=2）缓存 TTL：24 小时。
# 仅缓存非空结果，避免短暂网络抖动把空列表钉满一天。
_PRO_CATEGORY_CACHE_TTL_SECONDS = 86400
_PRO_CATEGORY_CACHE_KEY_TEMPLATE = "jtn:pro_category:l2:{kindtype}"


async def _export_context_cookies(context: Any) -> list[dict[str, Any]]:
    """从 Playwright BrowserContext 捕获 cookies（保留 domain/path/expires）；失败返回 []。"""
    try:
        raw_cookies = await context.cookies()
    except (AttributeError, TypeError, RuntimeError, OSError):
        return []
    if not isinstance(raw_cookies, list):
        return []
    exported: list[dict[str, Any]] = []
    for cookie in raw_cookies:
        if not isinstance(cookie, dict):
            continue
        name = str(cookie.get("name") or "").strip()
        if not name:
            continue
        exported.append(
            {
                "name": name,
                "value": str(cookie.get("value") or ""),
                "domain": str(cookie.get("domain") or ""),
                "path": str(cookie.get("path") or "/"),
                "expires": cookie.get("expires", -1),
            }
        )
    return exported


def _save_cookies_safely(auth: Any, cookies: list[dict[str, Any]]) -> None:
    """把捕获到的 cookies 写回磁盘；写盘失败只记警告，不打断关窗回收。"""
    try:
        auth.save_cookies(cookies)
    except (OSError, TypeError, ValueError, AttributeError) as exc:
        logger.warning("半自动浏览器关闭前写回 OA cookies 失败: %s", exc)


def _inspect_cookie_file_health(account: str) -> tuple[str, float | None]:
    """只读检查账号 cookie 文件健康：返回 (cookie_status, mtime 或 None)。

    不读取也不输出任何 cookie 值：文件不存在 → missing；存在但解析失败/无未过期条目 → expired；
    存在至少一个未过期条目（含 `expires=-1` 的会话 cookie）→ valid。
    """
    from apps.oa_filing.services.oa_scripts.jtn.auth.constants import cookie_path

    path = cookie_path(account)
    try:
        updated_at = float(path.stat().st_mtime)
    except OSError:
        return "missing", None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return "expired", updated_at
    if not isinstance(raw, list):
        return "expired", updated_at
    now = time.time()
    for item in raw:
        if not isinstance(item, dict):
            continue
        expires = item.get("expires", -1)
        if expires is None:
            expires = -1
        try:
            expires_at = float(expires)
        except (TypeError, ValueError):
            continue
        if expires_at == -1 or expires_at > now:
            return "valid", updated_at
    return "expired", updated_at


def _probe_feilian_local_ready() -> bool:
    """探测本机飞连客户端一键登录端点是否可用（短超时、绕过系统代理）。"""
    from apps.oa_filing.services.oa_scripts.jtn.session_manager import _LOCAL_QUICK_LOGIN_ORIGIN, _LOCAL_QUICK_LOGIN_URL

    try:
        with httpx.Client(trust_env=False, timeout=2.0) as client:
            resp = client.get(
                _LOCAL_QUICK_LOGIN_URL,
                headers={"Origin": _LOCAL_QUICK_LOGIN_ORIGIN, "Referer": _LOCAL_QUICK_LOGIN_ORIGIN + "/"},
            )
        if resp.status_code >= 400:
            return False
        payload = resp.json()
        return isinstance(payload, dict) and bool(payload.get("data"))
    except (httpx.HTTPError, OSError, ValueError, TypeError):
        return False


async def _cleanup_stale_sessions() -> None:
    """剔除断连或窗口已被用户关闭的浏览器会话，并回收残留进程。

    macOS 点窗口关闭按钮只关窗口不退 Chromium 进程（app 常驻 Dock）：
    此类会话 is_connected() 仍为 True 但 context.pages 已空。正常路径由
    wait_open_browsers_closed 的页面级关闭信号回收，这里兜底处理异常路径
    遗留的句柄（如事件循环重启后没收尾的会话），防止进程在 Dock 无限堆积。
    """
    stale = [s for s in _active_browser_sessions if not s.browser.is_connected() or not s.context.pages]
    _active_browser_sessions[:] = [s for s in _active_browser_sessions if s not in stale]
    for session in stale:
        await close_browser_session(session)


from apps.oa_filing.services.base_firm_adapter import (
    ArchiveAdapter,
    CaseGuidLookupAdapter,
    CaseImportAdapter,
    ClientImportAdapter,
    ConflictCheckAdapter,
    FilingAdapter,
    SessionRefreshAdapter,
    StampAdapter,
)
from apps.oa_filing.services.exceptions import ScriptExecutionError

logger = logging.getLogger("apps.oa_filing.jtn_adapter")

# OA「代理何方」选项随案件阶段变化（WhichSideGetList 逐阶段实测枚举，2026-10-11）：
# 一审族（0301/0306/0311/0312/0313）= 01原告/02被告/09第三人；
# 二审再审族（0302/0303/0305/0307）= 03上诉人/04被上诉人/21原审原告/22原审被告/23原审第三人；
# 仲裁执行申诉族（0304/0308/0309/0314）= 05申请人/06被申请人；
# 0310 申请再审=再审族+申请人族混合；0315 全量；06/07 仲裁/涉外=05/06/09。
# 行政（04xx）/刑事（05xx）阶段尚未逐阶段实测，刻意不在此表凭空造值。
_WHICH_SIDE_OPTIONS_BY_STAGE: dict[str, frozenset[str]] = {
    "0301": frozenset({"01", "02", "09"}),
    "0302": frozenset({"03", "04", "21", "22", "23"}),
    "0303": frozenset({"03", "04", "21", "22", "23"}),
    "0304": frozenset({"05", "06"}),
    "0305": frozenset({"03", "04", "21", "22", "23"}),
    "0306": frozenset({"01", "02", "09"}),
    "0307": frozenset({"03", "04", "21", "22", "23"}),
    "0308": frozenset({"05", "06"}),
    "0309": frozenset({"05", "06"}),
    "0310": frozenset({"05", "06", "21", "22", "23"}),
    "0311": frozenset({"01", "02", "09"}),
    "0312": frozenset({"01", "02", "09"}),
    "0313": frozenset({"01", "02", "09"}),
    "0314": frozenset({"05", "06"}),
    "0315": frozenset({"01", "02", "03", "04", "05", "06", "09", "21", "22", "23"}),
    "06": frozenset({"05", "06", "09"}),
    "07": frozenset({"05", "06", "09"}),
}

# 诉讼地位 → (诉讼族值, 特别程序族值)：两族互为同义（原告↔申请人、被告↔被申请人），
# 先取本族、无效时取另一族，保证「劳动仲裁被申请人不会被填成一审原告」这类错位
_WHICH_SIDE_BY_STATUS: dict[str, tuple[str, str]] = {
    "plaintiff": ("01", "05"),
    "defendant": ("02", "06"),
    "third": ("09", "09"),
    "applicant": ("01", "05"),
    "respondent": ("02", "06"),
    "appellant": ("03", "05"),
    "appellee": ("04", "06"),
    "orig_plaintiff": ("21", "05"),
    "orig_defendant": ("22", "06"),
    "orig_third": ("23", "09"),
}

# OA「项目类型」category_id：01 顾问 / 02 专项 / 03 民商事（诉讼仲裁）/ 04 行政 / 05 刑事 / 06 涉外。
# ⚠️ 这张表是**类型 → 项目类型**的唯一口径，案件与合同两条路径都必须走它。
# 2026-11-30 事故：项目级建卷（前端从页头打开抽屉，不带 case_id）原本用的是
# `{"advisor": "01", "special": "02"}.get(case_type, "01")`，于是民商事合同
# （case_type=civil）提交 OA 时 category 落到兜底值 01 → **在 OA 里被建成顾问项目**，
# 后面开票、盖章、归档的项目类型全跟着错。
_CATEGORY_BY_CASE_TYPE: dict[str | None, str] = {
    "civil": "03",
    "criminal": "05",
    "administrative": "04",
    "labor": "03",
    "intl": "06",
    "execution": "03",
    "bankruptcy": "03",
    "special": "02",
    "advisor": "01",
}

# 案件阶段 → OA stage_id（按 OA 项目类型分组，与 `_map_case_stage` 同一口径）。
_STAGE_BY_CASE_STAGE: dict[str, dict[str | None, str]] = {
    "03": {
        "first_trial": "0301",
        "second_trial": "0305",
        "labor_arbitration": "0304",
        "enforcement": "0314",
        "apply_retrial": "0310",
        "retrial_first": "0313",
        "retrial_second": "0313",
        "rehearing_first": "0313",
        "rehearing_second": "0313",
        "petition": "0308",
        "apply_protest": "0309",
        "petition_protest": "0309",
        "review": "0310",
    },
    "04": {
        "administrative_review": "0401",
        "first_trial": "0402",
        "second_trial": "0403",
        "retrial_first": "0404",
        "retrial_second": "0405",
        "petition": "0406",
        "apply_retrial": "0408",
        "review": "0409",
        "rehearing_first": "0410",
        "rehearing_second": "0411",
    },
    "05": {
        "private_prosecution": "0500",
        "investigation": "0501",
        "prosecution_review": "0502",
        "first_trial": "0503",
        "second_trial": "0504",
        "retrial_first": "0507",
        "retrial_second": "0508",
        "petition": "0509",
        "review": "0510",
        "death_penalty_review": "0511",
        "rehearing_first": "0512",
        "rehearing_second": "0513",
        "apply_retrial": "0509",
        "apply_protest": "0509",
        "petition_protest": "0509",
    },
}

# 无案件时从合同名称兜底的阶段关键词（顺序即优先级：更具体的阶段在前，
# 避免「重审一审」被「一审」先吞、「再审一审」被「再审」先吞）。
_STAGE_KEYWORD_RULES: tuple[tuple[str, str], ...] = (
    ("再审一审", "rehearing_first"),
    ("再审二审", "rehearing_second"),
    ("重审一审", "retrial_first"),
    ("重审二审", "retrial_second"),
    ("死刑复核", "death_penalty_review"),
    ("审查起诉", "prosecution_review"),
    ("劳动仲裁", "labor_arbitration"),
    ("行政复议", "administrative_review"),
    ("申请再审", "apply_retrial"),
    ("申请抗诉", "apply_protest"),
    ("申诉抗诉", "petition_protest"),
    ("破产债权申报", "bankruptcy_claim"),
    ("二审", "second_trial"),
    ("上诉", "second_trial"),
    ("一审", "first_trial"),
    ("侦查", "investigation"),
    ("自诉", "private_prosecution"),
    ("执行", "enforcement"),
    ("再审", "apply_retrial"),
    ("提审", "review"),
    ("申诉", "petition"),
    ("破产", "bankruptcy_claim"),
)

# 利冲表「法律地位」取值（通用原告/被告/第三人标签，与阶段无关的保守映射）
_CONFLICT_RELATION_BY_STATUS: dict[str, str] = {
    "plaintiff": "01",
    "defendant": "02",
    "third": "09",
    "applicant": "01",
    "respondent": "02",
    "appellant": "03",
    "appellee": "04",
    "orig_plaintiff": "21",
    "orig_defendant": "22",
    "orig_third": "23",
}


# ── 模块级函数（Service 层禁止静态方法装饰器，棘轮 test_four_layer_architecture 把关） ──


async def resolve_filing_attachments_safe(contract_id: int) -> list[str]:
    """解析立案合同附件（材料优先 → 绑定文件夹），失败不阻断立案。"""
    from apps.core.infrastructure.db_workers import parallel_db
    from apps.oa_filing.services.filing_attachment_service import resolve_filing_attachments

    try:
        return await parallel_db(resolve_filing_attachments)(contract_id)
    except Exception:
        logger.exception("立案附件解析失败（按无附件继续）: contract=%s", contract_id)
        return []


def map_which_side_value(legal_status: str, stage: str) -> str:
    """诉讼地位 + 案件阶段 → OA 代理何方值。

    OA 的选项随阶段变化（执行/仲裁是 05申请人/06被申请人，不是 01/02），
    顺序：本族值 → 同义族值 → 该阶段含 01 用 01 → 最小可用值。
    阶段不在实测选项表内（行政 04xx / 刑事 05xx）时返回空串，由用户在 OA 页
    手选：填 01 等于无条件把被告方写成原告，且 OA 侧无任何校验能拦住。
    """
    options = _WHICH_SIDE_OPTIONS_BY_STAGE.get(stage, frozenset())
    litigation, special = _WHICH_SIDE_BY_STATUS.get(str(legal_status or ""), ("", ""))
    if options:
        if litigation in options:
            return litigation
        if special in options:
            return special
        if "01" in options:
            return "01"
        return sorted(options)[0]
    if stage:
        logger.warning(
            "阶段 %s 无 OA 代理何方实测选项表，which_side 留空由用户在 OA 手选（legal_status=%s）",
            stage,
            legal_status,
        )
        return ""
    return "01"


def format_contract_amount(amount: Decimal | None) -> str:
    """合同固定/前期律师费 → OA 立案「合同金额」文本（两位小数，未填才留空）。

    S21-b-13（2026-11-23 二轮审计）：原实现是 `str(int(amount))`，把角分直接截断
    （Decimal("5000.50") → "5000"，OA 侧合同金额少 0.5 元、财务对账对不上），
    且 `if amount` 对 Decimal("0.00") 为假会把 0 元合同传成空串 → 现在按
    DecimalField(decimal_places=2) 的规范形式输出，0 元合同传 "0.00"。
    """
    if amount is None:
        return ""
    return f"{amount:.2f}"


def map_stage_code(category: str, stage_code: str | None) -> str:
    """案件阶段码 → OA stage_id；未命中/为空时回落该类型的默认起始审级。"""
    if category == "03":
        mapping, default = _STAGE_BY_CASE_STAGE["03"], "0301"
    elif category == "04":
        mapping, default = _STAGE_BY_CASE_STAGE["04"], "0402"
    else:
        mapping, default = _STAGE_BY_CASE_STAGE["05"], "0503"
    return mapping.get(stage_code or "", default)


def infer_stage_code_from_text(text: str) -> str:
    """从合同名称/案由文本推断案件阶段码（无案件时的兜底线索）；无线索返回空串。"""
    for keyword, code in _STAGE_KEYWORD_RULES:
        if keyword in text:
            return code
    return ""


def map_case_contact(clients: list[Any]) -> tuple[str, str]:
    """客户本案联系人：企业用法定代表人、自然人用本人，缺失回退 "/"。"""
    if not clients:
        return "/", "/"
    first = clients[0]
    if str(first.client_type) == "natural":
        contact_name = str(first.name or "")
    else:
        contact_name = str(first.legal_representative or first.name or "")
    return (contact_name or "/", str(first.phone or "") or "/")


# 民事（category=03）案由关键词 → 业务种类 KindType03_xx。
# 选项清单取自 OA 立案草稿页服务端渲染的 kindtype 下拉（2026-10-11 实测，
# 共 10 类：01人格权 02婚姻家庭继承 03物权 04合同无因管理不当得利 05知产竞争
# 06劳动人事 07海事海商 08公司证券保险票据 09侵权责任 10特殊程序）。
# 顺序即优先级：具体类别在前，"合同/协议"等泛化词殿后；刻意不用裸"公司"等
# 常见于当事人名称的关键词（案由缺失时用案件/合同名称兜底匹配，防误判）。
# 特殊程序（KindType03_10）的关键词须排在最前：「执行异议之诉」「第三人撤销之诉」
# 等案由自带「诉」字，若排在「合同/协议」之后会被泛化词误吞，且它们不属于任何
# 实体纠纷类别（2026-10-20 合同 386 立案时业务种类为空即此因）。
_CIVIL_KINDTYPE_RULES: tuple[tuple[str, str], ...] = (
    ("执行异议之诉", "KindType03_10"),
    ("执行异议", "KindType03_10"),
    ("第三人撤销之诉", "KindType03_10"),
    ("选民资格", "KindType03_10"),
    ("宣告失踪", "KindType03_10"),
    ("宣告死亡", "KindType03_10"),
    ("认定公民无民事行为能力", "KindType03_10"),
    ("认定财产无主", "KindType03_10"),
    ("监护权特别程序", "KindType03_10"),
    ("督促程序", "KindType03_10"),
    ("公示催告", "KindType03_10"),
    ("申请保全", "KindType03_10"),
    ("仲裁程序案件", "KindType03_10"),
    ("海事诉讼特别程序", "KindType03_10"),
    ("申请承认与执行", "KindType03_10"),
    ("特别程序", "KindType03_10"),
    ("特殊程序", "KindType03_10"),
    ("劳动", "KindType03_06"),
    ("人事争议", "KindType03_06"),
    ("工伤", "KindType03_06"),
    ("社会保险", "KindType03_06"),
    ("竞业限制", "KindType03_06"),
    ("知识产权", "KindType03_05"),
    ("专利", "KindType03_05"),
    ("商标", "KindType03_05"),
    ("著作权", "KindType03_05"),
    ("版权", "KindType03_05"),
    ("商业秘密", "KindType03_05"),
    ("不正当竞争", "KindType03_05"),
    ("垄断", "KindType03_05"),
    ("股权", "KindType03_08"),
    ("股东", "KindType03_08"),
    ("公司决议", "KindType03_08"),
    ("公司盈余", "KindType03_08"),
    ("损害公司利益", "KindType03_08"),
    ("证券", "KindType03_08"),
    ("票据", "KindType03_08"),
    ("保险", "KindType03_08"),
    ("合伙", "KindType03_08"),
    ("清算", "KindType03_08"),
    ("破产", "KindType03_08"),
    ("婚姻", "KindType03_02"),
    ("离婚", "KindType03_02"),
    ("继承", "KindType03_02"),
    ("抚养", "KindType03_02"),
    ("赡养", "KindType03_02"),
    ("扶养", "KindType03_02"),
    ("收养", "KindType03_02"),
    ("分家析产", "KindType03_02"),
    ("物权", "KindType03_03"),
    ("所有权", "KindType03_03"),
    ("相邻", "KindType03_03"),
    ("共有", "KindType03_03"),
    ("返还原物", "KindType03_03"),
    ("排除妨害", "KindType03_03"),
    ("建筑物区分", "KindType03_03"),
    ("抵押权", "KindType03_03"),
    ("质权", "KindType03_03"),
    ("留置权", "KindType03_03"),
    ("地役权", "KindType03_03"),
    ("宅基地", "KindType03_03"),
    ("土地承包", "KindType03_03"),
    ("海事", "KindType03_07"),
    ("海商", "KindType03_07"),
    ("船舶", "KindType03_07"),
    ("港口", "KindType03_07"),
    ("侵权", "KindType03_09"),
    ("交通事故", "KindType03_09"),
    ("机动车", "KindType03_09"),
    ("产品责任", "KindType03_09"),
    ("损害赔偿", "KindType03_09"),
    ("生命权", "KindType03_09"),
    ("健康权", "KindType03_09"),
    ("身体权", "KindType03_09"),
    ("医疗损害", "KindType03_09"),
    ("医疗事故", "KindType03_09"),
    ("环境污染", "KindType03_09"),
    ("生态破坏", "KindType03_09"),
    ("饲养动物", "KindType03_09"),
    ("高空抛物", "KindType03_09"),
    ("物件损害", "KindType03_09"),
    ("安全保障义务", "KindType03_09"),
    ("人格权", "KindType03_01"),
    ("名誉权", "KindType03_01"),
    ("肖像权", "KindType03_01"),
    ("姓名权", "KindType03_01"),
    ("荣誉权", "KindType03_01"),
    ("隐私", "KindType03_01"),
    ("个人信息", "KindType03_01"),
    ("合同", "KindType03_04"),
    ("协议", "KindType03_04"),
    ("无因管理", "KindType03_04"),
    ("不当得利", "KindType03_04"),
    ("债权", "KindType03_04"),
    ("债务", "KindType03_04"),
    ("借款", "KindType03_04"),
    ("买卖", "KindType03_04"),
    ("租赁", "KindType03_04"),
    ("建设工程", "KindType03_04"),
    ("装修", "KindType03_04"),
    ("赠与", "KindType03_04"),
    ("保管", "KindType03_04"),
    ("运输", "KindType03_04"),
    ("委托", "KindType03_04"),
    ("服务", "KindType03_04"),
    ("保证", "KindType03_04"),
)


class JTNAdapter(
    FilingAdapter,
    StampAdapter,
    ArchiveAdapter,
    ConflictCheckAdapter,
    CaseImportAdapter,
    CaseGuidLookupAdapter,
    ClientImportAdapter,
    SessionRefreshAdapter,
):
    """金诚同达 OA 适配器。"""

    def __init__(self, account: str, password: str) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.auth.service import JtnAuthService

        self._account = account
        self._password = password
        self._auth = JtnAuthService(account, password)
        # 本次适配器实例打开的半自动浏览器会话句柄（BrowserSessionHandle）。
        # 回收（wait_open_browsers_closed）只处理自己打开的会话，
        # 不误等其他线程/请求打开的浏览器。
        self._opened_sessions: list[BrowserSessionHandle] = []

    # ==================================================================
    # FilingAdapter
    # ==================================================================

    async def execute_filing(
        self,
        session: Any,
        credential: Any,
        contract_id: int,
        case_id: int | None,
    ) -> None:
        """执行金诚同达 OA 立案。"""
        from apps.oa_filing.models import FilingSession, SessionStatus
        from apps.oa_filing.services.oa_scripts.jtn.filing import (
            CaseInfo,
            ClientInfo,
            ConflictPartyInfo,
            ContractInfo,
            JtnFilingScript,
        )

        case_model = django_apps.get_model("cases", "Case")
        contract_model = django_apps.get_model("contracts", "Contract")
        contract_party_model = django_apps.get_model("contracts", "ContractParty")
        contract_assignment_model = django_apps.get_model("contracts", "ContractAssignment")

        # ── 委托方（PRINCIPAL） ──
        principal_parties = [
            p
            async for p in contract_party_model.objects.filter(contract_id=contract_id, role="PRINCIPAL")
            .select_related("client")
            .aiterator()
        ]
        clients: list[ClientInfo] = []
        for party in principal_parties:
            c = party.client
            clients.append(
                ClientInfo(
                    name=c.name,
                    client_type=c.client_type,
                    id_number=c.id_number,
                    address=c.address,
                    phone=c.phone,
                    legal_representative=c.legal_representative,
                )
            )
        if not clients:
            raise ScriptExecutionError("合同没有委托方当事人")

        # ── 主办律师 ──
        primary_assignment = await (
            contract_assignment_model.objects.filter(contract_id=contract_id, is_primary=True)
            .select_related("lawyer")
            .afirst()
        )
        if primary_assignment is None:
            primary_assignment = await (
                contract_assignment_model.objects.filter(contract_id=contract_id).select_related("lawyer").afirst()
            )
        manager_name = primary_assignment.lawyer.real_name or "" if primary_assignment else ""

        # ── 案件信息 ──
        contract = await contract_model.objects.aget(pk=contract_id)

        case: Any = None
        if case_id is not None:
            case = await case_model.objects.aget(pk=case_id)
        else:
            # 项目级建卷：前端从页头打开抽屉时 caseId 为 null，**不能**据此把诉讼项目当非诉
            case = await self._resolve_project_case(case_model=case_model, contract=contract)

        if case is not None:
            category = self._map_case_category(case)
            stage = self._map_case_stage(case)
            which_side = await self._async_map_which_side(case, contract_id)
            start_date = str(case.start_date) if case.start_date else ""
            # 民事案由用于业务种类映射；案由缺失时用案件名称兜底
            cause_text = str(getattr(case, "cause_of_action", "") or "") or str(getattr(case, "name", "") or "")
        else:
            # 诉讼/仲裁项目还没建案件（如刑事侦查阶段委托会见，合同下暂无案件卡）时
            # 也必须能立案：项目类型按合同 case_type 映射（criminal→05，绝不回落
            # 顾问 01），阶段取合同勾选的首个代理阶段 / 名称关键词 / 类型默认起始审级，
            # 代理何方按阶段选项推导（行政/刑事阶段未实测选项表时留空由用户在 OA 手选）。
            # OA 提交的是草稿，用户可在「我的申请列表」里改阶段与地位，不能因为
            # 系统里还没建案件就整单拒绝。
            category = self._map_contract_category(contract)
            stage = self._map_contract_stage(contract, category)
            which_side = map_which_side_value("", stage) if stage else "01"
            start_date = str(contract.start_date) if contract.start_date else ""
            cause_text = str(contract.name or "")

        kindtype, kindtype_sed = self._map_kindtype(category, principal_parties, cause_text=cause_text)
        if kindtype and not kindtype_sed:
            kindtype_sed = await self._resolve_kindtype_sed(kindtype=kindtype, cause_text=cause_text)
        contact_name, contact_phone = map_case_contact(clients)
        is_emergency, urgentmemo = await self._resolve_emergency_defaults()

        case_info = CaseInfo(
            manager_id="",
            manager_name=manager_name,
            category=category,
            stage=stage,
            which_side=which_side,
            kindtype=kindtype,
            kindtype_sed=kindtype_sed,
            kindtype_thr="",
            case_name=contract.name,
            case_desc=contract.name,
            start_date=start_date,
            contact_name=contact_name,
            contact_phone=contact_phone,
            is_emergency=is_emergency,
            urgentmemo=urgentmemo,
        )

        # ── 对方当事人（利冲） ──
        opposing_parties = [
            p
            async for p in contract_party_model.objects.filter(contract_id=contract_id, role="OPPOSING")
            .select_related("client")
            .aiterator()
        ]
        conflict_parties: list[ConflictPartyInfo] = []
        for party in opposing_parties:
            c = party.client
            conflict_parties.append(
                ConflictPartyInfo(
                    name=c.name,
                    legal_position=await self._async_map_legal_position(party, case),
                    customer_type="11" if c.client_type == "natural" else "01",
                    id_number=c.id_number,
                )
            )

        # ── 合同信息 ──
        stamp_count = len(principal_parties) + 2
        attachment_paths = await resolve_filing_attachments_safe(contract_id)
        contract_info = ContractInfo(
            rec_type=self._map_fee_mode(contract),
            currency="RMB",
            contract_type="30",
            is_free="N",
            start_date=str(contract.start_date) if contract.start_date else "",
            end_date=str(contract.end_date) if contract.end_date else "",
            amount=format_contract_amount(contract.fixed_amount),
            stamp_count=stamp_count,
            attachment_paths=attachment_paths,
        )

        script = JtnFilingScript(account=self._account, password=self._password)
        await script.run(
            clients,
            case_info=case_info,
            conflict_parties=conflict_parties,
            contract_info=contract_info,
        )

    # ==================================================================
    # StampAdapter
    # ==================================================================

    async def execute_stamp(self, session: Any) -> None:
        """执行盖章申请。"""
        from apps.oa_filing.services.oa_scripts.jtn.stamp import JtnStampScript, StampFormData

        credential = session.credential
        if credential is None:
            raise RuntimeError("盖章申请缺少 OA 登录凭证")

        form_data = StampFormData(
            oa_case_number=session.oa_case_number,
            file_path=session.file_path,
        )
        script = JtnStampScript(account=str(credential.account), password=str(credential.password))
        await script.run(form_data)

    # ==================================================================
    # ArchiveAdapter
    # ==================================================================

    async def execute_archive(self, session: Any) -> None:
        """执行归档材料提交。"""
        from apps.oa_filing.services.oa_scripts.jtn.archive import ArchiveFormData, JtnArchiveScript

        credential = session.credential
        if credential is None:
            raise RuntimeError("归档申请缺少 OA 登录凭证")

        form_data = ArchiveFormData(
            oa_case_number=session.oa_case_number,
            file_paths=session.file_paths,
        )
        script = JtnArchiveScript(account=str(credential.account), password=str(credential.password))
        await script.run(form_data)

    async def open_oa_page(
        self,
        credential: Any,
        oa_case_number: str,
        description: str,
        file_paths: list[str] | None = None,
        project_id: str | None = None,
    ) -> None:
        """打开 OA 归档页面，填写案件编号和小结，保持浏览器打开。

        file_paths 非空时，选完案件后将对应文件上传到"案件业务卷宗"。
        project_id（律所ID/GUID）非空时直达带 keyid 的归档申请页（跳过查
        案件，填充逻辑不变）；None 时按 oa_case_number 查案件（备用方案）。
        """
        from apps.oa_filing.services.oa_scripts.jtn.archive import JtnArchiveScript

        script = JtnArchiveScript(account=str(credential.account), password=str(credential.password))
        session = await script.open_page(oa_case_number, description, file_paths or [], project_id=project_id)
        await _cleanup_stale_sessions()
        self._opened_sessions.append(session)
        _active_browser_sessions.append(session)

    async def open_invoice_page(
        self,
        credential: Any,
        oa_case_number: str,
    ) -> None:
        """打开 OA 发票页面，输入案件编号并跳转到开票页面，保持浏览器打开。"""
        from apps.oa_filing.services.oa_scripts.jtn.invoice import JtnInvoiceScript

        script = JtnInvoiceScript(account=str(credential.account), password=str(credential.password))
        session = await script.open_page(oa_case_number)
        await _cleanup_stale_sessions()
        self._opened_sessions.append(session)
        _active_browser_sessions.append(session)

    async def open_stamp_page(
        self,
        credential: Any,
        oa_case_number: str,
    ) -> None:
        """打开 OA 盖章页面，登录→搜索案件→填表，保持浏览器打开。"""
        from apps.oa_filing.services.oa_scripts.jtn.stamp import JtnStampScript

        script = JtnStampScript(account=str(credential.account), password=str(credential.password))
        session = await script.open_page(oa_case_number)
        await _cleanup_stale_sessions()
        self._opened_sessions.append(session)
        _active_browser_sessions.append(session)

    # ==================================================================
    # ConflictCheckAdapter
    # ==================================================================

    async def open_conflict_check_page(
        self,
        credential: Any,
        keyword: str,
    ) -> None:
        """打开 OA 利益冲突信息预检页面，填入当事人名称并搜索，保持浏览器打开。"""
        from apps.oa_filing.services.oa_scripts.jtn.conflict_check import JtnConflictCheckScript

        script = JtnConflictCheckScript(account=str(credential.account), password=str(credential.password))
        session = await script.open_page(keyword)
        await _cleanup_stale_sessions()
        self._opened_sessions.append(session)
        _active_browser_sessions.append(session)

    async def wait_open_browsers_closed(self) -> None:
        """等本次实例打开的半自动浏览器全部关闭，再逐个回收浏览器会话。

        事件循环一退出，Playwright 的 disconnected 事件就永远无法触发——此前
        靠 disconnected 回调里 asyncio.run(playwright.stop()) 收尾，在运行中的
        循环里必抛 RuntimeError 被吞，node driver 进程全部泄漏。调度器现在会在
        open_* 返回后调用本方法压住循环，直到浏览器关闭、资源回收完毕。
        会话回收统一走工厂的 close_browser_session（CloakBrowser 的
        browser.close() 已内嵌 Playwright driver 的停止）。

        页面关闭前把用户扫码/续期后的 context cookies 回写磁盘（防抖 30s + 关页
        事件 + 等窗结束各拍一次），否则用户手工完成的登录态无法反哺 HTTP 链路。
        """
        sessions, self._opened_sessions = self._opened_sessions, []

        async def _drain_one(session: BrowserSessionHandle) -> None:
            last_saved = {"at": 0.0}

            async def _capture(*, force: bool = False) -> None:
                import time as _time

                now = _time.monotonic()
                if not force and now - last_saved["at"] < _SESSION_COOKIE_SAVE_DEBOUNCE_SECONDS:
                    return
                cookies = await _export_context_cookies(session.context)
                if not cookies:
                    return
                _save_cookies_safely(self._auth, cookies)
                last_saved["at"] = now

            def _on_navigated(_frame: Any) -> None:
                try:
                    asyncio.get_running_loop().create_task(_capture())
                except RuntimeError:  # pragma: no cover - loop 已关闭
                    logger.debug("OA 浏览器已关闭，跳过 cookie 回写", exc_info=True)

            def _on_page_closed(*_args: Any) -> None:
                try:
                    asyncio.get_running_loop().create_task(_capture(force=True))
                except RuntimeError:  # pragma: no cover
                    logger.debug("OA 浏览器已关闭，跳过 cookie 回写", exc_info=True)

            def _attach_page(page: Any) -> None:
                for event, handler in (("framenavigated", _on_navigated), ("close", _on_page_closed)):
                    try:
                        page.on(event, handler)
                    except (AttributeError, TypeError, RuntimeError):  # pragma: no cover - 测试替身
                        pass

            try:
                for open_page in list(getattr(session.context, "pages", []) or []):
                    _attach_page(open_page)
                session.context.on("page", _attach_page)
            except (AttributeError, TypeError, RuntimeError):  # pragma: no cover - 测试替身
                pass

            try:
                await session.wait_user_closed()
            except Exception:
                logger.debug("等待 OA 浏览器关闭时出错（继续回收会话）", exc_info=True)
            await _capture(force=True)
            await close_browser_session(session)

        await asyncio.gather(*(_drain_one(s) for s in sessions))
        for session in sessions:
            try:
                _active_browser_sessions.remove(session)
            except ValueError:
                pass

    # ==================================================================
    # 会话健康 / 刷新协议（跨 app 经 ScriptExecutorService 调用）
    # ==================================================================

    def check_oa_session_health(self, *, probe: bool = False) -> dict[str, Any]:
        """只读检查当前账号 OA cookie 健康（绝不启动浏览器）；probe=True 时探测本机飞连（≤2s）。"""
        cookie_status, cookie_updated_at = _inspect_cookie_file_health(self._account)
        return {
            "cookie_status": cookie_status,
            "cookie_updated_at": cookie_updated_at,
            "feilian_local_ready": _probe_feilian_local_ready() if probe else None,
        }

    async def refresh_oa_cookies(self) -> bool:
        """纯 HTTP 尝试无感刷新 OA cookies 并写盘（不弹浏览器）；成功返回 True。"""
        from apps.oa_filing.services.oa_scripts.jtn.session_manager import JtnSessionManager

        manager = JtnSessionManager(self._auth, account=self._account, password=self._password)
        cookies = await manager.refresh_cookies_headless()
        return bool(cookies)

    async def fetch_refreshed_oa_cookies(self) -> list[dict[str, Any]] | None:
        """纯 HTTP 无感刷新并返回新 cookies（带 domain/path）；失败返回 None。"""
        from apps.oa_filing.services.oa_scripts.jtn.session_manager import JtnSessionManager

        manager = JtnSessionManager(self._auth, account=self._account, password=self._password)
        return await manager.refresh_cookies_headless()

    # ==================================================================
    # CaseImportAdapter
    # ==================================================================

    async def execute_case_import(self, session: Any) -> None:
        """执行案件导入（委托给 CaseImportService）。"""
        from apps.oa_filing.services.case_import_service import CaseImportService

        CaseImportService(session).run_import(
            case_nos=session.result_data.get("case_nos", []),
            matched_case_nos=session.result_data.get("matched_case_nos"),
        )

    async def fetch_case_detail(self, case_no: str, credential: Any) -> Any | None:
        """从 OA 获取案件详情，返回 OACaseData 或 None。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_import import JtnCaseImportScript

        script = JtnCaseImportScript(
            account=str(credential.account),
            password=str(credential.password),
        )
        return await script.search_case(case_no)

    def search_cases(
        self,
        case_nos: list[str],
        credential: Any,
        *,
        workers: int = 2,
        headless: bool = True,
        progress_callback: Any = None,
    ) -> Any:
        """批量搜索案件，返回 AsyncGenerator[(case_no, OACaseData | None)]。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_import import JtnCaseImportScript

        script = JtnCaseImportScript(
            account=str(credential.account),
            password=str(credential.password),
            headless=headless,
            progress_callback=progress_callback,
        )
        return script.search_cases(case_nos, workers=workers, playwright_fallback=True)

    def build_case_detail_url(self, oa_data: Any) -> str:
        """构建 OA 案件详情页 URL。"""
        return f"https://ims.jtn.com/project/projectView.aspx?keyid={oa_data.keyid}&FirstModel=PROJECT&SecondModel=PROJECT002"

    # ==================================================================
    # CaseGuidLookupAdapter
    # ==================================================================

    async def lookup_case_guid(self, case_no: str, credential: Any) -> list[str]:
        """按案号查询案件 GUID（案件选择对话框 GET 搜索，纯 HTTP 只读）。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_guid import JtnCaseGuidScript

        script = JtnCaseGuidScript(account=str(credential.account), password=str(credential.password))
        return await script.lookup_case_guids(case_no)

    async def lookup_and_fetch_project(self, case_no: str, credential: Any) -> tuple[list[str], Any]:
        """按案号查 GUID；唯一命中时在同一个 httpx client 内立刻拉案件详情（纯 HTTP 只读）。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_guid import JtnCaseGuidScript

        script = JtnCaseGuidScript(account=str(credential.account), password=str(credential.password))
        return await script.lookup_and_fetch_project(case_no)

    async def lookup_case_guid_by_name(self, case_name: str, credential: Any) -> list[str]:
        """按案名查询案件 GUID（同一对话框入口，project_name）。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_guid import JtnCaseGuidScript

        script = JtnCaseGuidScript(account=str(credential.account), password=str(credential.password))
        return await script.lookup_case_guids_by_name(case_name)

    async def search_case_candidates_by_name(self, case_name: str, credential: Any) -> list[Any]:
        """按名称搜候选（带案号/案名/链接），供“按名称回填案号”使用。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_guid import JtnCaseGuidScript

        script = JtnCaseGuidScript(account=str(credential.account), password=str(credential.password))
        return await script.search_case_candidates_by_name(case_name)

    async def lookup_case_guid_by_customer_name(self, customer_name: str, credential: Any) -> list[str]:
        """按客户名称查询案件 GUID（同一对话框入口，project_customer_name）。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_guid import JtnCaseGuidScript

        script = JtnCaseGuidScript(account=str(credential.account), password=str(credential.password))
        return await script.lookup_case_guids_by_customer_name(customer_name)

    async def fetch_project_detail(self, keyid: str, credential: Any) -> Any:
        """按 GUID 拉取案件详情（projectView 三 tab 一次 GET，纯 HTTP 只读，同一会话自愈链）。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_guid import JtnCaseGuidScript

        script = JtnCaseGuidScript(account=str(credential.account), password=str(credential.password))
        return await script.fetch_project_detail(keyid)

    # ==================================================================
    # ClientImportAdapter
    # ==================================================================

    async def execute_client_import(self, session: Any, *, headless: bool = True, limit: int | None = None) -> None:
        """执行客户导入（委托给 ClientImportService）。"""
        from apps.oa_filing.services.client_import_service import ClientImportService

        ClientImportService(session).run_import(headless=headless, limit=limit)

    def iter_customers(
        self, session: Any, *, headless: bool = True, limit: int | None = None, progress_callback: Any = None
    ) -> Any:
        """返回 AsyncGenerator[OACustomerData]。"""
        from apps.oa_filing.services.oa_scripts.jtn.client_import import JtnClientImportScript

        credential = session.credential
        script = JtnClientImportScript(
            account=str(credential.account),
            password=str(credential.password),
            headless=headless,
            progress_callback=progress_callback,
        )
        return script.run(limit=limit)

    # ==================================================================
    # JTN 字段映射（私有）
    # ==================================================================

    def _map_case_category(self, case: Any) -> str:
        """案件类型 → OA category_id。"""
        return _CATEGORY_BY_CASE_TYPE.get(case.case_type, "03")

    def _map_contract_category(self, contract: Any) -> str:
        """合同类型 → OA category_id（口径与 `_map_case_category` 同一张表）。"""
        return _CATEGORY_BY_CASE_TYPE.get(contract.case_type, "03")

    async def _resolve_emergency_defaults(self) -> tuple[str, str]:
        """立案「是否加急 / 加急理由」的取值：SystemConfig 可改，缺配置就走律所现行做法。

        `OA_FILING_DEFAULT_IS_EMERGENCY`：1/0（也认 true/false、是/否），默认 "1"；
        `OA_FILING_DEFAULT_URGENT_MEMO`：加急理由文案，默认 `URGENT_MEMO_DEFAULT`；
        不加急时理由一律置空（OA 侧不致于留一条无意义的加急说明）。

        2026-11-23 审计 P08-02 删除过「默认加急 + 伪造理由」，理由是它硬编码在提交代码里、
        调用方无法覆盖。这里改成配置 + 显式字段，行为回到业务要的样子，但不再是隐式伪造。
        """
        from asgiref.sync import sync_to_async

        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import URGENT_MEMO_DEFAULT

        try:
            from apps.core.config.utils import get_system_config_value

            raw = await sync_to_async(get_system_config_value, thread_sensitive=True)(
                "OA_FILING_DEFAULT_IS_EMERGENCY", "1"
            )
            memo = await sync_to_async(get_system_config_value, thread_sensitive=True)(
                "OA_FILING_DEFAULT_URGENT_MEMO", URGENT_MEMO_DEFAULT
            )
        except (OSError, ConnectionError, RuntimeError, ValueError, TypeError, KeyError) as exc:  # 配置读失败不阻断立案
            logger.warning("读取立案加急默认配置失败，回落到默认值: %s", exc)
            return "1", URGENT_MEMO_DEFAULT

        flag = "1" if str(raw).strip().lower() in {"1", "true", "yes", "y", "是"} else "0"
        return flag, (str(memo) if flag == "1" else "")

    async def _resolve_project_case(self, *, case_model: Any, contract: Any) -> Any | None:
        """项目级建卷时挑出「代表这一张卷的案件」；返回 None 表示委托下确实没有案件。

        OA 的卷是**一个委托一张**，但立案表单仍要求填阶段与代理何方，所以项目级提交
        优先落到某个具体案件上；委托下没有案件时由 `_map_contract_stage` 从合同推导。

        选取规则（可预测优先）：
        1. 只有一个案件 → 就是它；
        2. 多个案件 → 取合同代理阶段里**最靠前**的那个阶段对应的案件（同一个委托
           一审+二审共用一个卷，阶段取起始审级），再不行取最早建的。
        """
        cases = [c async for c in case_model.objects.filter(contract_id=contract.id).order_by("id")]
        if not cases:
            return None
        if len(cases) == 1:
            return cases[0]

        stages = [str(s) for s in (getattr(contract, "representation_stages", None) or [])]
        chosen = cases[0]
        for stage in stages:
            matched = next((c for c in cases if getattr(c, "current_stage", None) == stage), None)
            if matched is not None:
                chosen = matched
                break
        logger.info(
            "项目级建卷：委托下有 %d 个案件，按代理阶段 %s 取 case=%s",
            len(cases),
            stages or "（未填）",
            getattr(chosen, "id", None),
        )
        return chosen

    def _map_case_stage(self, case: Any) -> str:
        """案件阶段 → OA stage_id。"""
        category = self._map_case_category(case)
        if category in ("01", "02"):
            return ""
        return map_stage_code(category, getattr(case, "current_stage", None))

    def _map_contract_stage(self, contract: Any, category: str) -> str:
        """无案件时从合同推导 OA stage_id。

        优先取合同勾选的第一项代理阶段（一个委托勾多个审级时，OA 卷取起始审级）；
        未勾选时从合同名称里找阶段关键词（如「侦查阶段」）；仍无线索则取该类型
        默认起始审级。只影响 OA 草稿的默认值，用户可在 OA 里改。
        """
        if category in ("01", "02"):
            return ""
        stages = [str(s) for s in (getattr(contract, "representation_stages", None) or [])]
        if stages:
            return map_stage_code(category, stages[0])
        inferred = infer_stage_code_from_text(str(getattr(contract, "name", "") or ""))
        if inferred:
            logger.info(
                "合同未勾选代理阶段，按名称推断阶段: contract=%s stage=%s",
                getattr(contract, "id", None),
                inferred,
            )
            return map_stage_code(category, inferred)
        return map_stage_code(category, None)

    async def _async_map_which_side(self, case: Any, contract_id: int) -> str:
        """从我方当事人诉讼地位推断代理何方（按阶段映射，见 _WHICH_SIDE_* 注释）。"""
        case_party_model = django_apps.get_model("cases", "CaseParty")
        contract_party_model = django_apps.get_model("contracts", "ContractParty")
        our_client_ids = {
            cid
            async for cid in contract_party_model.objects.filter(contract_id=contract_id, role="PRINCIPAL")
            .values_list("client_id", flat=True)
            .aiterator()
        }
        party = await case_party_model.objects.filter(case=case, client_id__in=our_client_ids).afirst()
        return map_which_side_value(getattr(party, "legal_status", None) or "", self._map_case_stage(case))

    async def _async_map_legal_position(self, contract_party: Any, case: Any) -> str:
        """对方当事人诉讼地位 → OA 法律地位值（限本案当事人的诉讼地位，保守映射）。"""
        case_party_model = django_apps.get_model("cases", "CaseParty")
        case_party = await case_party_model.objects.filter(case=case, client_id=contract_party.client_id).afirst()
        status = getattr(case_party, "legal_status", None) or ""
        return _CONFLICT_RELATION_BY_STATUS.get(status, "02")

    def _map_fee_mode(self, contract: Any) -> str:
        """收费模式 → OA rec_type。"""
        mapping: dict[str | None, str] = {
            "FIXED": "01",
            "SEMI_RISK": "02",
            "FULL_RISK": "02",
            "CUSTOM": "01",
        }
        return mapping.get(contract.fee_mode, "01")

    async def _resolve_kindtype_sed(self, *, kindtype: str, cause_text: str) -> str:
        """运行时拉取业务子类选项并按案由匹配（ProCategoryGetList level=2）。

        子类清单无法离线枚举（随 OA 数据变动），运行时按 kindtype 拉取后用
        子类名称（去「纠纷/争议」后缀的核心词）匹配案由文本，长名优先；
        唯一选项直接采用，多选项未命中返回空串由用户在 OA 手选。
        失败不阻断立案。
        """
        if not kindtype:
            return ""
        import re as _re

        data = await self._fetch_kindtype_sed_options(kindtype)
        if not data:
            return ""
        if len(data) == 1:
            return str(data[0].get("id") or "")

        def _core(name: str) -> str:
            return _re.sub(r"(纠纷|争议|案件案由)$", "", name) or name

        for item in sorted(data, key=lambda d: len(str(d.get("sc_name") or "")), reverse=True):
            name = str(item.get("sc_name") or "")
            if name and (name in cause_text or _core(name) in cause_text):
                return str(item.get("id") or "")
        return ""

    async def _fetch_kindtype_sed_options(self, kindtype: str) -> list[dict[str, Any]]:
        """拉取业务子类选项；会话经 JtnSessionManager 统一无感自愈（含飞连一键登录）。

        非空结果缓存 24h（同一 kindtype 的字典随 OA 数据极少变动），避免每次立案
        都重复拉取 ProCategoryGetList；空结果不缓存，防止短暂抖动把空列表钉一天。
        """
        cache_key = _PRO_CATEGORY_CACHE_KEY_TEMPLATE.format(kindtype=kindtype)
        cached = cache.get(cache_key)
        if isinstance(cached, list) and cached:
            return [item for item in cached if isinstance(item, dict)]

        import httpx

        from apps.oa_filing.services.oa_scripts.jtn.filing.constants import _PRO_CATEGORY_LIST_URL
        from apps.oa_filing.services.oa_scripts.jtn.http_session import build_client, is_login_url, is_sso_gateway_url
        from apps.oa_filing.services.oa_scripts.jtn.session_manager import (
            _DEFAULT_PROBE_URL,
            JtnSessionManager,
            default_session_is_ready,
        )

        manager = JtnSessionManager(self._auth, account=self._account, password=self._password)
        try:
            cookies = await manager.resolve_http_cookies()
        except (httpx.HTTPError, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.warning("业务子类选项拉取失败（会话不可用，留空由用户手选）: kindtype=%s err=%s", kindtype, exc)
            return []
        if not cookies:
            return []
        try:
            async with build_client(cookies=cookies, timeout=15) as client:
                for _round in range(2):
                    try:
                        response = await client.post(_PRO_CATEGORY_LIST_URL, data={"level": "2", "pid": kindtype})
                    except (httpx.HTTPError, OSError, ValueError, TypeError):
                        return []
                    if is_sso_gateway_url(response.url) or is_login_url(response.url):
                        try:
                            await manager.ensure_client_session(
                                client, probe_url=_DEFAULT_PROBE_URL, is_ready=default_session_is_ready
                            )
                        except (httpx.HTTPError, OSError, RuntimeError, ValueError, TypeError, KeyError):
                            return []
                        continue
                    try:
                        payload = response.json()
                    except ValueError:
                        continue
                    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                        options = [item for item in payload["data"] if isinstance(item, dict)]
                        if options:
                            cache.set(cache_key, options, timeout=_PRO_CATEGORY_CACHE_TTL_SECONDS)
                        return options
                    return []
        except (httpx.HTTPError, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            logger.warning("业务子类选项拉取失败（留空由用户手选）: kindtype=%s", kindtype, exc_info=True)
        return []

    def _map_kindtype(self, category: str, principal_parties: list[Any], cause_text: str = "") -> tuple[str, str]:
        """业务种类一级/二级。

        民事（03）按案由关键词映射 KindType03_xx，二级子类由
        _resolve_kindtype_sed 运行时拉取匹配；非诉（01/02）按委托方类型。

        业务种类是 OA 必填项：民事案由未命中任何关键词时兜底「合同、无因管理、
        不当得利纷争」(KindType03_04)——民事诉讼绝大多数为合同/债权类，且该兜底
        只影响一级分类（用户可在 OA 页手改），优于留空卡住立案。
        """
        if category == "03":
            for keyword, code in _CIVIL_KINDTYPE_RULES:
                if keyword in cause_text:
                    return code, ""
            logger.warning("民事案由未命中业务种类关键词，兜底合同类: cause_text=%s", cause_text)
            return "KindType03_04", ""
        if category not in ("01", "02"):
            return "", ""
        has_natural = any(
            getattr(p, "client", None) and getattr(p.client, "client_type", "") == "natural" for p in principal_parties
        )
        if category == "01":
            return ("KindType01_05", "") if has_natural else ("KindType01_01", "KindType01_0103")
        return ("KindType02_05", "") if has_natural else ("KindType02_01", "")
