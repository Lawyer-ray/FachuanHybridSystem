"""扫描件归档的命名 / 版本对齐 / 副本识别（纯函数，无 IO、无 DB）。

## 为什么单独成模块

「扫描件拆出来怎么命名」有三件事必须一起决定，而它们都是**瞬时计算**：

1. **命名**：`1-传统起诉状（案名）V4_20261106.pdf` —— 序号取「同目录里同一文书的既有序号」，
   版本取「同目录里同一文书的既有版本」，不是无脑 V1 或 +1。律师的工作习惯是：
   docx 是草稿（V4），客户签章回传的扫描件**就是同一版 V4**（不是 V5）。
2. **子目录落位**：材料类型 → 案件文件夹里的哪一层（`1-立案材料/1-起诉状`）。
   目录名带两头括号与序号，且不同模板可能叫「1-起诉状」或「1-起诉状和反诉答辩状」，
   所以只按关键词匹配既有目录，不硬编码全名。
   例外是**律师资料**：委托代理合同 / 风险告知书 / 办案质量监督卡不进立案材料，
   而落 `<案件根>/1-律师资料/1-合同`（判据看文书名，不看 `segment_type`）。
   包装物与空白页是**废页**，不落盘；三类判据都在本模块，落盘由归档服务执行。
3. **副本识别**：立案材料「一式三份」，三份是**同一文书的重复件**，不是三份不同材料。
   判据只能是页级图像指纹（签章位置会挪、扫描噪点会变，所以要用容差距离，不能哈希全等）。

放在 `apps/cases/services/material/` 而不是 `pdf_splitting`：这些规则描述的是
**案件卷宗的命名约定**，与「怎么把 PDF 切开」无关；归档服务好换，命名约定不该跟着换。

## 边界

本模块只做纯计算：入参是文件名列表 / 页指纹 / 材料类型，出参是序号、版本、路径片段与
副本分组。落盘、权限、事务全部由 `case_material_archive_service` 负责。
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Iterable, Mapping, NamedTuple, Sequence

# ── 命名约定 ────────────────────────────────────────────────────────────────

#: 序号与文书名之间、文书名与案名括号之间的分隔（半角 `-` 是本仓库现行写法）
ORDINAL_SEP = "-"
#: 案名括号用全角（与 `filename_template_service.GENERATED_DOC_DEFAULT` 一致）
PAREN_OPEN = "（"
PAREN_CLOSE = "）"

#: 副本（第 2、3 份）与正本分开存放，避免污染「每类文书一份」的主目录
DUPLICATE_SUBDIR = "其余副本（第2、3份）"

#: 无主目录可归的兜底子目录关键字
FALLBACK_SUBDIR_KEYWORD = "其他立案材料"

# ── 废页（包装物 / 空白页）────────────────────────────────────────────────
#
# 拆解侧把每一页都当成「一份材料」来命名，包装物与空白页也不例外。实测一份
# 36 页的律师资料扫描件（快递寄回签章原件）切出 6 段，其中三段是「信封」
# 「包装袋_快递袋」「空白页_未取到文字」——落进卷宗只有噪声，还会挤占
# 「9-其他立案材料」的序号，逼着律师每次手工删。

#: 废页的**文书名**特征：命中即不落盘。
#:
#: 刻意不收「未取到文字」：身份证复印件、盖章页同样取不到文字，那是真材料。
#: 只有当整份文书的名字本身就写着「空白页」时才判废页。
#: 也不收裸词「包装 / 快递」：「产品包装照片」在买卖合同纠纷里是证据，
#: 而真实的包装物名字叫「包装袋_快递袋」——判据只认完整名词。
JUNK_DOC_KEYWORDS: tuple[str, ...] = ("信封", "快递袋", "包装袋", "封套", "纸袋", "空白页")

#: 废页跳过的原因（写进 `ArchiveResult.skipped` 与核对说明的「未归档条目」）
JUNK_SKIP_REASON = "废页（信封/包装物/空白页），不归档"

# ── 律师资料区（律所与委托人之间的合同档案）────────────────────────────────
#
# 立案材料区放的是「交给法院」的材料；委托代理合同、风险告知书、办案质量监督卡
# 是律所自己的合同档案，模板固定放在 `<案件根>/1-律师资料/1-合同`。归档服务只
# 在「立案材料」目录里找子目录，于是把它们全塞进了 `9-其他立案材料`——材料没丢，
# 但放错了区，律师按卷宗习惯去律师资料里找永远找不到。

#: 律师资料区的目录名关键字（模板固定为 `1-律师资料`，序号各家可能不同）
LAWYER_ZONE_KEYWORD = "律师资料"

#: 律师资料区里合同子目录的关键字（模板固定为 `1-合同`）；缺省时补建这里
LAWYER_CONTRACT_SUBDIR_KEYWORD = "合同"

#: 律师资料区缺合同子目录时补建的默认名
LAWYER_CONTRACT_SUBDIR_DEFAULT = "1-合同"

#: 落律师资料区的**文书名**特征。
#:
#: 判据只看文书名，不看 `segment_type`：授权委托书、所函的 segment_type 同样是
#: 「委托材料」，但它们确实是立案时要交的材料，必须留在 `3-委托材料`。
#: 因此「委托」本身不能当特征词（那会把授权委托书一起拽出立案材料），只收
#: 合同 / 告知书这类完整名词。
LAWYER_DOC_KEYWORDS: tuple[str, ...] = (
    "代理合同",
    "委托合同",
    "委托协议",
    "法律服务合同",
    "民商事合同",
    # 律所自有档案的第二族叫法：卷宗里的既有文件叫《专项合同》，客户盖章回传的
    # 签章件抬头写「专项法律顾问聘用合同」——这两个名字里没有「代理 / 委托」，
    # 只收上面那几个词就会掉进兜底目录。
    "聘用合同",
    "顾问合同",
    "专项合同",
    "法律顾问",
    "风险告知书",
    "收费告知",
    "委托须知",
    "监督卡",
)

#: 材料类型 → 目标子目录关键字（按顺序命中即止；只匹配目录名包含该关键字者）
#:
#: 键是 `pdf_splitting` 模板的 `segment_type`（`template_registry.py:42-303`），
#: 以及案件材料库里人工填写的 `type_name` 常见写法。
SUBDIR_KEYWORDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("complaint", "起诉状"), ("起诉状",)),
    (("evidence", "证据清单", "证据明细", "证据目录"), ("证据",)),
    (("preservation", "保全"), ("保全",)),
    (("identity", "身份证明", "主体信息", "身份材料"), ("身份证明", "主体信息")),
    (("authorization", "委托", "授权", "所函"), ("委托",)),
    (("service_address", "delivery_address", "送达地址"), ("送达地址",)),
    (("refund", "退费"), ("退费",)),
)

# ── 合同卷宗（回传件）的分支 ────────────────────────────────────────
#
# 回传件要按段落到**合同**卷宗时，只有三个固定分支：`1-律师资料/1-合同`、`2-客户资料`、
# `3-办案`。
#
# 与案件卷宗的 `_target_subdir`（`message_hub/services/returned_scan_service.py`）的区别：
# 那边在「立案材料」目录树里做限深 3 层的**关键词搜索**、返回一个相对路径，因为它要适配
# `二审/1-答辩材料/1-授权委托材料` 这种多层模板；这边只回答「该进哪个分支」，不碰文件系统——
# 返回分支关键字，目录名与是否补建由调用方决定（换模板改了序号也照样命中）。
# 两边的文书名→类别判据也不同：那边按「委托 / 答辩 / 证据」分立案材料，这边按
# 「律所自有档案 / 委托人主体材料 / 办案过程材料」三分。

#: 律所自有档案的分支：`<根>/1-律师资料/1-合同`（章节名与 `LAWYER_ZONE_KEYWORD` 同源）
CONTRACT_LAWYER_SUBDIR_KEYWORDS: tuple[str, ...] = (LAWYER_ZONE_KEYWORD, LAWYER_CONTRACT_SUBDIR_KEYWORD)
#: 委托人主体材料的分支
CONTRACT_CUSTOMER_SUBDIR_KEYWORDS: tuple[str, ...] = ("客户资料",)
#: 办案过程材料的分支（兜底）
CONTRACT_CASE_SUBDIR_KEYWORDS: tuple[str, ...] = ("办案",)

#: 合同卷宗里归「客户资料」的**文书名**特征（委托人的身份 / 主体资格证明）
CUSTOMER_DOC_KEYWORDS: tuple[str, ...] = ("身份证明", "主体信息", "身份材料", "营业执照")


def contract_subdir_keyword(label: str) -> tuple[str, ...]:
    """文书名 → 合同卷宗子目录关键字（按顺序命中即止）。纯函数，可直接单测。

    律所自有档案优先：合同附件里提到「身份证明」也不能把合同本身挪去客户资料。
    与 ``resolve_subdir`` 一样只给关键字、不校验目录是否存在（模板节点名各家不同）。
    """
    if is_lawyer_material(label):
        return CONTRACT_LAWYER_SUBDIR_KEYWORDS
    text = _compact_name(label)
    if any(keyword in text for keyword in CUSTOMER_DOC_KEYWORDS):
        return CONTRACT_CUSTOMER_SUBDIR_KEYWORDS
    return CONTRACT_CASE_SUBDIR_KEYWORDS


_FILENAME_RE = re.compile(
    r"^(?P<ordinal>\d+)" + re.escape(ORDINAL_SEP) + r"(?P<doc_type>.+?)"
    r"[（(](?P<case_name>.*)[）)]"
    r"V(?P<version>\d+)_(?P<date>\d{8})"
    r"\.(?P<ext>[A-Za-z0-9]+)$"
)


class ParsedDocumentName(NamedTuple):
    """从「序号-文书名（案名）V版本_日期.pdf」解析出的各段。"""

    ordinal: int
    doc_type: str
    case_name: str
    version: int
    date: str
    ext: str


#: 文书名里不参与「是不是同一份文书」判断的通用词。
#:
#: 拆解侧给的文书名常带抬头（「诉讼费用退费账户确认书」），而律师在卷宗里写的是
#: 简称（「退费账户确认书」）。只做**精确比对前的归一化**，不做模糊匹配——
#: 「传统起诉状」与「要素式起诉状」差三个字，模糊匹配会把它们并成一份。
_GENERIC_DOC_TYPE_TOKENS: tuple[str, ...] = (
    "诉讼费",
    "诉讼费用",
    "财产",
    "开户行",
    "银行",
    "账号",
    "帐号",
    "账户",
    "帐号",
)


#: 同一份「委托代理合同」的不同叫法 → 同一个身份键。
#:
#: 律所的合同模板叫《民商事合同》（卷宗里那份 docx 就叫这个），拆解侧按合同抬头写成
#: 「诉讼（仲裁）案件专项代理合同」「委托代理合同」「法律服务合同」——指的是同一份文书。
#: 不归一，扫描件就永远匹配不上卷宗里的 docx：实测卷宗里已有
#: `1-民商事合同（案名）V2_20261130.docx`，扫进来的签章件被命名成
#: `2-诉讼_仲裁_案件专项代理合同及民事诉讼风险告知书（案名）V1_20261201.pdf`
#: ——序号、版本、文书名三样全错，律师一眼就看出不对。
#:
#: 归一的收益不止命名：跨运行判重也按它比（同一次寄来的三份扫件若被模型起了两个
#: 不同的名字，归一之后才认得出是同一份）。
_RETAINER_DOC_ALIASES: tuple[str, ...] = (
    "民商事合同",
    "委托代理合同",
    "委托代理协议",
    "委托合同",
    "委托协议",
    "专项代理合同",
    "代理合同",
    "法律服务合同",
    "法律服务委托合同",
)
#: 上面那些叫法统一认成卷宗里的写法
_RETAINER_DOC_CANONICAL = "民商事合同"

#: 同一份「专项合同」的不同叫法 → 同一个身份键。
#:
#: 卷宗里既有文件叫《专项合同》（`专项合同（案名）V2_20261201.docx`），客户盖章回传的
#: 签章件抬头写「专项法律顾问聘用合同」——不归一，扫描件就认不出卷宗里那份 docx：
#: 序号、版本、文书名三样全错，还会另起一份同名文书。
#:
#: 三个词都带「专项」是刻意的：只收「顾问合同 / 聘用合同」会把常年法律顾问合同、
#: 客户公司的劳动聘用合同并进同一份文书。
_SPECIAL_CONTRACT_DOC_ALIASES: tuple[str, ...] = (
    "专项合同",
    "专项法律顾问合同",
    "专项法律顾问聘用合同",
)
#: 上面那些叫法统一认成卷宗里的写法
_SPECIAL_CONTRACT_DOC_CANONICAL = "专项合同"

#: 同义叫法归一的查表顺序：**按组命中即止**，所以「专项代理合同」先被
#: `_RETAINER_DOC_ALIASES` 认成《民商事合同》，不会被后面的专项合同组抢走。
_DOC_TYPE_ALIAS_GROUPS: tuple[tuple[tuple[str, ...], str], ...] = (
    (_RETAINER_DOC_ALIASES, _RETAINER_DOC_CANONICAL),
    (_SPECIAL_CONTRACT_DOC_ALIASES, _SPECIAL_CONTRACT_DOC_CANONICAL),
)

#: 拆解侧名字里纯粹来自 `sanitize_upload_filename` 的填充符：`/`、`（`、`·`、空格
#: 都被换成了 `_`。卷宗里的文书名不用这个字符，落盘前抹掉（「诉讼_仲裁_案件专项
#: 代理合同」→「诉讼仲裁案件专项代理合同」）。
_FILENAME_FILLER_RE = re.compile(r"[_]+")

#: 作为单个文件名片段时的危险字符：路径分隔符、Windows 非法字符与控制字符。
#: 这些字符出现在 `doc_type` / `case_name` 里时不能原样落盘（B-INJ-12 纵深）：
#: 即使调用方已经做过目录收敛，文件名里带 `/` 或 `..` 仍可能在后续路径拼接中逃逸。
_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')
_DOT_RUN_RE = re.compile(r"\.{2,}")


def _safe_filename_component(text: str) -> str:
    """把任意文本收成可安全作为单个文件名片段的字符串（NFKC 归一）。

    - 路径分隔符 / Windows 非法字符 / 控制字符 → `_`（后续由调用方决定是否抹掉）；
    - 连续点折叠为单点（消除 `..` 语义），并去掉首尾空白与点；
    - 其余字符原样保留（文书名是律师认材料的唯一凭据，不做额外改写）。
    """
    value = _nfkc(text)
    value = _UNSAFE_FILENAME_CHARS_RE.sub("_", value)
    value = _DOT_RUN_RE.sub(".", value)
    return value.strip(" .")


def canonical_doc_type(doc_type: str) -> str:
    """抽出文书名里能区分身份的那部分（去掉抬头式通用词，并把同义叫法归一）。"""
    text = _nfkc(doc_type).replace(" ", "")
    for token in _GENERIC_DOC_TYPE_TOKENS:
        text = text.replace(token, "")
    for aliases, canonical in _DOC_TYPE_ALIAS_GROUPS:
        if any(alias in text for alias in aliases):
            return canonical
    return text


def clean_doc_type(doc_type: str) -> str:
    """落盘用的文书名：去掉 `sanitize_upload_filename` 换出来的下划线，并拦截路径字符。

    只动 `_` 与路径分隔符 / 控制字符 / 连续点（B-INJ-12 纵深）：
    其余字符一律原样保留——文书名是律师认材料的唯一凭据，不能为了好看改写。
    清洗后仍为空时回退「未命名文书」，避免拼出 `1-（案名）...` 这种空名字。
    """
    cleaned = _FILENAME_FILLER_RE.sub("", _safe_filename_component(doc_type)).strip(" .")
    return cleaned or "未命名文书"


class TargetName(NamedTuple):
    """归档目标（序号 + 版本 + 版本日期），由目录里既有文件推断。"""

    ordinal: int
    version: int
    #: 是否命中了同类型的既有文件（命中＝沿用其序号与版本；未命中＝新文书）
    matched_existing: bool
    #: 命中时的版本日期（YYYYMMDD）。**版本与日期是一对**：V4_20261106 的草稿，
    #: 它对应的签章扫描件也叫 V4_20261106，不能写成「V4 + 今天的日期」。
    #: 未命中时为空串，由调用方用归档日期。
    date: str = ""
    #: 命中时用**既有文件里的文书名**（与卷宗写法一致），未命中时为空串
    doc_type: str = ""


def _nfkc(text: str) -> str:
    """归一全/半角与空白，避免「（」写成「(」导致匹配不上。"""
    return unicodedata.normalize("NFKC", text or "").strip()


def parse_document_name(filename: str) -> ParsedDocumentName | None:
    """解析本仓库的文书文件名；不符合约定时返回 None（调用方跳过即可）。

    兼容半角括号与全角括号（历史文件两种都有）。
    """
    name = _nfkc(filename)
    match = _FILENAME_RE.match(name)
    if not match:
        return None
    return ParsedDocumentName(
        ordinal=int(match.group("ordinal")),
        doc_type=match.group("doc_type"),
        case_name=match.group("case_name"),
        version=int(match.group("version")),
        date=match.group("date"),
        ext=match.group("ext").lower(),
    )


def infer_target_name(
    existing_names: Iterable[str],
    *,
    doc_type: str,
    case_name: str = "",
) -> TargetName:
    """按「同目录里同一文书的既有序号/版本」推断本次归档该用什么。

    规则（与律师实际习惯一致，不是 +1）：

    - 命中文书名相同的既有文件 → **沿用其序号**，版本取其中最大值
      （docx 是 V4 草稿、扫描件是 V4 签章件，同名同版，不是 V5）。
    - 未命中 → 序号取「已有最大序号 + 1」（空目录则 1），版本 1。
    - `case_name` 仅用于优先匹配同名案件的文件；留空则不区分。

    序号冲突时（同一序号被别的文书占用）顺延到下一个空位，避免出现两个 `1-`。
    """
    target_doc = _nfkc(doc_type)
    target_case = _nfkc(case_name)
    parsed = [p for p in (parse_document_name(n) for n in existing_names) if p is not None]

    canonical = canonical_doc_type(target_doc)
    same_doc = [p for p in parsed if p.doc_type == target_doc]
    if canonical:
        # 归一/同义后同身份的也算进来，而不是「精确同名一个都没命中才兜底」：
        # 卷宗里同时有《民商事合同》草稿和一份历史上命名不同的同名扫件时，
        # 精确同名的那份会把序号版本带偏（实测：旧文件是 2-V1_20261201，
        # 草稿是 1-V2_20261130，只看精确同名就会继续沿用 2/V1）。
        same_doc = same_doc + [p for p in parsed if p not in same_doc and canonical_doc_type(p.doc_type) == canonical]
    if target_case:
        same_case = [p for p in same_doc if _nfkc(p.case_name) == target_case]
        same_doc = same_case or same_doc

    if same_doc:
        ordinal = min(p.ordinal for p in same_doc)
        latest = max(same_doc, key=lambda p: (p.version, p.date))
        return TargetName(
            ordinal=ordinal,
            version=latest.version,
            matched_existing=True,
            date=latest.date,
            doc_type=latest.doc_type,
        )

    used_ordinals = {p.ordinal for p in parsed}
    next_ordinal = len(used_ordinals) + 1
    while next_ordinal in used_ordinals:
        next_ordinal += 1
    return TargetName(ordinal=next_ordinal, version=1, matched_existing=False)


def build_archive_name(
    *,
    ordinal: int,
    doc_type: str,
    case_name: str,
    version: int,
    date: str,
    ext: str = "pdf",
) -> str:
    """拼出 `1-传统起诉状（案名）V4_20261106.pdf`。

    `date` 必须是 8 位 `YYYYMMDD`；这里只做长度校验，不做日期解析
    （日期语义由调用方决定：版本日期，不是归档日期）。
    """
    if ordinal < 1:
        raise ValueError(f"序号必须从 1 开始：{ordinal}")
    if version < 1:
        raise ValueError(f"版本必须从 1 开始：{version}")
    if not (len(date) == 8 and date.isdigit()):
        raise ValueError(f"日期必须是 8 位 YYYYMMDD：{date!r}")
    # B-INJ-12 纵深：doc_type / case_name / ext 都是外部可影响文本，落盘前统一成
    # 单文件名片段（拦 `/` `\` 控制字符与 `..`），再断言最终名字本身不含路径分隔符。
    safe_doc_type = _safe_filename_component(doc_type)
    safe_case_name = _safe_filename_component(case_name)
    safe_ext = re.sub(r"[^A-Za-z0-9]", "", _nfkc(ext).lstrip("."))
    filename = (
        f"{ordinal}{ORDINAL_SEP}{safe_doc_type}{PAREN_OPEN}{safe_case_name}{PAREN_CLOSE}V{version}_{date}.{safe_ext}"
    )
    assert_safe_filename(filename)
    return filename


def assert_safe_filename(filename: str) -> None:
    """断言文件名是单个安全片段（不含路径分隔符 / NUL / `..`）。"""
    if not filename or filename in {".", ".."} or ".." in filename:
        raise ValueError(f"文件名包含非法片段：{filename!r}")
    if any(ch in filename for ch in ("/", "\\", "\x00")):
        raise ValueError(f"文件名包含路径分隔符：{filename!r}")


def resolve_subdir(available_subdirs: Sequence[str], material_type: str) -> str | None:
    """把材料类型映射到**实际存在**的子目录名；无匹配返回 None（调用方走兜底）。

    只按关键字命中，不硬编码目录全名——不同文件夹模板的节点名不同
    （`1-起诉状` vs `1-起诉状和反诉答辩状`），硬编码会在换模板时静默落错位置。
    """
    if not available_subdirs:
        return None
    material_type = _nfkc(material_type).lower()

    candidates: tuple[str, ...] = ()
    for keys, keywords in SUBDIR_KEYWORDS:
        if any(k.lower() in material_type for k in keys):
            candidates = keywords
            break
    if not candidates:
        return None

    for keyword in candidates:
        for subdir in available_subdirs:
            if keyword in _nfkc(subdir):
                return subdir
    return None


def fallback_subdir(available_subdirs: Sequence[str]) -> str | None:
    """兜底子目录：优先「其他立案材料」，否则任意「其他…」，否则 None。"""
    for subdir in available_subdirs:
        if FALLBACK_SUBDIR_KEYWORD in _nfkc(subdir):
            return subdir
    for subdir in available_subdirs:
        if "其他" in _nfkc(subdir):
            return subdir
    return None


def _compact_name(*names: str) -> str:
    """把候选文书名压成一串可比对的字：去空白与下划线、全角转半角。

    拆解侧的名字先过了 `sanitize_upload_filename`，`/` 与括号会被换成 `_`
    （「诉讼/仲裁案件专项代理合同」→「诉讼_仲裁_案件专项代理合同」）；人工改过的名字
    又常带全角空格或下划线（「委托 代理合同」）。不归一就会漏掉后者，所以统一压紧。
    """
    return re.sub(r"[\s_]+", "", _nfkc(" ".join(name for name in names if name)))


def is_junk_document(*names: str) -> bool:
    """这份文书是不是废页（信封 / 快递袋 / 包装物 / 空白页）。

    多个候选名一起传（`doc_type` 与 `material_type`）：拆解侧这两个字段常常同值，
    但人工填的材料库记录可能只填了其中一个。
    """
    text = _compact_name(*names)
    return any(keyword in text for keyword in JUNK_DOC_KEYWORDS)


def is_lawyer_material(*names: str) -> bool:
    """这份文书属不属于「律师资料」区（律所与委托人之间的合同档案）。"""
    text = _compact_name(*names)
    return any(keyword in text for keyword in LAWYER_DOC_KEYWORDS)


def resolve_lawyer_subdir(lawyer_subdir_names: Sequence[str]) -> str | None:
    """在律师资料区里挑出合同子目录（`1-合同` / `合同` 都认）；没有返回 None。"""
    for name in lawyer_subdir_names:
        if LAWYER_CONTRACT_SUBDIR_KEYWORD in _nfkc(name):
            return name
    return None


# ── 副本识别 ────────────────────────────────────────────────────────────────

#: 页指纹比对阈值。
#:
#: 实测来自 2026-11-24 一份真实 40 页立案材料扫描件（6 份文书、其中 3 份回传 3 份）：
#: 指纹口径为「逐页二值化 → 100dpi → 8px block 墨占比 → 平均绝对差」。
#:
#:   真副本：多页 0.008~0.024，单页（送达地址确认书）0.0235~0.0243
#:   不同文书：≥0.044（保全 vs 退费 0.044、退费 vs 证据清单 0.046、退费 vs 送达 0.107）
#:
#: 为什么不取更低分辨率：36dpi/16×16 与 36dpi/24×24 两种灰度方案在这批样本上
#: **排序是反的**（真副本 0.003–0.012、不同文书 0.008–0.017，完全重叠），
#: 因为密集中文版式在低分辨率下同构、而距离又被纸张亮度主导。
#:
#: 单页文书**不再单独收紧阈值**：真实样本里送达地址确认书的三份副本相距 0.0243，
#: 收到 0.02 会把它们拆成三份不同文书。版式相近的不同表格（送达地址 vs 退费
#: 账号，都只有一页表头+表格）靠下面的「文书名必须相同」拦住，比调阈值可靠。
SAME_PAGE_MAX_DISTANCE = 0.03


def signature_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """两个页指纹的平均绝对差（0–1）。长度不一致视为完全不同（返回 1.0）。"""
    if not a or not b or len(a) != len(b):
        return 1.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def pages_match(a: Sequence[float], b: Sequence[float], *, max_distance: float = SAME_PAGE_MAX_DISTANCE) -> bool:
    """两页是否「同一页」（容忍签章位置与扫描噪点差异）。"""
    return signature_distance(a, b) <= max_distance


#: 整份文书比对时允许的页间距（比单页判「同一页」宽）。
#:
#: 为什么不能直接复用 0.03：一包立案材料里的「一式三份」常常是**三次独立扫描**，
#: 不是同一张纸扫两次。实测本案三份《诉讼/仲裁案件专项代理合同》（10/11/9 页）：
#:
#:   同一页跨副本：0.0041（封面）… 0.0300（首页）… 0.0423（正文）
#:   同一份内部不同页：≥ 0.0545
#:
#: 拿 0.03 判，正文那几页永远对不上，三份副本于是认不成重复件，卷宗里就并排躺着
#: 三个同名文件（真实卷宗里就是这么出现 `…合同.pdf` / `…合同_2.pdf` / `…合同_3.pdf` 的）。
#: 取 0.07 的依据：本案三份两两之间能在 0.07 内对齐 9/11、9/10、9/11 页（均 ≥ 覆盖率下限），
#: 而不同版式的表单页在实测样本里相距 0.044~0.107——整份比对还要求**同名 + 超过 80% 的页
#: 按页序对齐**，单靠一页像并不会把它们并到一起。
SAME_DOCUMENT_MAX_DISTANCE = 0.07

#: 「同一份文书」的逐页对齐覆盖率下限（分母取**较长**的那一份）。
#:
#: 为什么不要求页数相等：拆解侧给每份副本切的边界本来就可能差一页。实测一案三份的
#: 《诉讼/仲裁案件专项代理合同》，三份被切成 10 / 11 / 9 页（多出来/少掉的那页切到了
#: 相邻材料）——按页数全等判，这三份永远认不成重复件，卷宗里就会并排躺着三个
#: 同名文件（真实卷宗里就是这么出现 `…合同.pdf` / `…合同_2.pdf` / `…合同_3.pdf` 的）。
#:
#: 分母取较长一份，是为了不把「短材料恰好是长材料的一部分」当成同一份：
#: 2 页的副本对 3 页的副本只能到 2/3 = 0.67，判两份不同材料。
SAME_DOCUMENT_MIN_COVERAGE = 0.8

#: 逐页对齐（LCS）允许的最大页对数量。超过就退回「页数必须相等 + 逐页全等」。
#:
#: 一对 20×20 页要做 400 次指纹比对，每次约 1.5 万个数→已经能感到慢；
#: 三十页以上的材料一式三份本就是少数，宁可退回严格判据（多留一份），
#: 也不让一次归档在纯 Python 的双重循环里卡好几秒。
MAX_ALIGNED_PAGE_PAIRS = 1200


def documents_match(
    a: Sequence[Sequence[float]],
    b: Sequence[Sequence[float]],
    *,
    max_distance: float = SAME_DOCUMENT_MAX_DISTANCE,
    min_coverage: float = SAME_DOCUMENT_MIN_COVERAGE,
) -> bool:
    """两份文档是不是同一份文书（容忍副本之间多一页/少一页、且是不同一次扫描）。

    判据：逐页对齐后能对上的页数 ≥ `min_coverage × 两边的最大页数`。
    页数相等且逐页全等是它的快路（同一张纸扫两次走这条）。
    """
    if not a or not b:
        return False
    longer = max(len(a), len(b))
    if min(len(a), len(b)) < min_coverage * longer:
        # 页数差太多，再怎么对齐也够不到下限：提前返回，不做无用的对齐
        return False
    if len(a) == len(b) and all(pages_match(x, y, max_distance=SAME_PAGE_MAX_DISTANCE) for x, y in zip(a, b)):
        return True
    # 短文书不宽放：一两页的表单（送达地址确认书 / 身份证 / 监督卡）版式高度同构，
    # 拿 0.07 两两都能对上——「两份不同法院的送达地址确认书」会被当成同一份。
    # 只有 3 页以上、且要求 80% 以上的页按页序对齐时，宽放才安全。
    page_max = SAME_PAGE_MAX_DISTANCE if min(len(a), len(b)) <= 2 else max_distance
    if len(a) * len(b) > MAX_ALIGNED_PAGE_PAIRS:
        return False
    return _aligned_page_count(a, b, max_distance=page_max) >= math.ceil(min_coverage * longer)


def _aligned_page_count(
    a: Sequence[Sequence[float]],
    b: Sequence[Sequence[float]],
    *,
    max_distance: float,
) -> int:
    """按页序对齐（LCS）后能对上的页数。

    用最长公共子序列而不是逐位对齐：副本里多一页/少一页会让它后面的页全部错位，
    逐位比会把后面每一页都判成不同页（10 页的副本 vs 11 页的副本只有 1 页能对上）。
    页序本身不乱（同一份材料的页不会倒序扫），所以「保序对齐」就够。
    """
    n, m = len(a), len(b)
    # 先把页对判定算出来：LCS 里每对页会被重复问到，指纹比对本身不便宜
    match = [[pages_match(a[i], b[j], max_distance=max_distance) for j in range(m)] for i in range(n)]
    # dp[i][j] = a[i:] 与 b[j:] 的最长公共子序列长度（自底向上，滚动两行就够）
    next_row = [0] * (m + 1)
    for i in range(n - 1, -1, -1):
        row = [0] * (m + 1)
        match_row = match[i]
        for j in range(m - 1, -1, -1):
            row[j] = next_row[j + 1] + 1 if match_row[j] else max(next_row[j], row[j + 1])
        next_row = row
    return next_row[0]


def group_copies(
    documents: Mapping[str, Sequence[Sequence[float]]],
    *,
    max_distance: float = SAME_DOCUMENT_MAX_DISTANCE,
) -> list[list[str]]:
    """把内容相同的文书分到一组，返回**只有 2 份以上**的分组。

    输入/输出都用调用方给的键（一般是段 id），保持顺序稳定：
    组内第一个元素是「正本」，其后是副本；组的先后按首次出现顺序。

    调用方**必须先把不同文书名的条目分开**再传进来（见 `same_document_candidates`）：
    仅靠图像距离区分不了版式相近的两种单页表格，文书名是廉价且语义正确的硬约束。
    """
    groups: list[list[str]] = []
    for key, pages in documents.items():
        for group in groups:
            if documents_match(pages, documents[group[0]], max_distance=max_distance):
                group.append(key)
                break
        else:
            groups.append([key])
    return [g for g in groups if len(g) > 1]
