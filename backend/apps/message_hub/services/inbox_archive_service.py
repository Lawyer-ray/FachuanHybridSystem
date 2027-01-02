"""收件箱附件 → 本地「日期-事由」文件夹的归档。

**为什么需要它**：律师收材料是固定动作——邮箱来一批材料，就照
``2026.11.30-收到行政复议材料`` 这个格式在本地根目录下新建一个文件夹，把附件
全部放进去。这一步纯手工、且每次都要想看材料内容才起得出名字，正是 AI 该接的手。

**为什么是复制不是移动**：收件箱预览 / 下载 / 转材料包全都指着
``attachments_meta[].local_path`` 那份原文件。移动它等于把这批材料在系统里弄丢。

**为什么要问模型、又为什么允许降级**：文件夹名要概括「这批材料是什么」，只有读过内容
才写得出；但模型超时 / 输出不合法只是名字难看，不该让归档失败——所以命名失败退化成
「日期-收到<邮件主题>」，照旧落盘。

**有界取字**：PDF 只渲前 ``ARCHIVE_OCR_MAX_PAGES`` 页做 OCR，正文最多
``ARCHIVE_TEXT_LIMIT`` 字。归档命名只要判断「这是什么材料」，整本扫描件逐页 OCR
（一本 40 页）既慢又贵，而同步任务还在等这一轮跑完。
"""

from __future__ import annotations

import imaplib
import json
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.db import DatabaseError
from django.utils import timezone
from pydantic import BaseModel

from apps.core.exceptions import ValidationException
from apps.core.filesystem.browse_policy import FolderBrowsePolicy
from apps.core.filesystem.path_validator import FolderPathValidator
from apps.core.llm.exceptions import LLMError
from apps.core.llm.structured_output import StructuredValidationError, json_schema_instructions, parse_model_content
from apps.core.services.wiring import get_llm_service
from apps.core.utils.path import Path
from apps.message_hub.models import InboxArchive, InboxMessage, MessageSource
from apps.message_hub.services.base import MessageFetcher, resolve_media_attachment_path

logger = logging.getLogger("apps.message_hub")

#: 允许自动归档的来源类型。目前只有 IMAP：邮件是「一批材料一个文件夹」这个习惯的来源，
#: 一张网收件箱与材料包上传本身就是终点，再往本地搬一份没有收益。
ARCHIVE_SOURCE_TYPES: frozenset[str] = frozenset({"imap"})

#: 同步后单轮最多归档多少条，避免一次同步把历史存量全搬一遍。
AUTO_ARCHIVE_BATCH_LIMIT = 10

#: 一条消息归档失败后多久内不再重试（避免硬故障时每轮同步都刷一条 failed 台账）。
FAILED_RETRY_COOLDOWN = timedelta(hours=6)

#: PDF 取字时最多渲染的页数。
#: 2 页远远不够：真机那份 14 页扫描件的第 1-2 页是顺丰面单 + 一张身份证明书，
#: 「委托人名称：某某饲料实业有限公司」在第 3 页的授权委托书上——
#: 只读前两页就等于把最要紧的那句话扔了。8 页能覆盖「面单 + 授权委托书 + 合同首页」这种常见组合。
ARCHIVE_OCR_MAX_PAGES = 8

#: 喂给模型的正文上限。**不是越大越好**：真机喂 4000 字时模型会把注意力花在顺丰面单的
#: 条款与工号上，推理反而绕不出来（2026-11-30：3000 token 预算全被思辨吃光，JSON 一个字符都没出）。
#: 1500 字足够读到「谁 + 什么文书」，且能让它更快收敛。
ARCHIVE_TEXT_LIMIT = 1500

#: 已经抽到主体候选时，正文只需要「候选那几页」的上下文，再长反而是噪声。
ARCHIVE_TEXT_WITH_CANDIDATES_LIMIT = 800

#: 模型调用时限与输出上限：命名是小任务，超时就把这一轮让给降级命名。
#: 25s 实测不够（2026-11-30：默认模型带推理，单次命名要 30s+，超时就退成泛称），
#: 60s 留给推理；手动归档请求的前端超时同步提到 180s，仍有余量。
ARCHIVE_LLM_TIMEOUT_SECONDS = 60.0
#: **不能给小**：实测 admin 里配的默认模型带推理，400 token 会被思考过程吃光，
#: 真正的 JSON 一个字符都发不出来（2026-11-30 真机：Raw 全是 "We need answer only JSON…"）。
#: 一次命名不到 200 字的 JSON，给 1500 是不会浪费的。实测仍不够：通篇顺丰面单这类噪声正文
#: 会让它反复「核对到底是谁的材料」，1500 token 全花在思考上（2026-11-30 第二次真机），
#: 所以给到 3000——反正整个响应也就一二百字的 JSON，余量不花白不花。
ARCHIVE_LLM_MAX_TOKENS = 4000

#: PDF 页渲染 DPI。仓库内既有渲染链路用 150，这里略高一点点；再高对「认材料」没收益。
ARCHIVE_OCR_DPI = 160

#: 文件夹名上限（保前缀截断）：律师在 Finder 里看，太长反而不好认。
FOLDER_NAME_MAX_LEN = 60

#: 降级命名里「主题 / 首个附件名」被截断到多少字。
FALLBACK_TITLE_MAX_LEN = 20

#: 事由都定位不到当事人时用的泛称。律师自己也这么写（目录里真有「收到一大堆材料」）：
#: 泛称只是不好看，写错当事人却会让人找错材料。
GENERIC_TOPIC = "新扫描材料"

#: 投递噪声：这些词描述的是「邮件怎么寄来的」，不是「材料是什么」。
#: 2026-11-30 真机反例：模型把首张顺丰面单读成了主题，结果目录叫「收到法定代表人身份证明及顺丰运单」。
_NOISE_TOKENS: tuple[str, ...] = (
    "顺丰",
    "中通",
    "圆通",
    "韵达",
    "申通",
    "京东快递",
    "EMS",
    "邮政",
    "运单",
    "面单",
    "快递单",
    "快递",
    "物流",
    "签收",
    "打印",
    "工号",
    "扫描件",
    "扫描",
    "复印件",
    "再次收到",
    "又收到",
    "再次",
    "Attached Image",
    "Attached",
    "Image",
    "PDF",
    "附件",
)

#: **不包含当事人**的文书名：单靠它们无法定位「这是谁的材料」。
#: 它们的组合里剩不下其他实词时，名字就该交给 ``GENERIC_TOPIC``。
_UNGROUNDED_TOPICS: tuple[str, ...] = (
    "法定代表人身份证明",
    "法定代表人身份证明书",
    "身份证明",
    "身份证明书",
    "营业执照",
    "身份证",
    "授权委托书",
    "证明书",
    "材料",
    "文件",
    "证件",
)

#: 首尾悬着的连接词（删词之后才会露出来）。
_EDGE_CONNECTOR_RE = re.compile(r"^[\s及和与、，,·\-_]+|[\s及和与、，,·\-_]+$")

#: Windows / macOS 都不接受的控制字符与保留字符。``/`` 与 ``\`` 一并去掉，
#: 于是「不得出现路径分隔符」这条自动成立。
_ILLEGAL_NAME_CHARS_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_SPACE_RUN_RE = re.compile(r"\s+")
_LEADING_DATE_RE = re.compile(r"^\d{4}[.\-/年]\d{1,2}[.\-/月]\d{1,2}日?[\s\-_.]*")
_LEADING_RECEIVED_RE = re.compile(r"^收到[\s\-_.]*")

_PDF_SUFFIXES: frozenset[str] = frozenset({".pdf"})
_IMAGE_SUFFIXES: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff"})

#: 取附件字节可能抛的异常族（**不放宽成 Exception**，见 CLAUDE.md 红线）：
#: 本地读盘 ``OSError``、落盘名解析 ``ValueError``、来源侧 ``RuntimeError``、
#: IMAP 协议错误 ``imaplib.IMAP4.error``。与 ``inbox_sms_bridge._bridge_error_types`` 同口径。
_ATTACHMENT_ERROR_TYPES: tuple[type[BaseException], ...] = (
    ValidationException,
    ValueError,
    OSError,
    RuntimeError,
    imaplib.IMAP4.error,
)

#: 取字失败（渲染 / OCR）的异常族：图片解码错误是 ``OSError`` 子类，PyMuPDF 的错误
#: 是 ``RuntimeError`` 子类，OCR 依赖缺失是 ``ImportError``。取字失败**不让归档失败**。
_TEXT_ERROR_TYPES: tuple[type[BaseException], ...] = (OSError, RuntimeError, ValueError, TypeError, ImportError)

#: 单条归档失败的异常族：先在服务层写一条 ``status=failed`` 的记录，再把原异常上抛。
_ARCHIVE_ERROR_TYPES: tuple[type[BaseException], ...] = (
    ValidationException,
    OSError,
    RuntimeError,
    ValueError,
    DatabaseError,
)

_FILENAME_VALIDATOR = FolderPathValidator()


class ArchiveDigest(BaseModel):
    """模型对「这批材料」的判断（结构化输出契约，字段名即 JSON 键）。"""

    folder_name: str
    summary: str


_ARCHIVE_SYSTEM_PROMPT = "\n".join(
    [
        "你是律师助理。律师刚收到一批邮件附件，需要你给它们起一个本地文件夹名。",
        "命名格式固定为：YYYY.MM.DD-收到<当事人/主体 + 材料性质>。",
        "示例（都是律师真实目录里的写法）：",
        "- 2026.11.24-收到某某公司案件材料",
        "- 2026.11.20-收到行政复议案件通知书",
        "- 2026.11.04-收到一大堆材料（实在看不出主体时才这么写）",
        "规则：",
        "1. **先找主体**：公司名、当事人姓名、案号、案由、程序（复议/起诉/执行/上诉）——找到就写「主体 + 材料性质」，这才是律师能搜得到的东西。",
        "   公司名可适度简化：去掉行政区与「有限公司/股份有限公司」这类后缀，例如「某某市某某区某某饲料实业有限公司」→「某某饲料」，律师自己的目录就是这么写的。",
        "2. **找不到主体就宁可写泛称，绝对不要拿文书名凑数**：「法定代表人身份证明」「营业执照」「授权委托书」「身份证」「证明书」这些名称本身不包含当事人，单独使用时定位不到任何案件，必须写成「<当事人>的授权委托书」才有意义；主体不明就一律写「新扫描材料」。写错主体比写泛称更伤人。",
        "3. **不写投递信息**：运单、面单、快递单、顺丰/EMS/邮政、物流、签收、打印时间、工号、扫描件/复印件、页数、附件文件名（如 1234_001.pdf、Attached Image）都不是材料内容，一律不写。",
        "4. 用中文；整名（含日期前缀）不超过 40 个字；只输出 JSON，不要解释。",
        '5. 不得包含 / \\ : * ? " < > | 这些字符。',
        "6. summary 用一句话说明这批材料是什么、要做什么，给律师看；正文读不清就直说读不清，不要猜。",
        "7. **早退**：如果正文里读不到明确的当事人/公司/案由（只有运单、面单、身份证明书这类无法定位的东西），"
        + '立刻直接输出 {"folder_name": "新扫描材料", "summary": "<一句话说明读到了什么>"}，不要继续推敲。',
        "8. 直接把 JSON 写在回复里，不要写思考过程、不要写「We need…」这类分析，不要 Markdown 围栏。",
    ]
)


@dataclass(frozen=True)
class ArchiveResult:
    """一次归档的结果（``created=False`` 表示命中幂等，返回的是既有记录）。"""

    record: InboxArchive | None
    created: bool
    folder_path: str
    folder_name: str
    files: list[str]
    summary: str


@dataclass(frozen=True)
class _Digest:
    """命名结论：模型给的，或降级命名算出来的。"""

    folder_name: str
    summary: str
    model_name: str


@dataclass(frozen=True)
class _SourceFile:
    """一个待归档附件的本地可读路径（本地已有就用原文件，本地缺失才是临时副本）。"""

    name: str
    path: Path


def _safe_int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_folder_name(raw: str, fallback_date: date) -> str:
    """把任意候选名收成「``YYYY.MM.DD-收到<事由>``」形式的文件夹名。

    日期**一律用收到日期**：模型偶尔会自作主张写当天的日期或抄邮件正文里的日期，
    而律师的文件夹是按「收到这批材料的那天」排的；事由部分沿用模型给的。

    这里额外做两道**确定性**的活（不能只靠 prompt，模型总会漏）：
    1. 抹掉投递噪声（顺丰/运单/面单/快递/打印/工号/扫描件/Attached Image…）——
       这些说明的是「邮件怎么寄来的」，不是「材料是什么」；
    2. 事由只剩一个不足以定位的文书名（法定代表人身份证明/营业执照/授权委托书…）
       或干脆为空时，换成泛称泛称「新扫描材料」——**不知道当事人是谁的名字比泛称更糟**：
       律师事后搜「甲某」时搜不到，还会以为这个文件夹里的东西是别人的。

    纯函数（不碰 IO / DB），因此可以直接单测——这条规则错了会让归档目录散成一堆
    无日期前缀的文件夹，而那是人工事后最难修的一种脏数据。
    """
    cleaned = _ILLEGAL_NAME_CHARS_RE.sub("", str(raw or ""))
    cleaned = _SPACE_RUN_RE.sub(" ", cleaned.replace("..", "")).strip(" .")
    body = _LEADING_DATE_RE.sub("", cleaned)
    body = _LEADING_RECEIVED_RE.sub("", body).strip(" .-_")
    body = _strip_noise(body)
    prefix = f"{fallback_date:%Y.%m.%d}-收到"
    if not body:
        return prefix + GENERIC_TOPIC
    # 先拼前缀再截断：截断只能砍事由，不能把「日期-收到」这段砍没
    return (prefix + body)[:FOLDER_NAME_MAX_LEN].rstrip(" .")


def _strip_noise(body: str) -> str:
    """从候选事由里抹掉投递噪声与「无法定位」的文书名，返回能用的具事由（不行就空串）。

    两步都在抹字：第一步抹掉「邮件怎么寄来的」（顺丰/运单/面单/扫描件…）；
    第二步把「法定代表人身份证明」「营业执照」这类**本身不包含当事人**的文书名
    也抹掉，抹完什么都不剩就说明这个名字定位不到任何当事人，宁可交给泛称。
    ``及``/``和``/``、``这类连接词在删词后常会悬在结尾（「责任人证明及」），
    统一剪掉首尾连接词。
    """
    text = body
    for token in _NOISE_TOKENS:
        text = re.sub(re.escape(token), "", text, flags=re.IGNORECASE)
    text = _EDGE_CONNECTOR_RE.sub("", _SPACE_RUN_RE.sub(" ", text).strip())
    if not text:
        return ""

    residual = text
    for token in _UNGROUNDED_TOPICS:
        residual = residual.replace(token, "")
    residual = _EDGE_CONNECTOR_RE.sub("", residual)
    residual = re.sub(r"[\s.·、，,\-_]", "", residual)
    if len(residual) < 2:
        return ""
    # 名字里一个汉字都没有 = 扫描仪默认文件名（1238_001 / IMG_0001）或纯噪声，同样定位不到任何东西。
    if not re.search(r"[\u4e00-\u9fff]", text):
        return ""
    return text


def _fallback_title(subject: str, file_names: list[str]) -> str:
    """降级命名的「事由」部分：邮件主题优先，主题为空就用首个附件名的名字。"""
    clean_subject = _SPACE_RUN_RE.sub(" ", _ILLEGAL_NAME_CHARS_RE.sub("", str(subject or ""))).strip()
    if clean_subject:
        return clean_subject[:FALLBACK_TITLE_MAX_LEN]
    if file_names:
        return Path(file_names[0]).stem[:FALLBACK_TITLE_MAX_LEN]
    return GENERIC_TOPIC


def _parse_digest(raw: str) -> ArchiveDigest:
    """从模型回复里取出 ``ArchiveDigest``。

    为什么不能只用 ``parse_model_content``：admin 里配的默认模型会**先写一段思考**
    再给 JSON（2026-11-30 真机原文：``We need answer only JSON. …``），严格解析器
    对那段前缀直接判「不含 JSON」。这里先走严格解析，不行就把文本里**所有**
    ``{…}`` 候选从后往前试（思维链里的 JSON 片段通常不是最后一个完整对象），
    两级都失败才抛 ``StructuredValidationError`` 交给上层降级。
    只认 ``folder_name`` 非空的候选；``summary`` 缺失就置空。
    """
    text = (raw or "").strip()
    if not text:
        raise StructuredValidationError("模型返回为空", raw_text=text)
    try:
        return parse_model_content(text, ArchiveDigest)
    except StructuredValidationError:
        pass

    for candidate in reversed(_json_object_candidates(text)):
        try:
            payload = json.loads(candidate)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        name = str(payload.get("folder_name") or "").strip()
        if not name:
            continue
        return ArchiveDigest(folder_name=name, summary=str(payload.get("summary") or "").strip())
    raise StructuredValidationError("模型回复里找不到可用的 folder_name", raw_text=text)


def _json_object_candidates(text: str) -> list[str]:
    """枚举文本里所有**平衡**的花括号片段（含嵌套），按出现顺序返回。"""
    candidates: list[str] = []
    stack: list[int] = []
    for index, char in enumerate(text):
        if char == "{":
            stack.append(index)
        elif char == "}" and stack:
            start = stack.pop()
            candidates.append(text[start : index + 1])
    return candidates


def _attachment_file_name(att: dict[str, Any], part_index: int) -> str:
    """附件的落盘名：用户改过的名字 > 原始文件名 > 存储名。

    必须先剥成 basename 再过 ``sanitize_file_name``：手动上传路径的 ``filename``
    带相对子目录（压缩包展开的「子目录/文件.pdf」），而校验器见到分隔符是直接拒——
    不先剥的话，一条历史脏数据就能让整批归档失败。
    """
    for key in ("custom_filename", "original_filename", "filename"):
        raw = str(att.get(key) or "").strip()
        if not raw:
            continue
        base = raw.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not base or base in {".", ".."}:
            continue
        return _FILENAME_VALIDATOR.sanitize_file_name(base)
    return f"attachment_{part_index}"


def _text_kind(path: Path) -> str | None:
    """按扩展名判断能不能取字（PDF / 位图）；其余类型 v1 不取字。"""
    suffix = path.suffix.lower()
    if suffix in _PDF_SUFFIXES:
        return "pdf"
    if suffix in _IMAGE_SUFFIXES:
        return "image"
    return None


def _load_pymupdf() -> Any:
    """PyMuPDF 1.24 起包名是 ``pymupdf``，旧版本只有 ``fitz``（两者 API 完全相同）。"""
    try:
        import pymupdf
    except ImportError:  # pragma: no cover - 只有旧版本 PyMuPDF 才会走到
        import fitz as pymupdf  # type: ignore[no-redef]
    return pymupdf


def _render_pdf_pages(path: Path) -> list[bytes]:
    """把 PDF 前 ``ARCHIVE_OCR_MAX_PAGES`` 页渲染成 PNG 字节。"""
    pymupdf = _load_pymupdf()
    doc = pymupdf.open(str(path))
    try:
        pages = min(len(doc), ARCHIVE_OCR_MAX_PAGES)
        return [doc[index].get_pixmap(dpi=ARCHIVE_OCR_DPI).tobytes("png") for index in range(pages)]
    finally:
        doc.close()


def _ocr_page_text(image_bytes: bytes) -> str:
    """单页取字：与收件箱 ``POST /inbox/ocr`` 同一个识别入口，口径不另起一套。"""
    from apps.core.interfaces import ServiceLocator

    result = ServiceLocator.get_ocr_service().recognize_raw(image_bytes)
    texts = getattr(result, "txts", None) or []
    return "\n".join(str(text) for text in texts).strip()


#: 「自己不算当事人」：本所与律所整体都不收。
#: 律所按后缀整体排除（``_PARTY_NOISE_TOKENS`` 里的「律师事务所」）——素材里到处是本所的地址与落款，
#: 判成当事人就会把自家所名写进客户材料的文件夹。代价是「对方当事人是律所」这种情况识别不到，
#: 那在本仓库的业务里基本不存在。
_OWN_FIRM_TOKENS: tuple[str, ...] = ("本所", "我方")

#: 能构成「主体」的机构后缀。**故意不含「中心」**——地址里的楼宇名（「某某国际中心」）会混进来。
_ORG_SUFFIXES: tuple[str, ...] = (
    "股份有限公司",
    "有限责任公司",
    "有限公司",
    "分公司",
    "事务所",
    "银行",
    "集团",
    "医院",
    "学校",
    "厂",
)

#: 「这一行写的就是当事人」的字段名，**顺序即优先级**。
#: 刻意不含运单上的「制造单位 / 寄件人 / 收件人」——真机那份材料里「制造单位」写在面单上，
#: 排到「委托人名称」前面就会把快递袋子上的厂家当成当事人。
_PARTY_LABELS: tuple[str, ...] = (
    "委托人名称",
    "委托人姓名",
    "委托人",
    "甲方",
    "当事人",
    "申请人",
    "被申请人",
    "原告",
    "被告",
    "第三人",
)

#: 地址行里的机构名不是当事人（真机抽到过「地址：某市某路5号某国际中心」这种楼宇名）。
_ADDRESS_LINE_TOKENS: tuple[str, ...] = ("地址", "住所", "住址", "层", "楼层", "室")

#: 投递面单 / 银行账户行里的噪声：这些行里的机构名不是当事人
#: （真机：快递封套的「制造单位：某某纸业有限公司」、回款条款的「开户行：某某银行股份有限公司」）。
_DELIVERY_LINE_NOISE: tuple[str, ...] = (
    "制造单位",
    "生产日期",
    "制造日期",
    "数量",
    "工号",
    "运单",
    "快递单",
    "面单",
    "收件人",
    "寄件人",
    "开户行",
    "开户银行",
    "帐号",
    "账号",
    "帐户名称",
    "开户",
)

#: 信封 / 快递面单页的识别信号；命中 >=2 个且非法律正文时，整页都不当候选来源。
_ENVELOPE_PAGE_SIGNALS: tuple[str, ...] = (
    "运单",
    "运单区",
    "快递",
    "制造单位",
    "生产日期",
    "收件人",
    "寄件人",
    "面单",
    "物流",
    "签收",
    "95338",
    "sf-express",
    "11183",
    "热敏单粘贴处",
    "网购退货",
    "包装编码",
)

#: 强快递封套指纹：命中任意两项即可判定为快递封套，即使手写备注里写了「合同/律师事务所」也不放行。
_STRONG_ENVELOPE_MARKERS: tuple[str, ...] = (
    "95338",
    "sf-express",
    "运单区",
    "热敏单粘贴处",
    "制造单位",
    "包装编码",
    "11183",
)

#: 法律文书信号：面单页里偶尔会印「合同」等字样，但不会有成段的甲方/委托人条款。
_LEGAL_DOC_SIGNALS: tuple[str, ...] = (
    "甲方",
    "乙方",
    "委托人",
    "合同",
    "原告",
    "被告",
    "第三人",
    "当事人",
    "申请人",
    "被申请人",
    "律师事务所",
    "法院",
    "判决",
    "起诉",
    "授权委托书",
    "协议书",
    "律师函",
    "合同编号",
)

#: 机构名内部可能出现的「非正文字符」：半角 / 全角 / 不间断空格、阿拉伯数字。
#:
#: 为什么必须放进字符类：扫描件走 OCR 后，名字经常被**断行或断词**（`…制品有限 公司`、
#: `…制品\u3000股份有限公司`），字符类一旦不含空白，真名就永远拼不回来——而断下来的
#: 那截尾巴（`股份有限公司`）却能独立过闸，于是碎片取代了真名。数字同理（`…制品2有限公司`）。  # privacy-allow 泛指碎片示例
_ORG_INNER_CHARS = r"\u4e00-\u9fffA-Za-z（）()\s\d\u00a0"

_ORG_RE = re.compile(r"[" + _ORG_INNER_CHARS + r"]{2,25}?(?:" + "|".join(_ORG_SUFFIXES) + ")")

#: 匹配文本里出现了几个机构后缀。>1 说明这段跨过了两个名字的边界（`甲公司 乙公司` 被拼成了
#: 一个），必须当碎片丢掉——否则两个当事人会被粘成一个不存在的名字。
_ORG_SUFFIX_COUNT_RE = re.compile("|".join(_ORG_SUFFIXES))

#: 机构名内部的空白（半角 / 全角 / 不间断），匹配后一律删掉。
_ORG_INNER_SPACE_RE = re.compile(r"[\s\u00a0]+")

#: 正则没有左边界锚，正文里紧贴着名字的过渡词会被一起吃进名字（实测抽到过
#: 「拟就某某市某某灯饰配件有限公司」「甲方拟就…」）。这样的名字去 `icontains`
#: 查库一条也查不到，而真名就在里面。
#: **只收多字、且不可能出现在字号开头的词**：单字（「向」「和」）会误伤
#: 「向荣集团有限公司」「和平集团有限公司」这类真名。
_ORG_LEAD_NOISE: tuple[str, ...] = (
    "委托人名称",
    "被申请人",
    "申请人",
    "委托人",
    "当事人",
    "第三人",
    "原告",
    "被告",
    "甲方",
    "乙方",
    "丙方",
    "拟就",
    "现就",
    "兹就",
)


def _strip_org_lead_noise(name: str) -> str:
    """删掉名字开头粘进来的过渡词（`拟就某某有限公司` → `某某有限公司`）。

    反复删直到不再命中（`甲方拟就某某有限公司` 这种双重粘料也要剥干净）。
    删完不足 4 字就原样返回：宁可留一个查不到的长名，也不要把名字削成碎片。
    """
    current = name
    for _ in range(4):
        stripped = current
        for token in _ORG_LEAD_NOISE:
            if stripped.startswith(token) and len(stripped) > len(token) + 3:
                stripped = stripped[len(token) :]
                break
        if stripped == current:
            break
        current = stripped
    return current if len(current) >= 4 else name


def _is_envelope_page(text: str) -> bool:
    """这一页像不像快递面单 / 信封（而不是法律文书）。

    面单页上的「制造单位」「寄件人」「收件人」是物流信息，不是当事人。
    - 命中 ≥2 个强快递封套指纹（95338 / sf-express / 运单区 / 制造单位 / 包装编码 / 热敏单粘贴处）
      时直接判为封套页，防止手写备注里的「寄合同」或收件人里的「律师事务所」把封套误判成正文；
    - 其余情况需同时命中至少两个物流信号、且没有任何法律文书信号。
    """
    content = text or ""
    lower = content.lower()
    if sum(1 for token in _STRONG_ENVELOPE_MARKERS if token in lower) >= 2:
        return True
    if any(token in content for token in _LEGAL_DOC_SIGNALS):
        return False
    signals = sum(1 for token in _ENVELOPE_PAGE_SIGNALS if token in lower)
    return signals >= 2


def _party_candidates(page_texts: list[str], limit: int = 5) -> list[str]:
    """从逐页文本里抽「这批材料的主体」候选（有字段位置的优先，其次按出现次数）。

    这是这次真机事故的直接产物：模型只看到面单时，唯一能抓住的就只能是快递公司；
    但材料本身第一页就有「委托人名称：…」。把这些名字**先确定性抽出来**再交给模型，
    它就不需要凭运气在 1500 字里碰上那句话。
    纯函数，可直接单测。
    """
    labeled = _labeled_party_names(page_texts)

    counts: dict[str, int] = {}
    for text in page_texts:
        # 整页像快递面单/信封时，整页的机构名都不是当事人（真机：顺丰封套的制造单位）。
        if _is_envelope_page(text):
            continue
        for line in (text or "").splitlines():
            # 制造单位 / 运单 / 开户行 / 账号这类字段里的机构名不是当事人。
            if any(token in line for token in _DELIVERY_LINE_NOISE):
                continue
            if any(token in line for token in _ADDRESS_LINE_TOKENS) and not any(
                label in line for label in _PARTY_LABELS
            ):
                continue
            # 在**空白已删掉**的那份行文本上找：OCR 会把名字连同后缀拆成两行/两段
            # （`…制品有限 公司`），不先把空白去掉，`有限公司` 这个后缀永远拼不起来。
            for match in _ORG_RE.finditer(_collapse_org_whitespace(line)):
                name = _normalize_party(match.group(0))
                if name:
                    counts[name] = counts.get(name, 0) + 1

    ordered = list(labeled)
    for name, _count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        # 已经作为「委托人名称」出现过的整名，不再被它的片段挤进来
        if any(name in kept for kept in ordered):
            continue
        ordered.append(name)
    return ordered[:limit]


#: 出现在「机构名」位置上、但其实是条款措辞的碎片（真机抽取出过「）甲方单方面又委托其他律师事务所」）。
_PARTY_NOISE_TOKENS: tuple[str, ...] = (
    "律师事务所",
    "单方面",
    "其他律师",
    "本合同",
    "条款",
    "约定",
    "盖章",
    "签署",
)

#: 字段位置上的自然人姓名形态：2–6 个汉字，允许少数民族姓名里的间隔号。
_LABELED_PERSON_RE = re.compile(r"^[\u4e00-\u9fff·]{2,6}$")

#: 标签位上其实是标签词 / 套话 / 动作词，不能当自然人姓名。
_LABELED_PERSON_NOISE: tuple[str, ...] = (
    "甲方",
    "乙方",
    "丙方",
    "委托人",
    "委托人名称",
    "当事人",
    "申请人",
    "被申请人",
    "原告",
    "被告",
    "第三人",
    "本人",
    "姓名",
    "名称",
    "名字",
    "签名",
    "签署",
    "签字",
    "盖章",
    "签章",
    "双方",
    "各方",
    "一方",
    "对方",
    "答辩",
    "上诉",
    "应诉",
    "起诉",
    "辩称",
    "诉称",
    "承担",
    "履行",
    "负责",
    "同意",
    "确认",
    "承诺",
    "保证",
    "支付",
    "收取",
    "签订",
    "违约",
    "赔偿",
    "提供",
    "配合",
    "协助",
    "应当",
    "不得",
    "有权",
    "按照",
    "依照",
    "根据",
    "依法",
    "共同",
    "自行",
    "及时",
    "如实",
    "全面",
    "委托",
    "代理",
    "授权",
    "律师",
    "合同",
    "协议",
    "条款",
    "约定",
    "材料",
    "证据",
    "意见",
    "声明",
    "通知",
    "日期",
    "地址",
    "电话",
    "本院",
    "法定代表人",
    "负责人",
    "委托代理人",
    "代理人",
    "受托人",
    "联系人",
    "身份证",
    "证件",
    "住址",
    "住所",
    "单位",
    "职务",
    "性别",
    "民族",
    "出生",
    "编号",
    "案号",
    "案由",
    "诉讼",
    "请求",
    "事实",
    "理由",
    "依据",
    "法律",
    "此致",
    "具状",
)

#: `甲方（委托人）：张三` / `乙方（广州）律师事务所` 这种带括号的写法：开头的括号标签要剥掉，
#: 但括号后面紧跟机构后缀的整段是机构名，不能让括号前的字被当成自然人。
_LABEL_PAREN_PREFIX_RE = re.compile(r"^[（(【\[]([^）)】\]]{0,12})[）)】\]]\s*[：:]?\s*")

#: 自然人分支也要拒掉机构字样：机构名必须走 ``_normalize_party``，不在这里重复计数。
_PERSON_ORG_TOKENS: tuple[str, ...] = (
    *_ORG_SUFFIXES,
    "公司",
    "企业",
    "有限",
    "股份",
    "责任",
    "中心",
    "律所",
    "事务所",
    "银行",
    "法院",
    "检察院",
    "委员会",
    "政府",
    "医院",
    "学校",
    "集团",
)


def _normalize_labeled_person(value: str) -> str:
    """把字段位置上的自然人姓名收成可用的名字；不合格返回空串。

    只收纯中文姓名（可含少数民族间隔号），排除标签词、条款噪声、我方与机构字样。
    机构名走 ``_normalize_party``，不在这里处理。
    """
    name = _collapse_org_whitespace((value or "").strip().strip("（）()【】[]「」『』：:，,。；;、\"'“”‘’"))
    if not name or not _LABELED_PERSON_RE.fullmatch(name):
        return ""
    # 至少两个汉字：挡住「··」「张·」这类只剩间隔号的残片。
    if sum(1 for char in name if "\u4e00" <= char <= "\u9fff") < 2:
        return ""
    if name.startswith("·") or name.endswith("·"):
        return ""
    if any(token in name for token in _OWN_FIRM_TOKENS):
        return ""
    if any(token in name for token in _PARTY_NOISE_TOKENS):
        return ""
    if any(token in name for token in _LABELED_PERSON_NOISE):
        return ""
    if any(token in name for token in _PERSON_ORG_TOKENS):
        return ""
    return name


def _labeled_party_names(page_texts: list[str]) -> list[str]:
    """只认「字段位置」的当事人（委托人名称/甲方/当事人…），按标签优先级返回。

    早退闸门用它而不是 ``_party_candidates``：全篇扫出来的机构名（比如面单上的制造单位）
    在只有两页时就会出现，拿它当早退条件会让真正写着「委托人名称」的那一页被跳过。

    标签位置先按机构名清洗（``_normalize_party``），不是机构时再按自然人规则收：
    自然人当事人（委托代理合同、律师函的甲方/委托人）本来就没有机构后缀，
    只走机构分支会全被拒掉，候选恒为空。
    """
    names: list[str] = []
    for label in _PARTY_LABELS:
        for text in page_texts:
            for line in (text or "").splitlines():
                # 标签本身也可能被 OCR 拆开（`甲　方：…`），所以用一个「字间允许空白」的
                # 模式去定位，再按 match.end() 在**原文**上切——不用折叠后的文本算下标，
                # 折叠会删字符，下标会整体前移（第一版就是这么错的）。
                pattern = _label_pattern(label)
                found = pattern.search(line)
                if found is None:
                    continue
                remainder = line[found.end() :].lstrip("名称:： \t\u3000")
                # `委托人姓名：张三` 被更短的 `委托人` 命中时，后面会剩下 `姓名 张三`。
                remainder = re.sub(r"^(?:姓名|名称|名字)[\s:：\t\u3000]*", "", remainder)
                # `甲方（委托人）：张三` → 先剥掉开头的括号标签，再取名字。
                remainder = _LABEL_PAREN_PREFIX_RE.sub("", remainder, count=1)
                # 首段按空白/逗号/顿号/括号分句；括号必须保留整段给机构分支（`某某（广州）律师事务所`）。
                full = re.split(r"[\s，,；;、]", remainder, maxsplit=1)[0].strip(" ：:）)")
                bare = re.split(r"[（(]", full, maxsplit=1)[0].strip(" ：:）)")
                # 候选顺序：完整首段（机构优先）→ 去空白（OCR 断字）→ 括号前的人名段。
                candidates: list[str] = []
                for extra in (full, _collapse_org_whitespace(full), bare, _collapse_org_whitespace(bare)):
                    if extra and extra not in candidates:
                        candidates.append(extra)
                # 完整首段里带机构字样（`某某（广州）律师事务所` / `某某（广州）科技有限公司`）：
                # 整段是机构名，绝不能让括号前那几个字被当成自然人姓名。
                org_head = any(token in full for token in (*_ORG_SUFFIXES, *_PERSON_ORG_TOKENS))
                for candidate in candidates:
                    cleaned = _normalize_party(candidate)
                    if not cleaned and not org_head:
                        cleaned = _normalize_labeled_person(candidate)
                    if cleaned:
                        if cleaned not in names:
                            names.append(cleaned)
                        break
    return names


#: 标签在 OCR 文本里可能被拆开（`甲　方` / `甲 方`），所以每个标签都编一个
#: 「字间允许任意空白」的模式。懒构造并缓存，模块导入时不算这些正则。
_LABEL_PATTERNS: dict[str, re.Pattern[str]] = {}


def _label_pattern(label: str) -> re.Pattern[str]:
    """`委托人名称` → 允许字间空白的模式（命中位置在**原文**上，可直接拿来切片）。"""
    cached = _LABEL_PATTERNS.get(label)
    if cached is None:
        cached = re.compile(r"[\s\u00a0]*".join(re.escape(char) for char in label))
        _LABEL_PATTERNS[label] = cached
    return cached


def _collapse_org_whitespace(name: str) -> str:
    """删掉机构名内部的空白（OCR 断行/断词的副产物）。"""
    return _ORG_INNER_SPACE_RE.sub("", name or "")


def _normalize_party(value: str) -> str:
    """把一段候选文本收成可用的机构名；不合格返回空串。

    **返回值就是该写进候选清单的名字**（不是原始切片）：正文里粘进来的过渡词会被剥掉，
    OCR 断行产生的内部空白会被删掉。判定与清洗必须是同一个函数——否则会出现
    「`_is_usable_party('拟就某某有限公司')` 判 True，但清单里存的是带 `拟就` 的原串，
    拿去 `icontains` 查库一条也命中不了」这种静默失效。
    """
    name = _collapse_org_whitespace((value or "").strip().strip("（）()：:，,。；;"))
    name = _strip_org_lead_noise(name)
    if len(name) < 4:
        return ""
    if any(token in name for token in _OWN_FIRM_TOKENS):
        return ""
    if any(token in name for token in _PARTY_NOISE_TOKENS):
        return ""
    # 裸后缀碎片：「股份有限公司」能拆成 `前缀=股份` + `后缀=有限公司` 通过 fullmatch，
    # 因为 `_ORG_SUFFIXES` 自己就后缀套后缀（股份有限公司 ⊃ 有限公司）。这种名字去
    # `icontains` 等于「全库所有股份公司」，实测一条碎片能捞出 11 个无关案件。
    # 判据：整名不得以任一后缀**开头**——真名的开头一定是行政区划或字号。
    if any(name.startswith(suffix) for suffix in _ORG_SUFFIXES):
        return ""
    if len(_ORG_SUFFIX_COUNT_RE.findall(name)) > 1:
        return ""
    return name if _ORG_RE.fullmatch(name) else ""


def _is_usable_party(value: str) -> bool:
    """够长、不是我方、不是条款碎片、也**不是一个裸后缀**的机构名。"""
    return bool(_normalize_party(value))


def _compose_excerpt(page_texts: list[str], candidates: list[str]) -> str:
    """拼给模型的正文：**先放含主体候选的那几页**，再补前几页。

    顺序就是权重：``ARCHIVE_TEXT_LIMIT`` 一截断，排在后面的内容模型根本看不到。
    所以不能简单「按页序拼完再截断」——那样 1500 字全花在面单条款上。
    """
    top = candidates[0] if candidates else ""
    preferred: list[str] = []
    rest: list[str] = []
    for text in page_texts:
        if not (text or "").strip():
            continue
        (preferred if top and top in text else rest).append(text)
    limit = ARCHIVE_TEXT_WITH_CANDIDATES_LIMIT if candidates else ARCHIVE_TEXT_LIMIT
    return "\n".join(preferred + rest).strip()[:limit]


def _existing_folder_names(root: Path, limit: int = 20) -> list[str]:
    """根目录下**已有**的文件夹名（新的在前），作为模型的命名参照。

    为什么值得多读一次目录：律师的命名是有既有语料的（同一批当事人会在多个日期出现），
    把最近 20 个名字喂给模型，「这是谁的材料」就从「凭空猜」变成「对齐到已有写法」。
    读不到目录不算错误——这只是提升项，返回空列表即可。
    """
    try:
        names = [item.name for item in root.iterdir() if item.is_dir() and not item.name.startswith(".")]
    except OSError:
        return []
    # 名字以 YYYY.MM.DD 开头，倒序即「最近的在前」
    names.sort(reverse=True)
    return names[:limit]


def _dedupe_path(target: Path) -> Path:
    """同名目标（文件夹或文件）依次加 `` (2)``、`` (3)``… 直到不重名。

    律师连收两批同名材料是常态，直接覆盖等于把上一批材料删掉。
    """
    if not target.exists():
        return target
    if target.is_dir():
        stem, suffix = target.name, ""
    else:
        stem, suffix = target.stem, target.suffix
    for index in range(2, 100):
        candidate = target.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise ValidationException(
        "同名条目过多，无法自动命名",
        code="ARCHIVE_NAME_CONFLICT",
        errors={"name": target.name},
    )


def _parent_within_roots(policy: FolderBrowsePolicy, resolved: Path) -> str | None:
    """已解析路径的父目录（不在允许浏览的根内则为 None，前端据此不显示「上一层」）。"""
    parent = resolved.parent
    for root in policy.get_browse_roots():
        if parent.is_relative_to(root):
            return str(parent)
    return None


def browse_archive_folders(path: str) -> dict[str, Any]:
    """列本地子目录，供前端挑「自动归档根目录」（空 ``path`` 时给出允许浏览的根）。

    放在本模块而不是新开一个服务：唯一的消费方就是归档根目录选择，而根目录的合法性
    校验（``resolve_under_allowed_roots``）本来只在这里做——两处各写一份迟早漂移。
    越界 / 网络路径 / 不存在目录一律由 policy 抛 ``ValidationException``（4xx）。
    """
    policy = FolderBrowsePolicy()
    raw = (path or "").strip()
    if not raw:
        return {
            "path": "",
            "parent": None,
            "dirs": [{"name": root.name or str(root), "path": str(root)} for root in policy.get_browse_roots()],
        }
    resolved = policy.resolve_under_allowed_roots(raw)
    return {
        "path": str(resolved),
        "parent": _parent_within_roots(policy, resolved),
        "dirs": policy.list_subdirs(str(resolved)),
    }


class InboxArchiveService:
    """把一条收件箱消息的附件复制进本地「日期-事由」文件夹。"""

    def archive(self, msg: InboxMessage, *, trigger: str = "manual") -> ArchiveResult:
        """归档一条消息，返回落盘位置与本次是否新建记录。

        失败口径（契约允许二选一；这里按**失败性质**分成两类，理由见下）：

        - **校验类失败不写记录**：来源不支持 / 没配根目录 / 没附件 / 根目录不可用，
          都是**配置**问题而不是这条消息的问题。给每条消息记一条 ``failed``
          只会把「去改配置」这条真正该做的事埋进一堆重复记录里。
        - **落盘类失败写一条 ``status=failed`` 记录后原样上抛**：附件取不到、目标目录
          不可写、磁盘满——这些是这条消息独有的问题，必须留痕（含 error 明细），
          由调用方决定兜不兜（同步任务兜住并记 warning，人工端点抛 400）。

        Args:
            msg: 待归档的收件箱消息（附件以 ``attachments_meta`` 描述）。
            trigger: 触发通道（``auto`` / ``manual``），只用于记录与日志区分。

        Raises:
            ValidationException: 来源不支持（``SOURCE_NOT_SUPPORTED``）/ 没配根目录
                （``NO_ARCHIVE_ROOT``）/ 没附件（``NO_ATTACHMENTS``）/ 根目录不可用
                （policy 的 ``BROWSE_*``）——这几种**不写记录**；附件全部取不到
                （``ATTACHMENTS_UNAVAILABLE``）属于这条消息自己的问题，会先写一条
                failed 记录再抛。
            OSError: 建目录或复制文件失败（已写过 failed 记录）。
        """
        self._validate(msg)
        existing = self._find_success(msg)
        if existing is not None:
            logger.info(
                "收件箱消息已归档过，跳过重复归档: inbox_pk=%s trigger=%s folder=%s",
                msg.pk,
                trigger,
                existing.folder_path,
            )
            return ArchiveResult(
                record=existing,
                created=False,
                folder_path=existing.folder_path,
                folder_name=existing.folder_name,
                files=[str(name) for name in (existing.file_names or [])],
                summary=existing.summary,
            )

        attachments = [
            att for att in (msg.attachments_meta or []) if isinstance(att, dict) and not att.get("is_inline")
        ]
        received_date = timezone.localdate(msg.received_at)
        # 根目录不存在就让人去改配置，**不自动建**：注册表里的根目录是律师自己定的坐标系，
        # 静默 mkdir 出一个空目录只会让下次归档落到一个谁也没预期的位置。
        root = FolderBrowsePolicy().resolve_under_allowed_roots(str(msg.source.auto_archive_root or "").strip())
        examples = _existing_folder_names(root)

        folder_name = ""
        folder_path = ""
        files: list[str] = []
        summary = ""
        model_name = ""
        try:
            with tempfile.TemporaryDirectory(prefix="inbox-archive-") as work_dir:
                source_files = self._materialize(msg, attachments, Path(work_dir))
                text, candidates = self._extract_text(source_files)
                digest = self._digest(
                    msg,
                    [item.name for item in source_files],
                    text,
                    received_date,
                    examples=examples,
                    candidates=candidates,
                )
                folder_name = _safe_folder_name(digest.folder_name, received_date)
                summary = digest.summary.strip()
                model_name = digest.model_name
                folder = _dedupe_path(root / folder_name)
                folder.mkdir(parents=True, exist_ok=True)
                files = self._copy_files(source_files, folder)
                folder_path = str(folder)
        except _ARCHIVE_ERROR_TYPES as exc:
            self._record_failure(msg, trigger=trigger, folder_name=folder_name, error=exc)
            raise

        record = InboxArchive.objects.create(
            inbox_message=msg,
            folder_name=folder_name,
            folder_path=folder_path,
            file_names=files,
            summary=summary,
            model_name=model_name,
            trigger=trigger,
            status=InboxArchive.Status.SUCCESS,
        )
        logger.info(
            "收件箱附件已归档: inbox_pk=%s trigger=%s folder=%s files=%d",
            msg.pk,
            trigger,
            folder_path,
            len(files),
        )
        return ArchiveResult(
            record=record,
            created=True,
            folder_path=folder_path,
            folder_name=folder_name,
            files=files,
            summary=summary,
        )

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _validate(self, msg: InboxMessage) -> None:
        source_type = msg.source.source_type
        if source_type not in ARCHIVE_SOURCE_TYPES:
            raise ValidationException(
                "该来源的消息不支持自动归档到本地文件夹",
                code="SOURCE_NOT_SUPPORTED",
                errors={"source_type": source_type},
            )
        if not str(msg.source.auto_archive_root or "").strip():
            raise ValidationException(
                "该消息来源还没配置「自动归档根目录」",
                code="NO_ARCHIVE_ROOT",
                errors={"auto_archive_root": "留空=不自动归档"},
            )
        attachments = [
            att for att in (msg.attachments_meta or []) if isinstance(att, dict) and not att.get("is_inline")
        ]
        if not msg.has_attachments or not attachments:
            raise ValidationException(
                "这条消息没有附件，无法归档",
                code="NO_ATTACHMENTS",
                errors={"message": "没有可归档的附件"},
            )

    def _find_success(self, msg: InboxMessage) -> InboxArchive | None:
        return InboxArchive.objects.filter(inbox_message=msg, status=InboxArchive.Status.SUCCESS).first()

    def _materialize(self, msg: InboxMessage, attachments: list[dict[str, Any]], work_dir: Path) -> list[_SourceFile]:
        """把每个附件变成「一个本地可读路径」：本地已有就直接用，本地缺失才回源取字节。

        回源取到的字节先落到本轮临时目录，后面统一 ``shutil.copy2``——
        **复制不移动**，收件箱预览与下载仍指着原文件。
        """
        from apps.message_hub.services import get_fetcher

        fetcher: MessageFetcher = get_fetcher(msg.source.source_type, msg.source)
        source_files: list[_SourceFile] = []
        for att in attachments:
            part_index = _safe_int(att.get("part_index", -1))
            name = _attachment_file_name(att, part_index)
            local = resolve_media_attachment_path(str(att.get("local_path") or ""))
            if local is not None:
                source_files.append(_SourceFile(name=name, path=Path(str(local))))
                continue
            try:
                content, _served_name, _content_type = fetcher.download_attachment(
                    msg.source, msg.message_id, part_index
                )
            except _ATTACHMENT_ERROR_TYPES as exc:
                logger.warning(
                    "收件箱附件取不到，归档跳过该附件: inbox_pk=%s part_index=%s name=%s error=%s",
                    msg.pk,
                    part_index,
                    name,
                    exc,
                )
                continue
            staged = work_dir / f"{len(source_files)}_{name}"
            staged.write_bytes(content)
            source_files.append(_SourceFile(name=name, path=staged))
        if not source_files:
            raise ValidationException(
                "这条消息的附件都取不到，无法归档",
                code="ATTACHMENTS_UNAVAILABLE",
                errors={"attachments": len(attachments)},
            )
        return source_files

    def _extract_text(self, source_files: list[_SourceFile]) -> tuple[str, list[str]]:
        """粗略取字：PDF 看前若干页、图片看整张；取不到/取失败都只是少一段提示。

        返回 ``(喂模型的正文, 主体候选)``。两者一起算是因为「哪几页值得先喂」
        依赖「主体出现在哪一页」——分成两次遍历会多留一处口径。

        取字失败**绝不能让归档失败**——名字难看远好过材料没进文件夹。
        """
        parts: list[str] = []
        for item in source_files:
            kind = _text_kind(item.path)
            if kind is None:
                continue
            try:
                pages = [item.path.read_bytes()] if kind == "image" else _render_pdf_pages(item.path)
                for page in pages:
                    page_text = _ocr_page_text(page)
                    # 快递面单 / 信封页整页不是法律文书内容：不拼进给模型的正文，也不当候选来源。
                    if _is_envelope_page(page_text):
                        continue
                    parts.append(page_text)
                    # 早退：前几页里已经读到「委托人名称/甲方」这种字段，就没必要把整本 OCR 完
                    # （真机：14 页扫描件第 3 页就有委托人，读完 8 页纯属浪费 ~15 秒）
                    if len(parts) >= 2 and _labeled_party_names(parts):
                        break
            except _TEXT_ERROR_TYPES as exc:
                logger.warning(
                    "收件箱附件取字失败，仅凭文件名与主题命名: file=%s kind=%s error=%s",
                    item.name,
                    kind,
                    exc,
                )
                continue
        candidates = _party_candidates(parts)
        return _compose_excerpt(parts, candidates), candidates

    def _digest(
        self,
        msg: InboxMessage,
        file_names: list[str],
        text: str,
        received_date: date,
        *,
        examples: list[str] | None = None,
        candidates: list[str] | None = None,
    ) -> _Digest:
        """问模型要文件夹名与摘要；模型不可用就退化成「日期-收到<主题>」。"""
        messages = [
            {
                "role": "system",
                "content": "\n\n".join([_ARCHIVE_SYSTEM_PROMPT, json_schema_instructions(ArchiveDigest)]),
            },
            {
                "role": "user",
                "content": _build_user_prompt(msg, file_names, text, received_date, examples or [], candidates or []),
            },
        ]
        try:
            response = get_llm_service().chat(
                messages=messages,
                temperature=0.0,
                max_tokens=ARCHIVE_LLM_MAX_TOKENS,
                timeout_seconds=ARCHIVE_LLM_TIMEOUT_SECONDS,
                caller="message_hub.inbox_archive",
            )
            digest = _parse_digest(str(response.content or ""))
        except (LLMError, StructuredValidationError, OSError, ValueError, RuntimeError) as exc:
            logger.warning(
                "归档命名问模型失败，退化成邮件主题命名: inbox_pk=%s error=%s",
                msg.pk,
                exc,
            )
            return _Digest(folder_name=_fallback_title(msg.subject, file_names), summary="", model_name="")
        return _Digest(
            folder_name=digest.folder_name,
            summary=digest.summary,
            model_name=str(getattr(response, "model", "") or "")[:100],
        )

    def _copy_files(self, source_files: list[_SourceFile], folder: Path) -> list[str]:
        """逐个复制（保留 mtime，便于 Finder 里按时间排），返回落盘后的文件名。"""
        copied: list[str] = []
        for item in source_files:
            target = _dedupe_path(folder / item.name)
            shutil.copy2(str(item.path), str(target))
            copied.append(target.name)
        return copied

    def _record_failure(self, msg: InboxMessage, *, trigger: str, folder_name: str, error: BaseException) -> None:
        """留痕失败（status=failed）——重试不受阻，因为 FK 不是 OneToOne。"""
        logger.warning(
            "收件箱归档失败: inbox_pk=%s trigger=%s folder_name=%s error=%s",
            msg.pk,
            trigger,
            folder_name,
            error,
        )
        InboxArchive.objects.create(
            inbox_message=msg,
            folder_name=folder_name,
            folder_path="",
            file_names=[],
            summary="",
            model_name="",
            trigger=trigger,
            status=InboxArchive.Status.FAILED,
            error=str(error)[:2000],
        )


def _build_user_prompt(
    msg: InboxMessage,
    file_names: list[str],
    text: str,
    received_date: date,
    examples: list[str] | None = None,
    candidates: list[str] | None = None,
) -> str:
    names = "\n".join(f"- {name}" for name in file_names) or "-（无）"
    body = text or "（未取到正文，只能凭文件名与主题判断）"
    blocks = [
        f"收到日期：{received_date:%Y.%m.%d}",
        f"邮件主题：{msg.subject or '（无主题）'}",
        f"发件人：{msg.sender or '（未知）'}",
        "附件文件名：",
        names,
    ]
    if candidates:
        blocks += [
            "",
            "从正文里抽取的主体名（按可信度排序，已剔除我方律所；括号里是它出现的字段/次数）：",
            "\n".join(f"- {name}" for name in candidates),
            "命名时优先用排在第一位、且与材料性质相符的那个主体；**不要**选我方律所、快递公司或地址。",
        ]
    if examples:
        blocks += [
            "",
            "这个目录里已有的文件夹名（照这个风格；若能对上其中某个当事人/案件，就沿用它的主体写法）：",
            "\n".join(f"- {name}" for name in examples),
        ]
    blocks += ["", f"附件正文（前 {ARCHIVE_TEXT_LIMIT} 字，可能残缺）：", body]
    return "\n".join(blocks)


def auto_archive_ready(source: MessageSource) -> bool:
    """该来源是否开了自动归档（根目录与起始时间都配了才算开）。

    同步每轮都会问一次，所以这里必须是**纯内存**判断：没配的时候一次 DB 往返都不该有。
    """
    return bool(str(source.auto_archive_root or "").strip()) and source.auto_archive_since is not None


def auto_archive_for_source(source: MessageSource) -> dict[str, int]:
    """把一个来源新到的邮件自动归档到本地文件夹（同步任务尾部调用）。

    ``auto_archive_root`` 或 ``auto_archive_since`` 为空即「不自动」，**一次查询都不做**
    （同步每轮都会调到这里，空配置下不该有任何 DB 往返）。否则取该时刻之后、有附件、
    还没有成功归档记录的消息，按收到时间升序最多 ``AUTO_ARCHIVE_BATCH_LIMIT`` 条逐条归档；
    单条失败只记 warning 计入 ``skipped``，不影响其余条与已归档的记录。
    """
    stats = {"examined": 0, "archived": 0, "skipped": 0}
    if not auto_archive_ready(source):
        return stats

    archived_ids = InboxArchive.objects.filter(status=InboxArchive.Status.SUCCESS).values("inbox_message_id")
    # 失败过的消息要冷一段时间再重试：根目录被删/不可写这类硬故障下，若只按「未成功」筛选，
    # 同一批消息每轮同步都会各写一条 failed（30 分钟一轮 ≈ 每天几百行），把台账淹掉。
    cooling_ids = InboxArchive.objects.filter(
        status=InboxArchive.Status.FAILED,
        created_at__gte=timezone.now() - FAILED_RETRY_COOLDOWN,
    ).values("inbox_message_id")
    candidates = (
        InboxMessage.objects.filter(
            source=source,
            has_attachments=True,
            received_at__gte=source.auto_archive_since,
        )
        .exclude(pk__in=archived_ids)
        .exclude(pk__in=cooling_ids)
        .select_related("source")
        .order_by("received_at")[:AUTO_ARCHIVE_BATCH_LIMIT]
    )

    service = InboxArchiveService()
    for msg in candidates:
        stats["examined"] += 1
        try:
            service.archive(msg, trigger="auto")
        except _ARCHIVE_ERROR_TYPES as exc:
            stats["skipped"] += 1
            logger.warning(
                "收件箱自动归档失败（已跳过）: source=%s inbox_pk=%s error=%s",
                source.display_name,
                msg.pk,
                exc,
            )
            continue
        stats["archived"] += 1

    if stats["examined"]:
        logger.info("收件箱自动归档: source=%s %s", source.display_name, stats)
    return stats


__all__ = [
    "ARCHIVE_LLM_MAX_TOKENS",
    "ARCHIVE_LLM_TIMEOUT_SECONDS",
    "ARCHIVE_OCR_MAX_PAGES",
    "ARCHIVE_SOURCE_TYPES",
    "ARCHIVE_TEXT_LIMIT",
    "AUTO_ARCHIVE_BATCH_LIMIT",
    "ArchiveDigest",
    "ArchiveResult",
    "InboxArchiveService",
    "auto_archive_for_source",
    "auto_archive_ready",
    "browse_archive_folders",
]
