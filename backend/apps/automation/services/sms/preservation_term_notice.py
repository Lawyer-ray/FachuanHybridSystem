"""保全期限告知类短信识别（纯函数：零 Django、零网络、零 LLM）。

## 为什么单独一层

这类短信的价值**不在**「文书归档」，而在「到期日必须进日历」。典型原文：

    【某法院】你好，{我方}，你与{对方}一案，本院已于 YYYY年M月D日立案，案号为（YYYY）粤0605执保X号。
    ……并请注意查收《……查封、扣押、冻结财产期限告知书》，如案件最终查控到财产，当事人需延长
    查封、扣押、冻结财产期限的，请在期限届满之日的 30 日前向本院书面提出续行查封、扣押、冻结
    财产的申请。（请点击查收上述告知书：https://qr61.cn/xxxx/xxxx）

现有解析器只认 5 类法院平台链接（`sms_parser_service.DOWNLOAD_LINK_PATTERN` 等），
第三方短链不命中 → `download_links=[]` → 不下载 → 直接匹配 → 通知 → `COMPLETED`。
于是「已完成」三个字把唯一值钱的义务埋掉了。

本模块只做一件事：把这段话识别成**结构化事实**（提前量、文书名、案号、条件句、入口链接），
交给调用方决定处置。它**不**读库、**不**发改动、**不**算到期日。

## 三条口径（都是踩过的坑，不要放宽）

1. **绝不从短信推期限。** 短信里没有起止日，止点在《期限告知书》里；立案日与短信接收日
   都**不是**起算点。本模块只抽「提前量」（30 日），不产出任何到期日。
2. **条件句必须留痕。** 「如案件最终查控到财产」意味着可能零查控，那封告知书只是模板化告知，
   不产生任何期限。把原句原样留给人工，比替人判断「有财产」安全得多。
3. **角色不下结论。** 「当事人需……提出续行查封申请」只说明该义务属于**申请人**；
   我方是申请人还是被申请人，短信本身判不出来。所以这里只给「线索」，判不出就是 `None`——
   对**被申请人**造出一条续封待办，是这套逻辑最容易犯、也最伤信任的错。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from apps.automation.utils.text_utils import TextUtils

#: 第三方短链 / 二维码页 / 网盘等**非**法院平台的文书入口域名。
#:
#: 只收「已知会出现法院文书入口」的域名，不追求全覆盖：
#: 误判一条营销短链的代价，是把垃圾链接当成待下载文书去抓；漏判的代价只是回到现状
#: （人工点开短信原文）。所以这里刻意收窄。
THIRD_PARTY_DOC_HOSTS: frozenset[str] = frozenset(
    {
        # 二维码平台（草料等）——法院把告知书做成二维码页后群发短链
        "qr61.cn",
        "cli.im",
        "qr24.cn",
        # 通用短链服务
        "w.url.cn",
        "dwz.cn",
        "t.cn",
        "url.cn",
        "suo.im",
        "mrw.so",
        "sina.lt",
        "99.lc",
        "5g8.cn",
        # 云盘 / 在线文档（部分法院用它挂扫描件）
        "pan.baidu.com",
        "yun.139.com",
        "kdocs.cn",
        "docs.qq.com",
        "drive.google.com",
        "pan.xunlei.com",
    }
)

#: 触发本识别的文书名（《……查封、扣押、冻结财产期限告知书》一类）
_DOC_TITLE_RE = re.compile(r"《(?P<title>[^》]{0,40}(?:查封|扣押|冻结)[^》]{0,20}期限告知书[^》]{0,10})》")

#: 文书名缺失时的兜底触发词（法院会写「查封期限告知书」「冻结期限告知」等变体）
_DOC_TITLE_FALLBACK_RE = re.compile(r"(?:查封|扣押|冻结)[^，。；]{0,10}期限(?:告知书|告知)")

#: 「续封」这一族动作词——必须与「届满」同时出现才算命中
_RENEWAL_WORD_RE = re.compile(r"续行查封|续行冻结|续封|延长查封|延长冻结|延长{0,2}[^，。；]{0,8}期限")

#: 提前量句式：「期限届满之日的 30 日前」「届满前三十日」「提前 15 日」「期满前 7 日」
_LEAD_DAYS_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:期限|期间)?届满(?:之日)?的?\s*(?P<n>\d{1,3}|[一二三四五六七八九十百]{1,6})\s*日(?:之)?前"),
    re.compile(r"届满前\s*(?P<n>\d{1,3}|[一二三四五六七八九十百]{1,6})\s*日"),
    re.compile(r"(?:期满|到期)前\s*(?P<n>\d{1,3}|[一二三四五六七八九十百]{1,6})\s*日"),
    re.compile(r"提前\s*(?P<n>\d{1,3}|[一二三四五六七八九十百]{1,6})\s*日"),
)

#: 条件句：可能一条财产都没查控到（决定「要不要建期限」的关键事实）
_CONDITIONAL_RE = re.compile(
    r"(?P<clause>(?:如|若|如果|倘若)[^。；\n]{0,40}?(?:查控|查询|查找到|控制)[^。；\n]{0,20}?财产)",
)
#: 否定式条件句：明确「没查到财产」——这是最有信息量的一种，必须与上一条区分
_NO_ASSET_RE = re.compile(
    r"(?P<clause>(?:未|暂无|未能|没有)[^。；\n]{0,20}?(?:查控|查询|查找到|控制|发现)[^。；\n]{0,20}?(?:财产|款项|存款))",
)

#: 财产类型线索（只用于提示人工「该核哪几类」），与期限算术无关
_ASSET_HINTS: tuple[tuple[str, str], ...] = (
    ("银行存款", "bank_deposit"),
    ("存款", "bank_deposit"),
    ("网络资金", "online_funds"),
    ("支付宝", "online_funds"),
    ("微信", "online_funds"),
    ("不动产", "real_estate"),
    ("房产", "real_estate"),
    ("车辆", "movable"),
    ("动产", "movable"),
    ("股权", "equity"),
    ("其他财产权", "equity"),
)

#: 我方为申请人的**强**线索。宁缺勿滥：只有原文点名「申请人」时才给值。
_APPLICANT_HINT_RE = re.compile(r"(?:作为|系)本?案?申请人|你方(?:已|系)?申请")

_CN_DIGITS: dict[str, int] = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_URL_RE = re.compile(r"https?://[^\s<>'\"，。；;）】]+", re.IGNORECASE)


def _cn_to_int(text: str) -> int | None:
    """把「三十」「十五」「九十」等中文数字转成 int；非中文数字或无法解析返回 None。

    只支持 1–999（法院文书的提前量不会更大），够用且不引第三方库。
    """
    raw = text.strip()
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)

    total = 0
    section = 0
    for ch in raw:
        if ch == "百":
            total += (section or 1) * 100
            section = 0
        elif ch == "十":
            total += (section or 1) * 10
            section = 0
        elif ch in _CN_DIGITS:
            section = _CN_DIGITS[ch]
        else:
            return None
    total += section
    return total or None


def _host_of(url: str) -> str:
    match = re.match(r"https?://(?P<host>[^/?#]+)", url, re.IGNORECASE)
    if not match:
        return ""
    return match.group("host").lower().split(":")[0]


def extract_third_party_links(content: str) -> list[str]:
    """抽出正文里属于第三方文书入口的链接（去重、保序）。

    刻意**不**返回任意 URL：只有命中 :data:`THIRD_PARTY_DOC_HOSTS` 的才算。
    法院平台链接（`/v3/dzsd/`、`/zxfw/#/...` 等）由解析器自己的白名单处理，
    两边不重叠、不打架。
    """
    links: list[str] = []
    for raw in _URL_RE.findall(content or ""):
        url = raw.strip().rstrip(".,;:，。；：!！?？)）]】\"'“”")
        host = _host_of(url)
        if not host:
            continue
        # 允许子域（如 xxx.qr61.cn）
        if not any(host == known or host.endswith("." + known) for known in THIRD_PARTY_DOC_HOSTS):
            continue
        if url not in links:
            links.append(url)
    return links


def extract_lead_days(content: str) -> tuple[int | None, str]:
    """抽出「须提前 N 日提出」的 N，返回 ``(N, 原文片段)``。

    抽不到返回 ``(None, "")``——**不要**用任何默认值（如 30）兜底：
    不同法院、不同措施的提前量并不一致，猜一个等于替律师编期限。
    """
    for pattern in _LEAD_DAYS_RES:
        match = pattern.search(content or "")
        if not match:
            continue
        days = _cn_to_int(match.group("n"))
        if days is not None and 0 < days <= 365:
            start = max(0, match.start() - 20)
            end = min(len(content), match.end() + 20)
            return days, content[start:end].strip()
    return None, ""


def _asset_hints(content: str) -> list[str]:
    found: list[str] = []
    for keyword, asset_type in _ASSET_HINTS:
        if keyword in (content or "") and asset_type not in found:
            found.append(asset_type)
    return found


@dataclass(frozen=True)
class PreservationTermNotice:
    """一条「保全期限告知」的识别结果。

    **不含任何日期。** 到期日只能来自《期限告知书》/协助冻结通知书上的实际起止日，
    由 `preservation_renewal.term_rules` 那套确定性算术产出，本模块不参与。
    """

    court_name: str = ""
    document_title: str = ""
    case_numbers: list[str] = field(default_factory=list)
    lead_days: int | None = None
    lead_clause: str = ""
    conditional_clause: str = ""
    no_asset_clause: str = ""
    asset_hints: list[str] = field(default_factory=list)
    document_links: list[str] = field(default_factory=list)
    applicant_hint: bool = False

    @property
    def has_document_entry(self) -> bool:
        """短信里有没有可点的文书入口（有才谈得上「去取告知书」）。"""
        return bool(self.document_links)

    @property
    def assets_maybe_none(self) -> bool:
        """是否出现「如……查控到财产」这类**可能零查控**的条件句。"""
        return bool(self.conditional_clause) and not self.no_asset_clause

    def manual_summary(self, *, fetched_documents: Sequence[str] = ()) -> str:
        """给人工看的一段话（写入 `CourtSMS.error_message`，前端/Admin/MCP 均可见）。

        要求：**一眼能看出这是哪一类、要做什么、最晚哪天不能错过**，而不是复述短信。

        ``fetched_documents`` 是系统已自动取回的文书文件名（短链/二维码页抓取所得）。
        给了它就不再提示「待取文书 / 去点入口」，而是要求人**核对取到的是不是那份告知书**
        —— 自动取回不等于取对了文书，这一步不能省。
        """
        lines: list[str] = ["[保全期限告知] 需人工处理：这类短信的期限不在短信里，须取到《期限告知书》才能算。"]

        if self.court_name and self.case_numbers:
            lines.append(f"法院/案号：{self.court_name} {'、'.join(self.case_numbers)}")
        elif self.case_numbers:
            lines.append(f"案号：{'、'.join(self.case_numbers)}")

        if fetched_documents:
            title_hint = f"（应为《{self.document_title}》）" if self.document_title else ""
            lines.append(f"已自动取回 {len(fetched_documents)} 份文书{title_hint}：" + "、".join(fetched_documents))
            lines.append("请核对取到的确实是该份告知书，并从中抄出每笔财产的冻结起止日")
        else:
            if self.document_title:
                lines.append(f"待取文书：《{self.document_title}》")
            if self.document_links:
                lines.append("文书入口（非法院平台，需人工打开核验）：" + " ".join(self.document_links))
            else:
                lines.append("文书入口：短信未给出可识别链接，请到「人民法院在线服务」小程序下载后上传")

        if self.no_asset_clause:
            lines.append(f"短信明确未查控到财产：「{self.no_asset_clause}」→ 无期限可算，仅需定期复查。")
        elif self.assets_maybe_none:
            lines.append(f"条件句：「{self.conditional_clause}」→ 可能零查控；先确认是否真有财产，再谈期限。")

        if self.lead_days is not None:
            lines.append(
                f"法定提前量：届满之日的 {self.lead_days} 日前须书面提出续封申请"
                f"（原文：「{self.lead_clause}」）。最晚提交日 = 冻结止点 − {self.lead_days} 天。"
            )
        else:
            lines.append("法定提前量：未识别出具体天数，请按告知书所载期限与本院要求确认。")

        if not self.applicant_hint:
            lines.append("我方角色待确认：续封义务只对**保全申请人**成立；若我方是被申请人，本短信无需申请续封。")

        if self.asset_hints:
            lines.append(f"财产类型线索：{'、'.join(self.asset_hints)}（不同类型法定期限不同，止点须逐项核）")

        lines.append("提醒：立案日与短信接收日均**不是**冻结起算日，不得据此推算到期日。")
        return "\n".join(lines)


def _court_name(content: str) -> str:
    match = re.search(r"【(?P<name>[^】]{2,40})】", content or "")
    if match:
        return match.group("name").strip()
    match = re.search(r"(?P<name>[\u4e00-\u9fa5]{2,20}人民法院)", content or "")
    return match.group("name").strip() if match else ""


def detect_term_notice(content: str) -> PreservationTermNotice | None:
    """识别「保全期限告知」类短信；不是这一类返回 ``None``。

    命中条件（避免把普通送达短信误判成义务）：

    - 出现《……查封/扣押/冻结财产期限告知书》一类文书名；**或**
    - 出现「查封/冻结……期限告知」的变体写法；**或**
    - 「续行查封/续封/延长…期限」与「届满」同时出现。

    三者都不满足即 ``None``——宁可漏判（退回现状：人工从原文看），不可误判
    （给一条普通通知造出续封待办）。
    """
    text = content or ""
    if not text.strip():
        return None

    title_match = _DOC_TITLE_RE.search(text)
    fallback_match = _DOC_TITLE_FALLBACK_RE.search(text)
    has_renewal = bool(_RENEWAL_WORD_RE.search(text)) and ("届满" in text or "期满" in text)
    if not (title_match or fallback_match or has_renewal):
        return None

    title = (
        title_match.group("title").strip()
        if title_match
        else (fallback_match.group(0).strip() if fallback_match else "")
    )

    lead_days, lead_clause = extract_lead_days(text)
    conditional = _CONDITIONAL_RE.search(text)
    no_asset = _NO_ASSET_RE.search(text)

    return PreservationTermNotice(
        court_name=_court_name(text),
        document_title=title,
        case_numbers=TextUtils.extract_case_numbers(text),
        lead_days=lead_days,
        lead_clause=lead_clause,
        conditional_clause=conditional.group("clause").strip() if conditional else "",
        no_asset_clause=no_asset.group("clause").strip() if no_asset else "",
        asset_hints=_asset_hints(text),
        document_links=extract_third_party_links(text),
        applicant_hint=bool(_APPLICANT_HINT_RE.search(text)),
    )
