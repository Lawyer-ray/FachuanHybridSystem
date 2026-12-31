"""金诚同达 OA 适配器。

实现 FilingAdapter / StampAdapter / ArchiveAdapter / CaseImportAdapter / ClientImportAdapter，
包含所有 JTN 特有的字段映射、数据组装和脚本调度逻辑。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

import httpx
from django.apps import apps as django_apps
from django.core.cache import cache

from apps.core.services.browser import BrowserSessionHandle, close_browser_session

if TYPE_CHECKING:
    from apps.oa_filing.services.oa_data_models import OAListCaseCandidate

# 保持"打开并留给用户操作"的浏览器会话存活，防止 GC 回收。
# 每个元素是浏览器工厂返回的 BrowserSessionHandle（长生命周期会话句柄）。
_active_browser_sessions: list[BrowserSessionHandle] = []

# 半自动浏览器开着时，framenavigated 事件轻量防抖回写 cookies 的最小间隔（秒）
_SESSION_COOKIE_SAVE_DEBOUNCE_SECONDS = 30.0

# OA 业务种类/子类/细目字典（ProCategoryGetList level=2/3）缓存 TTL：24 小时。
# 仅缓存非空结果，避免短暂网络抖动把空列表钉满一天。
_PRO_CATEGORY_CACHE_TTL_SECONDS = 86400
_PRO_CATEGORY_CACHE_KEY_TEMPLATE = "jtn:pro_category:l{level}:{pid}"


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
    ConflictQueryAdapter,
    FilingAdapter,
    SessionRefreshAdapter,
    SsoLoginAdapter,
    StampAdapter,
)
from apps.oa_filing.services.exceptions import ScriptExecutionError

logger = logging.getLogger("apps.oa_filing.jtn_adapter")

# OA「代理何方」选项随案件阶段变化（WhichSideGetList 逐阶段实测枚举）：
# - 民商事（03xx）/仲裁（06/07）实测于 2026-10-11：
#   一审族（0301/0306/0311/0312/0313）= 01原告/02被告/09第三人；
#   二审再审族（0302/0303/0305/0307）= 03上诉人/04被上诉人/21原审原告/22原审被告/23原审第三人；
#   仲裁执行申诉族（0304/0308/0309/0314）= 05申请人/06被申请人；
#   0310 申请再审=再审族+申请人族混合；0315 全量；06/07 仲裁/涉外=05/06/09。
# - 行政（0401~0412）实测于 2026-12-28：全部阶段同为 01原告/02被告/03上诉人/04被上诉人/21原审原告/22原审被告/23原审第三人。
# - 刑事（0500~0513 及附带民）实测于 2026-12-28：
#   0500 自诉=12自诉人/13被告人；0501 侦查 & 0502 审查起诉=10犯罪嫌疑人/27受害人/28证人；
#   0503 一审=13被告人/27受害人/28证人；0504 二审=03上诉人/27受害人/28证人；
#   0507 重审一审=13/27；0508 重审二审=03/27；0509 申诉=07申诉人/27受害人；
#   0510 提审 & 0512 再审一审=25原审被告人/27受害人；0511 死刑复核=13被告人；
#   0513 再审二审=26原审上诉人/27受害人；附带民见下方明细。
_ADMIN_WHICH_SIDE_OPTIONS = frozenset({"01", "02", "03", "04", "21", "22", "23"})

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
    "0401": _ADMIN_WHICH_SIDE_OPTIONS,
    "0402": _ADMIN_WHICH_SIDE_OPTIONS,
    "0403": _ADMIN_WHICH_SIDE_OPTIONS,
    "0404": _ADMIN_WHICH_SIDE_OPTIONS,
    "0405": _ADMIN_WHICH_SIDE_OPTIONS,
    "0406": _ADMIN_WHICH_SIDE_OPTIONS,
    "0407": _ADMIN_WHICH_SIDE_OPTIONS,
    "0408": _ADMIN_WHICH_SIDE_OPTIONS,
    "0409": _ADMIN_WHICH_SIDE_OPTIONS,
    "0410": _ADMIN_WHICH_SIDE_OPTIONS,
    "0411": _ADMIN_WHICH_SIDE_OPTIONS,
    "0412": _ADMIN_WHICH_SIDE_OPTIONS,
    "0500": frozenset({"12", "13"}),
    "0501": frozenset({"10", "27", "28"}),
    "0502": frozenset({"10", "27", "28"}),
    "0503": frozenset({"13", "27", "28"}),
    "0504": frozenset({"03", "27", "28"}),
    "050405": frozenset({"10", "27"}),
    "050406": frozenset({"10", "27"}),
    "0505": frozenset({"01", "02", "24"}),
    "0506": frozenset({"03", "04"}),
    "050605": frozenset({"01", "02"}),
    "050606": frozenset({"03", "04"}),
    "0507": frozenset({"13", "27"}),
    "0508": frozenset({"03", "27"}),
    "0509": frozenset({"07", "27"}),
    "0510": frozenset({"25", "27"}),
    "0511": frozenset({"13"}),
    "0512": frozenset({"25", "27"}),
    "0513": frozenset({"26", "27"}),
    "06": frozenset({"05", "06", "09"}),
    "07": frozenset({"05", "06", "09"}),
}

# 诉讼地位 → 按优先级排列的 OA 代理何方候选码：
# 按目标阶段实测选项表取首个命中的候选，既保证民商事「劳动仲裁被申请人不会被填成一审原告」，
# 也保证刑事各阶段准确落位（侦查/审查起诉→10犯罪嫌疑人、一审→13被告人、二审→03上诉人、
# 申诉→07申诉人、再审一审/提审→25原审被告人、再审二审→26原审上诉人、被害人→27受害人/12自诉人）。
_WHICH_SIDE_BY_STATUS: dict[str, tuple[str, ...]] = {
    "plaintiff": ("01", "05", "12", "24", "27"),
    "defendant": ("02", "06", "13", "10", "25", "03", "07", "26"),
    "third": ("09",),
    "applicant": ("01", "05", "07"),
    "respondent": ("02", "06"),
    "appellant": ("03", "05", "26"),
    "appellee": ("04", "06"),
    "orig_plaintiff": ("21", "05", "01"),
    "orig_defendant": ("22", "06", "25", "02"),
    "orig_third": ("23", "09"),
    "criminal_defendant": ("10", "13", "03", "07", "25", "26", "02", "04"),
    "victim": ("27", "12", "01", "03"),
    "witness": ("28",),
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

    OA 的选项随阶段变化（执行/仲裁是 05申请人/06被申请人，刑事侦查是 10犯罪嫌疑人/27受害人/28证人），
    顺序：按候选优先级命中该阶段实测选项 → 该阶段含 01 用 01 → 最小可用值。
    阶段不在实测选项表内时返回空串，由用户在 OA 页手选：绝不凭空把未知阶段填成 01。
    """
    options = _WHICH_SIDE_OPTIONS_BY_STAGE.get(stage, frozenset())
    candidates = _WHICH_SIDE_BY_STATUS.get(str(legal_status or ""), ())
    if options:
        for code in candidates:
            if code in options:
                return code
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


# 刑事案件无显式诉讼地位时，从案名/案由与当事人结构推导「辩护/会见方 vs 控告/被害方 vs 证人」：
_CRIMINAL_DEFENSE_KEYWORDS: tuple[str, ...] = (
    "辩护",
    "会见",
    "取保候审",
    "取保",
    "犯罪嫌疑人",
    "被告人",
    "无罪",
    "缓刑",
    "量刑",
    "减刑",
    "假释",
)
_CRIMINAL_VICTIM_KEYWORDS: tuple[str, ...] = (
    "控告",
    "报案",
    "被害人",
    "受害人",
    "刑事自诉",
    "自诉人",
    "附带民事",
)


def infer_criminal_legal_status(
    cause_text: str,
    *,
    has_beneficiary: bool = False,
    has_opposing: bool = False,
) -> str:
    """刑事案件无显式 CaseParty.legal_status 时，按文本线索与当事人结构推导诉讼地位。

    - 含控告/报案/被害人/受害人/自诉等关键词且无辩护/会见关键词 → victim（受害人/自诉人）；
    - 有对方当事人（OPPOSING）且无受益人、无辩护/会见关键词 → victim（刑事辩护不设对方当事人）；
    - 显式提及「证人」且无受益人 → witness；
    - 其余（有受益人 / 含会见辩护 / 涉嫌某罪默认辩护）→ criminal_defendant（侦查→10犯罪嫌疑人，一审→13被告人）。
    """
    text = str(cause_text or "")
    has_defense_kw = any(kw in text for kw in _CRIMINAL_DEFENSE_KEYWORDS)
    has_victim_kw = any(kw in text for kw in _CRIMINAL_VICTIM_KEYWORDS)
    if has_victim_kw and not has_defense_kw:
        return "victim"
    if has_opposing and not has_beneficiary and not has_defense_kw:
        return "victim"
    if "证人" in text and not has_beneficiary and not has_defense_kw:
        return "witness"
    return "criminal_defendant"


# 刑事合同名称中常见「委托人与犯罪嫌疑人/受益人关系」词表（长词优先，避免「实际控制人」被短词截断）。
_CRIMINAL_RELATION_TERMS: tuple[str, ...] = (
    "实际控制人",
    "法定代表人",
    "外祖父",
    "外祖母",
    "近亲属",
    "实控人",
    "父亲",
    "母亲",
    "丈夫",
    "妻子",
    "配偶",
    "儿子",
    "女儿",
    "哥哥",
    "弟弟",
    "姐姐",
    "妹妹",
    "兄长",
    "兄弟",
    "姐妹",
    "岳父",
    "岳母",
    "公公",
    "婆婆",
    "儿媳",
    "女婿",
    "叔叔",
    "伯父",
    "舅舅",
    "姑姑",
    "阿姨",
    "堂兄",
    "堂弟",
    "表兄",
    "表弟",
    "祖父",
    "祖母",
    "孙子",
    "孙女",
    "亲属",
    "家属",
    "股东",
    "员工",
    "同事",
    "朋友",
)
_CRIMINAL_RELATION_PATTERN = re.compile(
    r"(?:就其|为其|代其|替其|代理其|帮其|因|其)\s*(" + "|".join(_CRIMINAL_RELATION_TERMS) + r")"
)


def infer_criminal_party_fields(
    contract_name: str,
    *,
    principals: list[Any],
    beneficiaries: list[Any],
    which_side: str,
    principal_relations: list[str] | None = None,
) -> tuple[str, str]:
    """推导刑事案件 OA 专属字段：(project_fzxyr 姓名, project_wtr_relation 与委托人关系)。

    1. 合同有受益人（BENEFICIARY，即被羁押/被辩护的犯罪嫌疑人/被告人）：
       姓名取受益人姓名；关系优先用结构性字段 ContractParty.relation（PRINCIPAL 当事人
       与嫌疑人/被告人的关系，如「女儿」），为空才回退从合同名称中的「就其父亲/为其配偶/...」
       或紧邻受益人姓名处提取；若受益人即委托人本人则填「本人」；无线索则留空不编造。
    2. 无受益人且代理辩护方（非 27受害人/12自诉人/01原告）且委托人为自然人：
       姓名取委托人本人姓名，关系填「本人」。
    3. 其余场景（如企业控告/报案代理受害人且无受益人）返回 ("", "")。
    """
    text = str(contract_name or "")
    principal_names = {str(getattr(c, "name", "") or "").strip() for c in principals}
    principal_names.discard("")

    structured_relations = [
        item.strip() for item in (principal_relations or []) if isinstance(item, str) and item.strip()
    ]

    beneficiary_names = [str(getattr(c, "name", "") or "").strip() for c in beneficiaries if getattr(c, "name", None)]
    if beneficiary_names:
        party_name = "、".join(beneficiary_names)
        if set(beneficiary_names).issubset(principal_names):
            return party_name, "本人"
        if structured_relations:
            return party_name, structured_relations[0]
        match = _CRIMINAL_RELATION_PATTERN.search(text)
        if match:
            return party_name, match.group(1)
        # 兜底：紧贴在受益人姓名前的关系词（如「父亲张某」「配偶李某」）
        for bname in beneficiary_names:
            for term in _CRIMINAL_RELATION_TERMS:
                if f"{term}{bname}" in text:
                    return party_name, term
        return party_name, ""

    if which_side not in {"27", "12", "01"}:
        natural_principals = [
            str(getattr(c, "name", "") or "").strip()
            for c in principals
            if str(getattr(c, "client_type", "") or "") == "natural" and getattr(c, "name", None)
        ]
        if natural_principals:
            return "、".join(natural_principals), "本人"

    return "", ""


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


def resolve_special_case_defaults(category: str) -> tuple[str, str]:
    """OA 立案「特殊案件」取值：仅行政案件（OA 项目类型 category == "04"）选「是」+「涉及行政机关」。

    owner 2026-12-30 明确：触发条件是「行政案件」，不是「再审 / 案件阶段」。
    行政再审只是恰巧是行政案件；其余项目类型一律「否」+ 空原因。
    """
    if str(category or "") == "04":
        # 延迟导入（filing 包 __init__ 会连带加载 playwright 相关模块，与 _resolve_emergency_defaults 同口径）
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import SPECIAL_REASON_ADMINISTRATIVE

        return "1", SPECIAL_REASON_ADMINISTRATIVE
    return "0", ""


# ── 利冲「客户类型」识别 ───────────────────────────────────────
# OA 页面内嵌 jsonCustType：01=企业 02=机关 03=事业单位 04=社会团体 05=其他组织机构 11=自然人。
# 本地 Client.client_type 只有 natural / legal / non_legal_org，没有「机关」枚举，因此
# legal / non_legal_org 需要按统一社会信用代码前缀 + 名称启发式细化（不能全当 01 企业）。

# 统一社会信用代码（18 位）前两位：登记管理部门代码 + 机构类别代码
# 11 机关 / 12 事业单位 / 51 社会团体 / 52 民办非企业单位 / 53 基金会 / 91-93 企业。
_ORG_CUSTOMER_TYPE_BY_CREDIT_PREFIX: dict[str, str] = {
    "11": "02",
    "12": "03",
    "51": "04",
    "52": "04",  # 民办非企业单位（社会服务机构）
    "53": "04",  # 基金会
    "91": "01",
    "92": "01",
    "93": "01",
}

# 先排除的中介机构：律所 / 会所类名称带「所」，不能被裸「所」误判成机关。
_INTERMEDIARY_FIRM_KEYWORDS: tuple[str, ...] = (
    "律师事务所",
    "会计师事务所",
    "评估事务所",
    "税务师事务所",
)

# 机关名称关键词（多字具体词优先，税务局 / 税务所都是行政机关）。
_GOVERNMENT_NAME_KEYWORDS: tuple[str, ...] = (
    "税务局",
    "税务所",
    "人民政府",
    "政府",
    "公安局",
    "公安",
    "司法局",
    "司法",
    "财政局",
    "财政",
    "市场监督管理局",
    "市场监督",
    "法院",
    "检察院",
    "委员会",
    "管理局",
    "派出所",
    "街道办",
    "办事处",
)

# 事业单位名称关键词（须在单字机关后缀「所 / 中心」之前判定，避免研究院 / 中心被错判）。
_PUBLIC_INSTITUTION_KEYWORDS: tuple[str, ...] = (
    "大学",
    "学院",
    "医院",
    "学校",
    "研究院",
    "研究所",
    "中心",
    "科学院",
)

# 社会团体名称关键词。
_SOCIAL_ORG_KEYWORDS: tuple[str, ...] = (
    "协会",
    "学会",
    "商会",
    "基金会",
    "联合会",
    "促进会",
)

# 单字机关后缀：厅 / 局 / 署 / 办 / 处 / 所（中介机构已先排除，研究院已先归事业单位）。
_GOVERNMENT_SUFFIX_KEYWORDS: tuple[str, ...] = ("厅", "局", "署", "办", "处", "所")


def map_conflict_customer_type(client: Any) -> str:
    """本地 client → OA 利冲「客户类型」码（01/02/03/04/05/11）。

    判定顺序：自然人以 client_type 判 11；其余先看 18 位统一社会信用代码前两位；
    无信用代码或前缀未登记时走名称启发式（先排除律所 / 会所类中介机构，
    再依次判机关 → 事业单位 → 社会团体 → 单字机关后缀）；其余兜底 01 企业。
    """
    client_type = str(getattr(client, "client_type", "") or "").strip()
    if client_type == "natural":
        return "11"

    credit_code = str(getattr(client, "id_number", "") or "").strip().upper()
    if len(credit_code) == 18:
        mapped = _ORG_CUSTOMER_TYPE_BY_CREDIT_PREFIX.get(credit_code[:2])
        if mapped:
            return mapped

    name = str(getattr(client, "name", "") or "")
    if any(keyword in name for keyword in _INTERMEDIARY_FIRM_KEYWORDS):
        return "01"
    if "公证处" in name:
        return "05"
    if any(keyword in name for keyword in _GOVERNMENT_NAME_KEYWORDS):
        return "02"
    if any(keyword in name for keyword in _PUBLIC_INSTITUTION_KEYWORDS):
        return "03"
    if any(keyword in name for keyword in _SOCIAL_ORG_KEYWORDS):
        return "04"
    if any(keyword in name for keyword in _GOVERNMENT_SUFFIX_KEYWORDS):
        return "02"
    return "01"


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

# 刑事（category=05）罪名关键词 → (业务种类 KindType05_xx, 业务子类 KindType05_xxxx)。
# 选项清单取自 OA ProCategoryGetList(level=1/2, pid=05 / KindType05_xx)（2026-12-28 实测），
# 与刑法分则十章及各节一一对应；具体罪名排在泛化词之前（如「对非国家工作人员行贿」
# 归第三章第三节妨害公司企业管理秩序罪 0303，绝不能被第八章「行贿」0801 误吞；
# 「合同诈骗」归 0308、「集资/贷款/信用卡/票据/保险诈骗」归 0305，排在第五章「诈骗」0501 前；
# 「走私毒品」归 0607，排在第三章第二节「走私」0302 前）。
_CRIMINAL_KINDTYPE_RULES: tuple[tuple[str, str, str], ...] = (
    # 第三章第三节：妨害对公司、企业的管理秩序罪（须排在第八章受贿/行贿之前）
    ("对非国家工作人员行贿", "KindType05_03", "KindType05_0303"),
    ("非国家工作人员受贿", "KindType05_03", "KindType05_0303"),
    ("对外国公职人员、国际公共组织官员行贿", "KindType05_03", "KindType05_0303"),
    ("虚报注册资本", "KindType05_03", "KindType05_0303"),
    ("虚假出资", "KindType05_03", "KindType05_0303"),
    ("抽逃出资", "KindType05_03", "KindType05_0303"),
    ("欺诈发行", "KindType05_03", "KindType05_0303"),
    ("违规披露", "KindType05_03", "KindType05_0303"),
    ("妨害清算", "KindType05_03", "KindType05_0303"),
    ("虚假破产", "KindType05_03", "KindType05_0303"),
    ("隐匿、故意销毁会计凭证", "KindType05_03", "KindType05_0303"),
    ("非法经营同类营业", "KindType05_03", "KindType05_0303"),
    ("为亲友非法牟利", "KindType05_03", "KindType05_0303"),
    ("背信损害上市公司利益", "KindType05_03", "KindType05_0303"),
    # 第三章第五节：金融诈骗罪（须排在第五章诈骗罪之前）
    ("集资诈骗", "KindType05_03", "KindType05_0305"),
    ("贷款诈骗", "KindType05_03", "KindType05_0305"),
    ("票据诈骗", "KindType05_03", "KindType05_0305"),
    ("金融凭证诈骗", "KindType05_03", "KindType05_0305"),
    ("信用证诈骗", "KindType05_03", "KindType05_0305"),
    ("信用卡诈骗", "KindType05_03", "KindType05_0305"),
    ("有价证券诈骗", "KindType05_03", "KindType05_0305"),
    ("保险诈骗", "KindType05_03", "KindType05_0305"),
    # 第三章第八节：扰乱市场秩序罪（合同诈骗须排在诈骗之前）
    ("合同诈骗", "KindType05_03", "KindType05_0308"),
    ("非法经营", "KindType05_03", "KindType05_0308"),
    ("逃避商检", "KindType05_03", "KindType05_0308"),
    ("串通投标", "KindType05_03", "KindType05_0308"),
    ("强迫交易", "KindType05_03", "KindType05_0308"),
    ("传销", "KindType05_03", "KindType05_0308"),
    ("虚假广告", "KindType05_03", "KindType05_0308"),
    ("损害商业信誉", "KindType05_03", "KindType05_0308"),
    ("提供虚假证明文件", "KindType05_03", "KindType05_0308"),
    ("出具证明文件重大失实", "KindType05_03", "KindType05_0308"),
    ("非法转让、倒卖土地使用权", "KindType05_03", "KindType05_0308"),
    # 第三章第四节：破坏金融管理秩序罪
    ("非法吸收公众存款", "KindType05_03", "KindType05_0304"),
    ("骗取贷款", "KindType05_03", "KindType05_0304"),
    ("高利转贷", "KindType05_03", "KindType05_0304"),
    ("洗钱", "KindType05_03", "KindType05_0304"),
    ("内幕交易", "KindType05_03", "KindType05_0304"),
    ("操纵证券", "KindType05_03", "KindType05_0304"),
    ("伪造货币", "KindType05_03", "KindType05_0304"),
    ("妨害信用卡管理", "KindType05_03", "KindType05_0304"),
    ("违法发放贷款", "KindType05_03", "KindType05_0304"),
    # 第三章第六节：危害税收征管罪
    ("虚开增值税", "KindType05_03", "KindType05_0306"),
    ("虚开发票", "KindType05_03", "KindType05_0306"),
    ("逃税", "KindType05_03", "KindType05_0306"),
    ("偷税", "KindType05_03", "KindType05_0306"),
    ("抗税", "KindType05_03", "KindType05_0306"),
    ("骗取出口退税", "KindType05_03", "KindType05_0306"),
    ("非法出售增值税", "KindType05_03", "KindType05_0306"),
    # 第三章第七节：侵犯知识产权罪
    ("假冒注册商标", "KindType05_03", "KindType05_0307"),
    ("销售假冒注册商标", "KindType05_03", "KindType05_0307"),
    ("侵犯著作权", "KindType05_03", "KindType05_0307"),
    ("侵犯商业秘密", "KindType05_03", "KindType05_0307"),
    ("假冒专利", "KindType05_03", "KindType05_0307"),
    # 第三章第一节：生产、销售伪劣商品罪
    ("伪劣产品", "KindType05_03", "KindType05_0301"),
    ("伪劣商品", "KindType05_03", "KindType05_0301"),
    ("生产、销售假药", "KindType05_03", "KindType05_0301"),
    ("生产、销售劣药", "KindType05_03", "KindType05_0301"),
    ("有毒、有害食品", "KindType05_03", "KindType05_0301"),
    ("不符合安全标准的食品", "KindType05_03", "KindType05_0301"),
    # 第六章第七节：毒品罪（须排在第三章走私罪之前）
    ("走私毒品", "KindType05_06", "KindType05_0607"),
    ("贩卖毒品", "KindType05_06", "KindType05_0607"),
    ("运输毒品", "KindType05_06", "KindType05_0607"),
    ("制造毒品", "KindType05_06", "KindType05_0607"),
    ("非法持有毒品", "KindType05_06", "KindType05_0607"),
    ("容留他人吸毒", "KindType05_06", "KindType05_0607"),
    ("毒品", "KindType05_06", "KindType05_0607"),
    # 第三章第二节：走私罪
    ("走私", "KindType05_03", "KindType05_0302"),
    # 第八章：贪污贿赂罪
    ("贪污", "KindType05_08", "KindType05_0801"),
    ("挪用公款", "KindType05_08", "KindType05_0801"),
    ("利用影响力受贿", "KindType05_08", "KindType05_0801"),
    ("对有影响力的人行贿", "KindType05_08", "KindType05_0801"),
    ("单位受贿", "KindType05_08", "KindType05_0801"),
    ("单位行贿", "KindType05_08", "KindType05_0801"),
    ("对单位行贿", "KindType05_08", "KindType05_0801"),
    ("介绍贿赂", "KindType05_08", "KindType05_0801"),
    ("受贿", "KindType05_08", "KindType05_0801"),
    ("行贿", "KindType05_08", "KindType05_0801"),
    ("巨额财产来源不明", "KindType05_08", "KindType05_0801"),
    # 第九章：渎职罪
    ("滥用职权", "KindType05_09", "KindType05_0901"),
    ("玩忽职守", "KindType05_09", "KindType05_0901"),
    ("徇私枉法", "KindType05_09", "KindType05_0901"),
    ("徇私舞弊", "KindType05_09", "KindType05_0901"),
    ("渎职", "KindType05_09", "KindType05_0901"),
    # 第五章：侵犯财产罪
    ("职务侵占", "KindType05_05", "KindType05_0501"),
    ("挪用资金", "KindType05_05", "KindType05_0501"),
    ("抢劫", "KindType05_05", "KindType05_0501"),
    ("盗窃", "KindType05_05", "KindType05_0501"),
    ("诈骗", "KindType05_05", "KindType05_0501"),
    ("抢夺", "KindType05_05", "KindType05_0501"),
    ("敲诈勒索", "KindType05_05", "KindType05_0501"),
    ("侵占", "KindType05_05", "KindType05_0501"),
    ("故意毁坏财物", "KindType05_05", "KindType05_0501"),
    ("破坏生产经营", "KindType05_05", "KindType05_0501"),
    ("拒不支付劳动报酬", "KindType05_05", "KindType05_0501"),
    # 第四章：侵犯公民人身权利、民主权利罪
    ("故意杀人", "KindType05_04", "KindType05_0401"),
    ("过失致人死亡", "KindType05_04", "KindType05_0401"),
    ("故意伤害", "KindType05_04", "KindType05_0401"),
    ("过失致人重伤", "KindType05_04", "KindType05_0401"),
    ("强奸", "KindType05_04", "KindType05_0401"),
    ("强制猥亵", "KindType05_04", "KindType05_0401"),
    ("猥亵儿童", "KindType05_04", "KindType05_0401"),
    ("非法拘禁", "KindType05_04", "KindType05_0401"),
    ("绑架", "KindType05_04", "KindType05_0401"),
    ("拐卖", "KindType05_04", "KindType05_0401"),
    ("侵犯公民个人信息", "KindType05_04", "KindType05_0401"),
    ("非法侵入住宅", "KindType05_04", "KindType05_0401"),
    ("侮辱", "KindType05_04", "KindType05_0401"),
    ("诽谤", "KindType05_04", "KindType05_0401"),
    ("重婚", "KindType05_04", "KindType05_0401"),
    ("虐待", "KindType05_04", "KindType05_0401"),
    ("遗弃", "KindType05_04", "KindType05_0401"),
    # 第二章：危害公共安全罪
    ("交通肇事", "KindType05_02", "KindType05_0201"),
    ("危险驾驶", "KindType05_02", "KindType05_0201"),
    ("重大责任事故", "KindType05_02", "KindType05_0201"),
    ("危险作业", "KindType05_02", "KindType05_0201"),
    ("放火", "KindType05_02", "KindType05_0201"),
    ("爆炸", "KindType05_02", "KindType05_0201"),
    ("投放危险物质", "KindType05_02", "KindType05_0201"),
    ("以危险方法危害公共安全", "KindType05_02", "KindType05_0201"),
    ("非法持有枪支", "KindType05_02", "KindType05_0201"),
    ("失火", "KindType05_02", "KindType05_0201"),
    # 第六章：妨害社会管理秩序罪（各节）
    ("伪证", "KindType05_06", "KindType05_0602"),
    ("妨害作证", "KindType05_06", "KindType05_0602"),
    ("帮助毁灭、伪造证据", "KindType05_06", "KindType05_0602"),
    ("窝藏", "KindType05_06", "KindType05_0602"),
    ("包庇", "KindType05_06", "KindType05_0602"),
    ("掩饰、隐瞒犯罪所得", "KindType05_06", "KindType05_0602"),
    ("拒不执行判决", "KindType05_06", "KindType05_0602"),
    ("虚假诉讼", "KindType05_06", "KindType05_0602"),
    ("偷越国", "KindType05_06", "KindType05_0603"),
    ("盗掘古墓葬", "KindType05_06", "KindType05_0604"),
    ("倒卖文物", "KindType05_06", "KindType05_0604"),
    ("妨害传染病防治", "KindType05_06", "KindType05_0605"),
    ("非法行医", "KindType05_06", "KindType05_0605"),
    ("污染环境", "KindType05_06", "KindType05_0606"),
    ("非法采矿", "KindType05_06", "KindType05_0606"),
    ("非法占用农用地", "KindType05_06", "KindType05_0606"),
    ("盗伐林木", "KindType05_06", "KindType05_0606"),
    ("滥伐林木", "KindType05_06", "KindType05_0606"),
    ("非法捕捞", "KindType05_06", "KindType05_0606"),
    ("非法狩猎", "KindType05_06", "KindType05_0606"),
    ("危害珍贵、濒危野生动物", "KindType05_06", "KindType05_0606"),
    ("卖淫", "KindType05_06", "KindType05_0608"),
    ("淫秽物品", "KindType05_06", "KindType05_0609"),
    ("妨害公务", "KindType05_06", "KindType05_0601"),
    ("袭警", "KindType05_06", "KindType05_0601"),
    ("寻衅滋事", "KindType05_06", "KindType05_0601"),
    ("聚众斗殴", "KindType05_06", "KindType05_0601"),
    ("开设赌场", "KindType05_06", "KindType05_0601"),
    ("赌博", "KindType05_06", "KindType05_0601"),
    ("帮助信息网络犯罪活动", "KindType05_06", "KindType05_0601"),
    ("帮信", "KindType05_06", "KindType05_0601"),
    ("非法利用信息网络", "KindType05_06", "KindType05_0601"),
    ("非法侵入计算机", "KindType05_06", "KindType05_0601"),
    ("破坏计算机", "KindType05_06", "KindType05_0601"),
    ("黑社会", "KindType05_06", "KindType05_0601"),
    ("伪造国家机关", "KindType05_06", "KindType05_0601"),
    ("伪造公司", "KindType05_06", "KindType05_0601"),
    ("伪造、冒用合同专用章", "KindType05_06", "KindType05_0601"),
    ("伪造印章", "KindType05_06", "KindType05_0601"),
    ("招摇撞骗", "KindType05_06", "KindType05_0601"),
    # 第一章 / 第七章 / 第十章
    ("间谍", "KindType05_01", "KindType05_0101"),
    ("颠覆国家政权", "KindType05_01", "KindType05_0101"),
    ("危害国家安全", "KindType05_01", "KindType05_0101"),
    ("危害国防利益", "KindType05_07", "KindType05_0701"),
    ("冒充军人", "KindType05_07", "KindType05_0701"),
    ("军人违反职责", "KindType05_10", "KindType05_1001"),
)

# 行政（category=04）案由关键词 → KindType04_xx（2026-12-28 ProCategoryGetList 实测）
_ADMIN_KINDTYPE_RULES: tuple[tuple[str, str], ...] = (
    ("行政处罚", "KindType04_01"),
    ("罚款", "KindType04_01"),
    ("行政强制", "KindType04_02"),
    ("强拆", "KindType04_02"),
    ("强制拆除", "KindType04_02"),
    ("行政许可", "KindType04_03"),
    ("行政确权", "KindType04_04"),
    ("工伤认定", "KindType04_04"),
    ("征收", "KindType04_05"),
    ("征用", "KindType04_05"),
    ("拆迁", "KindType04_05"),
    ("不作为", "KindType04_06"),
    ("履行法定职责", "KindType04_06"),
)

# 仲裁（category=06）关键词 → KindType06_xx（2026-12-28 ProCategoryGetList 实测）
_ARBITRATION_KINDTYPE_RULES: tuple[tuple[str, str], ...] = (
    ("劳动", "KindType06_01"),
    ("人事争议", "KindType06_01"),
    ("国际商事仲裁裁决承认", "KindType06_05"),
    ("承认及执行", "KindType06_05"),
    ("强制执行", "KindType06_04"),
    ("国际仲裁", "KindType06_03"),
    ("涉外", "KindType06_03"),
    ("仲裁", "KindType06_02"),
)


class JTNAdapter(
    FilingAdapter,
    StampAdapter,
    ArchiveAdapter,
    ConflictCheckAdapter,
    ConflictQueryAdapter,
    CaseImportAdapter,
    CaseGuidLookupAdapter,
    ClientImportAdapter,
    SessionRefreshAdapter,
    SsoLoginAdapter,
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
        # 合同 OA 同步按名称检索复用的脚本实例（首次调用时懒创建，close 后清空）。
        self._name_search_script: Any = None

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

        # ── 受益人（BENEFICIARY，刑事案件中的犯罪嫌疑人/被告人）与对方当事人（OPPOSING） ──
        beneficiary_parties = [
            p
            async for p in contract_party_model.objects.filter(contract_id=contract_id, role="BENEFICIARY")
            .select_related("client")
            .aiterator()
        ]
        opposing_parties = [
            p
            async for p in contract_party_model.objects.filter(contract_id=contract_id, role="OPPOSING")
            .select_related("client")
            .aiterator()
        ]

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
            # 民事/刑事案由用于业务种类与地位映射；案由缺失时用案件名称或合同名称兜底
            cause_text = (
                str(getattr(case, "cause_of_action", "") or "")
                or str(getattr(case, "name", "") or "")
                or str(contract.name or "")
            )
            which_side = await self._async_map_which_side(
                case,
                contract_id,
                category=category,
                cause_text=cause_text,
                has_beneficiary=bool(beneficiary_parties),
                has_opposing=bool(opposing_parties),
            )
            start_date = str(case.start_date) if case.start_date else ""
        else:
            # 诉讼/仲裁项目还没建案件（如刑事侦查阶段委托会见，合同下暂无案件卡）时
            # 也必须能立案：项目类型按合同 case_type 映射（criminal→05，绝不回落
            # 顾问 01），阶段取合同勾选的首个代理阶段 / 名称关键词 / 类型默认起始审级，
            # 代理何方按实测阶段选项表 + 刑事辩护/控告线索推导。
            # OA 提交的是草稿，用户可在「我的申请列表」里改阶段与地位，不能因为
            # 系统里还没建案件就整单拒绝。
            category = self._map_contract_category(contract)
            stage = self._map_contract_stage(contract, category)
            cause_text = str(contract.name or "")
            if category == "05":
                inferred_status = infer_criminal_legal_status(
                    cause_text,
                    has_beneficiary=bool(beneficiary_parties),
                    has_opposing=bool(opposing_parties),
                )
                which_side = map_which_side_value(inferred_status, stage)
            else:
                which_side = map_which_side_value("", stage) if stage else "01"
            start_date = str(contract.start_date) if contract.start_date else ""

        kindtype, kindtype_sed = self._map_kindtype(category, principal_parties, cause_text=cause_text)
        if kindtype and not kindtype_sed:
            kindtype_sed = await self._resolve_kindtype_sed(kindtype=kindtype, cause_text=cause_text)
        kindtype_thr = ""
        if category == "05" and kindtype_sed:
            kindtype_thr = await self._resolve_kindtype_thr(kindtype_sed=kindtype_sed, cause_text=cause_text)
        criminal_party_name = ""
        criminal_client_relation = ""
        if category == "05":
            criminal_party_name, criminal_client_relation = infer_criminal_party_fields(
                str(contract.name or ""),
                principals=[p.client for p in principal_parties if getattr(p, "client", None)],
                beneficiaries=[p.client for p in beneficiary_parties if getattr(p, "client", None)],
                which_side=which_side,
                principal_relations=[
                    p.relation
                    for p in principal_parties
                    if getattr(p, "client", None) and isinstance(getattr(p, "relation", ""), str)
                ],
            )
        contact_name, contact_phone = map_case_contact(clients)
        is_emergency, urgentmemo = await self._resolve_emergency_defaults()
        is_special, special_reason = resolve_special_case_defaults(category)

        case_info = CaseInfo(
            manager_id="",
            manager_name=manager_name,
            category=category,
            stage=stage,
            which_side=which_side,
            kindtype=kindtype,
            kindtype_sed=kindtype_sed,
            kindtype_thr=kindtype_thr,
            case_name=contract.name,
            case_desc=contract.name,
            start_date=start_date,
            contact_name=contact_name,
            contact_phone=contact_phone,
            is_emergency=is_emergency,
            urgentmemo=urgentmemo,
            is_special=is_special,
            special_reason=special_reason,
            criminal_party_name=criminal_party_name,
            criminal_client_relation=criminal_client_relation,
        )

        # ── 对方当事人（利冲） ──
        conflict_parties: list[ConflictPartyInfo] = []
        for party in opposing_parties:
            c = party.client
            conflict_parties.append(
                ConflictPartyInfo(
                    name=c.name,
                    legal_position=await self._async_map_legal_position(party, case),
                    customer_type=map_conflict_customer_type(c),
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
        amount: str | None = None,
        memo: str = "",
        project_id: str = "",
    ) -> None:
        """打开 OA 开票申请页并预填 普票/金额/备注，保持浏览器打开交给律师核对提交。"""
        from apps.oa_filing.services.oa_scripts.jtn.invoice import JtnInvoiceScript

        script = JtnInvoiceScript(account=str(credential.account), password=str(credential.password))
        session = await script.open_page(oa_case_number, amount=amount, memo=memo, project_id=project_id)
        await _cleanup_stale_sessions()
        self._opened_sessions.append(session)
        _active_browser_sessions.append(session)

    def build_invoice_takeover_hooks(
        self,
        credential: Any,
        *,
        oa_case_number: str = "",
        amount: str | None = None,
        memo: str = "",
        project_id: str = "",
    ) -> tuple[Any, Any]:
        """构造无头接管会话的两个可选钩子：cookie_injector(context) / prepare(page, context)。

        不触库：cookie_injector 只读磁盘缓存 + 纯 HTTP 无感续期；prepare 执行
        登录态失效兜底 → 直达/案号搜索 → 预填（不点保存）。登录态缺失/失效直接
        抛 ``OASessionMissingError``（无头会话绝不阻塞等 180s 扫码）。
        """
        from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_context
        from apps.oa_filing.services.oa_scripts.jtn.invoice import JtnInvoiceScript
        from apps.oa_filing.services.oa_scripts.jtn.invoice.playwright_invoice import (
            _INVOICE_URL,
            OASessionMissingError,
        )
        from apps.oa_filing.services.oa_scripts.jtn.session_manager import fetch_headless_cookies

        account = str(credential.account)
        password = str(credential.password)
        script = JtnInvoiceScript(account=account, password=password)
        auth = script._auth

        async def cookie_injector(context: Any) -> None:
            cached = auth.load_cookies()
            if not cached:
                cached = await fetch_headless_cookies(auth, account=account, password=password, probe_url=_INVOICE_URL)
            if not cached:
                raise OASessionMissingError()
            await inject_to_context(context, cached)

        async def prepare(page: Any, context: Any) -> None:
            if "login" in str(getattr(page, "url", "") or "").lower():
                refreshed = await fetch_headless_cookies(
                    auth, account=account, password=password, probe_url=_INVOICE_URL
                )
                if not refreshed:
                    raise OASessionMissingError()
                await inject_to_context(context, refreshed)
                await page.goto(_INVOICE_URL, wait_until="domcontentloaded", timeout=30_000)
                if "login" in str(getattr(page, "url", "") or "").lower():
                    raise OASessionMissingError()
            await script.prepare_invoice_page(
                page,
                context,
                oa_case_number=oa_case_number,
                amount=amount,
                memo=memo,
                project_id=project_id,
            )

        return cookie_injector, prepare

    def build_archive_takeover_hooks(
        self,
        credential: Any,
        *,
        oa_case_number: str = "",
        description: str = "详见卷宗",
        file_paths: list[str] | None = None,
        project_id: str = "",
    ) -> tuple[Any, Any]:
        """构造归档远程接管会话的两个可选钩子：cookie_injector(context) / prepare(page, context)。

        不触库：cookie_injector 只读磁盘缓存 + 纯 HTTP 无感续期；prepare 执行
        登录态失效兜底 → 直达/案号搜索 → 填小结 → 尝试上传（不点保存）。登录态缺失/失效
        直接抛 ``OASessionMissingError``（无头会话绝不阻塞等 180s 扫码）。
        """
        from apps.oa_filing.services.invoice_prefill import OASessionMissingError
        from apps.oa_filing.services.oa_scripts.jtn.archive import JtnArchiveScript
        from apps.oa_filing.services.oa_scripts.jtn.archive.constants import ARCHIVE_PAGE_URL
        from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_context
        from apps.oa_filing.services.oa_scripts.jtn.session_manager import fetch_headless_cookies

        account = str(credential.account)
        password = str(credential.password)
        script = JtnArchiveScript(account=account, password=password)
        auth = script._auth
        files = list(file_paths or [])

        async def cookie_injector(context: Any) -> None:
            cached = auth.load_cookies()
            if not cached:
                cached = await fetch_headless_cookies(
                    auth, account=account, password=password, probe_url=ARCHIVE_PAGE_URL
                )
            if not cached:
                raise OASessionMissingError()
            await inject_to_context(context, cached)

        async def prepare(page: Any, context: Any) -> None:
            if "login" in str(getattr(page, "url", "") or "").lower():
                refreshed = await fetch_headless_cookies(
                    auth, account=account, password=password, probe_url=ARCHIVE_PAGE_URL
                )
                if not refreshed:
                    raise OASessionMissingError()
                await inject_to_context(context, refreshed)
                await page.goto(ARCHIVE_PAGE_URL, wait_until="domcontentloaded", timeout=30_000)
                if "login" in str(getattr(page, "url", "") or "").lower():
                    raise OASessionMissingError()
            await script.prepare_archive_page(
                page,
                context,
                oa_case_number=oa_case_number,
                description=description,
                file_paths=files,
                project_id=project_id,
            )

        return cookie_injector, prepare

    def build_stamp_takeover_hooks(
        self,
        credential: Any,
        *,
        oa_case_number: str = "",
    ) -> tuple[Any, Any]:
        """构造用印远程接管会话的两个可选钩子：cookie_injector(context) / prepare(page, context)。

        不触库：cookie_injector 只读磁盘缓存 + 纯 HTTP 无感续期；prepare 执行
        登录态失效兜底 → 进用印页 → 搜案 → 填表（不点保存、不上传）。登录态缺失/失效
        直接抛 ``OASessionMissingError``（无头会话绝不阻塞等 180s 扫码）。
        """
        from apps.oa_filing.services.invoice_prefill import OASessionMissingError
        from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_context
        from apps.oa_filing.services.oa_scripts.jtn.session_manager import fetch_headless_cookies
        from apps.oa_filing.services.oa_scripts.jtn.stamp import JtnStampScript
        from apps.oa_filing.services.oa_scripts.jtn.stamp.constants import STAMP_PAGE_URL

        account = str(credential.account)
        password = str(credential.password)
        script = JtnStampScript(account=account, password=password)
        auth = script._auth

        async def cookie_injector(context: Any) -> None:
            cached = auth.load_cookies()
            if not cached:
                cached = await fetch_headless_cookies(
                    auth, account=account, password=password, probe_url=STAMP_PAGE_URL
                )
            if not cached:
                raise OASessionMissingError()
            await inject_to_context(context, cached)

        async def prepare(page: Any, context: Any) -> None:
            if "login" in str(getattr(page, "url", "") or "").lower():
                refreshed = await fetch_headless_cookies(
                    auth, account=account, password=password, probe_url=STAMP_PAGE_URL
                )
                if not refreshed:
                    raise OASessionMissingError()
                await inject_to_context(context, refreshed)
                await page.goto(STAMP_PAGE_URL, wait_until="domcontentloaded", timeout=30_000)
                if "login" in str(getattr(page, "url", "") or "").lower():
                    raise OASessionMissingError()
            await script.prepare_stamp_page(page, context, oa_case_number=oa_case_number)

        return cookie_injector, prepare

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

    # ==================================================================
    # ConflictQueryAdapter（合同利冲 HTTP 直连查询）
    # ==================================================================

    def conflict_name_variants(self, name: str) -> list[str]:
        """当事人名 → 精确检索变体（顺序即优先级）。"""
        from apps.oa_filing.services.oa_scripts.jtn.conflict_check.http_client import name_variants

        return name_variants(name)

    def load_conflict_cookies(self, credential: Any) -> dict[str, str]:
        """读该 OA 账号的利冲登录态 cookies。"""
        from apps.oa_filing.services.oa_scripts.jtn.conflict_check.http_client import load_jtn_cookies

        return load_jtn_cookies(str(credential.account))

    def build_conflict_client(self, cookies: Any) -> Any:
        """按 cookies 构造利冲查询客户端。"""
        from apps.oa_filing.services.oa_scripts.jtn.conflict_check.http_client import JtnConflictClient

        return JtnConflictClient(cookies)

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
    # SsoLoginAdapter（OA 扫码登录）
    # ==================================================================

    async def sso_login_publish_qr(
        self,
        on_qr: Any,
        refresh_event: Any = None,
        abort_event: Any = None,
    ) -> list[dict[str, Any]]:
        """无头扫码登录并把二维码截帧通过 on_qr(png_bytes, note) 推给界面。"""
        return await self._auth.sso_login_publish_qr(on_qr, refresh_event=refresh_event, abort_event=abort_event)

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

    # ------------------------------------------------------------------
    # 合同 OA 同步按名称检索（薄委托给按需复用的 JtnCaseImportScript）
    # ------------------------------------------------------------------

    def _get_name_search_script(self) -> Any:
        if self._name_search_script is None:
            from apps.oa_filing.services.oa_scripts.jtn.case_import import JtnCaseImportScript

            self._name_search_script = JtnCaseImportScript(account=self._account, password=self._password)
        return self._name_search_script

    async def ensure_name_search_ready(self) -> None:
        """预热按名称检索会话（同一适配器实例复用同一个 JtnCaseImportScript）。"""
        await self._get_name_search_script().ensure_name_search_ready()

    async def search_cases_by_name(self, *, contract_name: str, limit: int = 6) -> list[OAListCaseCandidate]:
        """按案件名称查询 OA 列表候选项。"""
        return cast(
            "list[OAListCaseCandidate]",
            await self._get_name_search_script().search_cases_by_name(contract_name=contract_name, limit=limit),
        )

    async def search_case_candidates_via_case_guid(self, keyword: str) -> list[OAListCaseCandidate]:
        """按名称经案件 GUID 链路查询带案号的列表候选项（兜底路径）。"""
        return cast(
            "list[OAListCaseCandidate]",
            await self._get_name_search_script().search_case_candidates_via_case_guid(keyword),
        )

    async def close(self) -> None:
        """关闭复用的按名称检索脚本并清空缓存；未创建时为空操作。"""
        script = self._name_search_script
        if script is None:
            return
        self._name_search_script = None
        await script.close()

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

    async def _async_map_which_side(
        self,
        case: Any,
        contract_id: int,
        *,
        category: str = "",
        cause_text: str = "",
        has_beneficiary: bool = False,
        has_opposing: bool = False,
    ) -> str:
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
        legal_status = getattr(party, "legal_status", None) or ""
        if not legal_status and category == "05":
            legal_status = infer_criminal_legal_status(
                cause_text, has_beneficiary=has_beneficiary, has_opposing=has_opposing
            )
        return map_which_side_value(legal_status, self._map_case_stage(case))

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

        data = await self._fetch_kindtype_sed_options(kindtype)
        if not data:
            return ""
        if len(data) == 1:
            return str(data[0].get("id") or "")

        def _core(name: str) -> str:
            return re.sub(r"(纠纷|争议|案件案由)$", "", name) or name

        for item in sorted(data, key=lambda d: len(str(d.get("sc_name") or "")), reverse=True):
            name = str(item.get("sc_name") or "")
            if name and (name in cause_text or _core(name) in cause_text):
                return str(item.get("id") or "")
        return ""

    async def _resolve_kindtype_thr(self, *, kindtype_sed: str, cause_text: str) -> str:
        """运行时拉取业务子类细目并按罪名匹配（ProCategoryGetList level=3，刑事案件使用）。

        先按完整罪名/去「罪」字核心词做最长优先匹配（如「对非国家工作人员行贿罪」→
        KindType05_0303009）；未命中返回空串由用户在 OA 页手选，不盲猜罪名。
        """
        if not kindtype_sed or not cause_text:
            return ""
        data = await self._fetch_pro_category_options(level="3", pid=kindtype_sed)
        if not data:
            return ""
        if len(data) == 1:
            return str(data[0].get("id") or "")
        for item in sorted(data, key=lambda d: len(str(d.get("sc_name") or "")), reverse=True):
            name = str(item.get("sc_name") or "").strip()
            if not name:
                continue
            core = name.removesuffix("罪")
            if name in cause_text or (len(core) >= 2 and core in cause_text):
                return str(item.get("id") or "")
        return ""

    async def _fetch_kindtype_sed_options(self, kindtype: str) -> list[dict[str, Any]]:
        """拉取业务子类选项（level=2）；保留既有方法签名以兼容单测与调用方。"""
        return await self._fetch_pro_category_options(level="2", pid=kindtype)

    async def _fetch_pro_category_options(self, *, level: str, pid: str) -> list[dict[str, Any]]:
        """拉取业务种类/子类/细目字典（ProCategoryGetList）；非空结果缓存 24h。"""
        cache_key = _PRO_CATEGORY_CACHE_KEY_TEMPLATE.format(level=level, pid=pid)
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
            logger.warning(
                "业务分类选项拉取失败（会话不可用，留空由用户手选）: level=%s pid=%s err=%s", level, pid, exc
            )
            return []
        if not cookies:
            return []
        try:
            async with build_client(cookies=cookies, timeout=15) as client:
                for _round in range(2):
                    try:
                        response = await client.post(_PRO_CATEGORY_LIST_URL, data={"level": level, "pid": pid})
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
            logger.warning("业务分类选项拉取失败（留空由用户手选）: level=%s pid=%s", level, pid, exc_info=True)
        return []

    def _map_kindtype(self, category: str, principal_parties: list[Any], cause_text: str = "") -> tuple[str, str]:
        """业务种类一级/二级。

        - 民事（03）：按案由关键词映射 KindType03_xx，二级子类由 _resolve_kindtype_sed 运行时匹配，
          未命中兜底 KindType03_04（合同、无因管理、不当得利纠纷）。
        - 刑事（05）：按罪名关键词直接映射到刑法分则对应章/节（KindType05_xx / KindType05_xxxx），
          三级具体罪名由 _resolve_kindtype_thr 运行时匹配；未命中罪名不盲猜，留空由用户手选。
        - 行政（04）/仲裁（06）：按实测字典关键词映射。
        - 非诉（01/02）：按委托方主体类型映射。
        """
        if category == "03":
            for keyword, code in _CIVIL_KINDTYPE_RULES:
                if keyword in cause_text:
                    return code, ""
            logger.warning("民事案由未命中业务种类关键词，兜底合同类: cause_text=%s", cause_text)
            return "KindType03_04", ""
        if category == "05":
            for keyword, l1, l2 in _CRIMINAL_KINDTYPE_RULES:
                if keyword in cause_text:
                    return l1, l2
            logger.warning("刑事案由未命中罪名关键词，业务种类留空由用户手选: cause_text=%s", cause_text)
            return "", ""
        if category == "04":
            for keyword, code in _ADMIN_KINDTYPE_RULES:
                if keyword in cause_text:
                    return code, ""
            return "KindType04_07", ""
        if category == "06":
            for keyword, code in _ARBITRATION_KINDTYPE_RULES:
                if keyword in cause_text:
                    return code, ""
            return "KindType06_02", ""
        if category not in ("01", "02"):
            return "", ""
        has_natural = any(
            getattr(p, "client", None) and getattr(p.client, "client_type", "") == "natural" for p in principal_parties
        )
        if category == "01":
            return ("KindType01_05", "") if has_natural else ("KindType01_01", "KindType01_0103")
        return ("KindType02_05", "") if has_natural else ("KindType02_01", "")
