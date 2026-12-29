"""OCR 文本清洗与日志脱敏（纯函数，无 IO）。"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

# 喂给 LLM 的 OCR 文本上限，避免噪声与超长上下文拖慢推理
_MAX_LLM_OCR_CHARS = 1800
_MAX_LLM_OCR_LINES = 80

# PII 日志脱敏：18 位身份证号（前 3 后 2 保留）、手机号（前 3 后 4 保留）与截断长度
_ID_NUMBER_LOG_RE = re.compile(r"\d{17}[\dXx]")
_MOBILE_LOG_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_PII_LOG_MAX_CHARS = 200

# 姓名/住址没有固定形态（`张三`、`住广东省某市某路1号` 都可能是它），因此除字段标签外
# 的连续中文一律掩码：标签留原样供排查，紧跟的值掩掉。
_CJK_TEXT_LOG_RE = re.compile(r"[一-龥·]{2,}")
_LOG_FIELD_LABELS = tuple(
    sorted(
        ("姓名", "住址", "地址", "电话", "性别", "出生", "名称", "住所", "签发机关", "有效期限", "公民身份号码"),
        key=len,
        reverse=True,
    )
)

# 全角 → 半角映射（数字/字母/常见标点）
_FULLWIDTH_TRANSLATION = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ：，；．（）",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz:,;.()",
)


# ── 版面模型标记（PaddleOCR-VL）──
#
# `OCR_PROVIDER=paddleocr_api` 时 OCR 返回的是**版面 Markdown**，不是纯文字：
# 照片区域是 `<div style="text-align:center;"><img src="imgs/img_in_image_box_699_346_950_645.jpg"
# alt="Image" width="21%"/></div>`，表格是 `<table><tr><td>…</td></tr></table>`，
# 标题还有 `#`/`**`。这些标记一旦粘进字段值就会原样填进表单——实测 2026-12-01
# 新增当事人：住址被预填成「广东省某市某区某街道某号<div
# style="text-align:center;"><img src="imgs/…" alt="Image" width="21%"/></div>」。
# 律师只能手动删，还不知道删哪儿为止。
#
# 块级标签一律换 **换行**：换行是下游的字段边界信号（`_extract_address` 靠行首「住址」
# 往下收行、遇到「公民身份号码」停），直接删会把照片区的标记粘进地址尾部。
_BLOCK_TAG_RE = re.compile(
    r"</?(?:div|p|br|hr|img|tr|td|th|table|thead|tbody|tfoot|ul|ol|li|h[1-6]|section|figure|figcaption|article)\b[^>]*>",
    re.IGNORECASE,
)
_INLINE_TAG_RE = re.compile(
    r"</?(?:span|b|i|u|strong|em|font|a|code|small|mark|sup|sub|del|ins)\b[^>]*>",
    re.IGNORECASE,
)
# 兜底：未登记或属性怪异的标签。要求 `<` 后紧跟字母或 `/`，避免吃掉 `3<5` 这类正文。
_STRAY_TAG_RE = re.compile(r"<[A-Za-z/][^<>\n]{0,120}>")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]\n]{0,80})\]\([^)\n]*\)")
_MD_HEADING_RE = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]*")
_MD_EMPHASIS_RE = re.compile(r"\*\*|__|`{1,3}")
_HTML_ENTITIES = (
    ("&nbsp;", ""),
    ("&amp;", "&"),
    ("&lt;", "<"),
    ("&gt;", ">"),
    ("&quot;", '"'),
    ("&#39;", "'"),
)


def _strip_layout_markup(text: str) -> str:
    """去掉 OCR 版面模型夹带的 HTML / Markdown 标记，只留字段文字。

    纯函数、幂等（各路径都调一次也不会破坏已清洗的文本）。
    """
    if not text:
        return ""
    cleaned = _MD_IMAGE_RE.sub("", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _MD_HEADING_RE.sub("", cleaned)
    cleaned = _BLOCK_TAG_RE.sub("\n", cleaned)
    cleaned = _INLINE_TAG_RE.sub("", cleaned)
    cleaned = _STRAY_TAG_RE.sub("", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub("", cleaned)
    for entity, replacement in _HTML_ENTITIES:
        cleaned = cleaned.replace(entity, replacement)
    return cleaned


def _mask_cjk_log_text(match: re.Match[str]) -> str:
    """中文片段掩码：整段就是字段标签才原样保留，标签前缀保留、紧跟的值掩掉。"""
    text = match.group()
    if text in _LOG_FIELD_LABELS:
        return text
    for label in _LOG_FIELD_LABELS:
        if text.startswith(label):
            return f"{label}***"
    return "***"


def _sanitize_pii_for_log(text: str) -> str:
    """日志脱敏：掩码身份证号/手机号/姓名/住址并截断（安全审计：OCR/LLM 内容含 PII 禁止明文日志）。"""
    masked = _ID_NUMBER_LOG_RE.sub(lambda m: f"{m.group()[:3]}{'*' * 13}{m.group()[-2:]}", text)
    masked = _MOBILE_LOG_RE.sub(r"\1****\2", masked)
    masked = _CJK_TEXT_LOG_RE.sub(_mask_cjk_log_text, masked)
    return masked[:_PII_LOG_MAX_CHARS]


# ── 外发 LLM 前脱敏 ──
#
# 与 `_sanitize_pii_for_log` 不同：日志脱敏可以丢值、统一掩码；外发文本需要在本地保留
# 一份「占位 → 原值」映射，等模型返回 JSON 后把模型抄回来的占位还原成原值（证件号、
# 信用代码、住址等由规则或原文提供，模型只负责识别有效期/字段结构）。
# 复用同一套形态规则：18 位身份证号（前 3 后 4）、手机号（前 3 后 4）、座机号、统一社会
# 信用代码（前 3 后 4）、带字段标签的住址（整体替换为 `[地址]`）。
_LLM_ID_MASK_RE = re.compile(r"(?<!\d)(\d{17}[\dXx])(?!\d)")
_LLM_MOBILE_MASK_RE = re.compile(r"(?<!\d)((?:\+?86)?1[3-9]\d)\d{4}(\d{4})(?!\d)")
_LLM_LANDLINE_MASK_RE = re.compile(r"(?<!\d)(0\d{2,3})[- ]?(\d{7,8})(?!\d)")
_LLM_CREDIT_CODE_MASK_RE = re.compile(r"(?<![0-9A-Za-z])([159Y][1239][0-9A-Z]{16})(?![0-9A-Za-z])", re.IGNORECASE)

_LLM_ADDRESS_PLACEHOLDER = "[地址]"
_LLM_ADDRESS_LABELS = (
    "户籍地址",
    "送达地址",
    "居住地址",
    "经营场所",
    "住所地",
    "联系地址",
    "住址",
    "地址",
    "住所",
)
_LLM_FIELD_STOP_TOKENS = (
    "姓名",
    "性别",
    "民族",
    "出生",
    "公民身份号码",
    "有效期限",
    "签发机关",
    "联系电话",
    "电话",
    "手机",
    "法定代表人",
    "企业名称",
    "公司名称",
    "名称",
    "统一社会信用代码",
    "经营范围",
    "营业期限",
    "成立日期",
    "注册资本",
    "类型",
    "邮政编码",
    "住址",
    "地址",
    "住所",
)
_LLM_ADDRESS_LABEL_RE = re.compile(
    r"(?P<label>"
    + "|".join(sorted(_LLM_ADDRESS_LABELS, key=len, reverse=True))
    + r")(?P<sep>[:：]?)(?P<value>[^\n]*?)(?=(?:"
    + "|".join(sorted(_LLM_FIELD_STOP_TOKENS, key=len, reverse=True))
    + r")|\n|$)"
)
# 无标签但形态完整的省市区街道门牌地址（防止叙述式文本漏网）
_LLM_ADDRESS_LIKE_RE = re.compile(
    r"(?:(?:[\u4e00-\u9fa5]{1,8}(?:省|自治区)[\u4e00-\u9fa5]{1,8}市)|(?:北京|上海|天津|重庆)市)"
    r"[\u4e00-\u9fa5]{1,14}(?:区|县|旗|镇|街道)"
    r"[\u4e00-\u9fa5\s]{0,20}?(?:路|街|巷|道|村|里)"
    r"[\u4e00-\u9fa5\d\s]{0,10}?(?:(?:\d+|某某)\s*号|\d+\s*栋|\d+\s*楼|\d+\s*室|\d+\s*单元)"
)


def _mask_keep_edges(value: str) -> str:
    """保留前 3 后 4、中间星号的结构占位（与证件号/信用代码打码口径一致）。"""
    if len(value) < 8:
        return "****"
    return f"{value[:3]}{'*' * (len(value) - 7)}{value[-4:]}"


def _redact_pii_for_llm(text: str) -> tuple[str, dict[str, str]]:
    """外发 LLM 前脱敏，返回 ``(脱敏文本, 占位->原值映射)``。

    保留字段标签与结构占位（``110***********1234`` / ``138****5678`` / ``[地址]``），
    使模型仍能识别字段边界与有效期区间，但拿不到完整证件号/手机号/住址。
    """
    if not text:
        return "", {}
    # 全角数字先归一成半角，否则全角身份证号/手机号会绕过下面的掩码
    text = text.translate(_FULLWIDTH_TRANSLATION)
    mapping: dict[str, str] = {}

    def _apply(pattern: re.Pattern[str], repl: Callable[[re.Match[str]], str]) -> None:
        nonlocal text

        def _sub(match: re.Match[str]) -> str:
            original = match.group(0)
            masked = repl(match)
            if masked == original:
                return original
            mapping.setdefault(masked, original)
            return masked

        text = pattern.sub(_sub, text)

    def _address_placeholder(value: str) -> str:
        for placeholder, existing in mapping.items():
            if existing == value:
                return placeholder
        index = 1
        while True:
            placeholder = _LLM_ADDRESS_PLACEHOLDER if index == 1 else f"[地址{index}]"
            if placeholder not in mapping:
                mapping[placeholder] = value
                return placeholder
            index += 1

    # 先掩码住址（标签值可能含门牌号/手机号），再掩码各类号码
    def _mask_labeled_address(match: re.Match[str]) -> str:
        label = match.group("label")
        sep = match.group("sep")
        value = match.group("value").strip()
        if not value or value == _LLM_ADDRESS_PLACEHOLDER:
            return match.group(0)
        placeholder = _address_placeholder(value)
        return f"{label}{sep}{placeholder}"

    text = _LLM_ADDRESS_LABEL_RE.sub(_mask_labeled_address, text)

    # OCR 断行：「住址」单独一行、地址在下一行（无标签形态兜底）
    lines = text.split("\n")
    out_lines: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        label_only = stripped.rstrip(":：")
        if label_only in _LLM_ADDRESS_LABELS:
            block_parts: list[str] = []
            j = i + 1
            while j < len(lines):
                nxt = lines[j].strip()
                if not nxt:
                    j += 1
                    continue
                if any(nxt.startswith(token) for token in _LLM_FIELD_STOP_TOKENS):
                    break
                block_parts.append(nxt)
                j += 1
            if block_parts:
                original = "".join(block_parts)
                placeholder = _address_placeholder(original)
                out_lines.append(f"{line}{placeholder}")
                i = j
                continue
        out_lines.append(line)
        i += 1
    text = "\n".join(out_lines)

    def _mask_unlabeled_address(match: re.Match[str]) -> str:
        original = match.group(0)
        if original.startswith("[地址"):
            return original
        return _address_placeholder(original)

    text = _LLM_ADDRESS_LIKE_RE.sub(_mask_unlabeled_address, text)

    # 先掩码 18 位身份证号，避免纯数字证件号被统一社会信用代码规则二次误判
    _apply(_LLM_ID_MASK_RE, lambda m: _mask_keep_edges(m.group(0)))
    _apply(_LLM_CREDIT_CODE_MASK_RE, lambda m: _mask_keep_edges(m.group(0)))
    _apply(_LLM_MOBILE_MASK_RE, lambda m: f"{m.group(1)}****{m.group(2)}")
    _apply(_LLM_LANDLINE_MASK_RE, lambda m: f"{m.group(1)}****")
    return text, mapping


def _restore_pii_from_llm(value: Any, mapping: dict[str, str]) -> Any:
    """把 LLM 输出里抄回来的脱敏占位还原为本地原值（递归处理 dict/list/str）。"""
    if not mapping or value is None:
        return value
    if isinstance(value, str):
        restored = value
        for masked, original in sorted(mapping.items(), key=lambda item: len(item[0]), reverse=True):
            if masked in restored:
                restored = restored.replace(masked, original)
        return restored
    if isinstance(value, list):
        return [_restore_pii_from_llm(item, mapping) for item in value]
    if isinstance(value, dict):
        return {key: _restore_pii_from_llm(item, mapping) for key, item in value.items()}
    return value


def _normalize_ocr_text(text: str) -> str:
    """OCR 文本归一化：先去版面标记，再全角转半角、去除中文间空格，保留换行作为字段边界信号。"""
    normalized = _strip_layout_markup(text).translate(_FULLWIDTH_TRANSLATION)
    # 去除行内空白（OCR 常在中英文间插入空格），保留换行
    lines = (re.sub(r"[ \t　]+", "", line) for line in normalized.splitlines())
    return "\n".join(lines)


def _looks_like_json_noise(line: str) -> bool:
    """判断是否为结构化 JSON/调试噪声行。"""
    candidate = line.strip()
    if len(candidate) < 10:
        return False

    if (candidate.startswith("{") and candidate.endswith("}")) or (
        candidate.startswith("[") and candidate.endswith("]")
    ):
        return True

    # 常见 JSON 键值模式: "key": ...
    if re.search(r'"[A-Za-z_][\w-]*"\s*:', candidate):
        return True

    json_chars = sum(1 for c in candidate if c in '{}[]":,')
    if len(candidate) >= 30 and (json_chars / len(candidate)) > 0.30:
        return True

    return False


def _is_meaningful_line(line: str) -> bool:
    """判断 OCR 行是否有信息价值。"""
    if not line:
        return False

    # 仅符号/分隔线（如 ----、====、...）直接过滤
    if re.fullmatch(r"[\W_]+", line):
        return False

    # 纯重复字符噪声（如 111111、哈哈哈哈）过滤
    if len(set(line)) == 1 and len(line) >= 4:
        return False

    # 结构化 JSON 噪声过滤
    if _looks_like_json_noise(line):
        return False

    # 过短且不含常见有效字符（数字/中文/字母）过滤
    if len(line) <= 1 and not re.search(r"[0-9A-Za-z一-鿿]", line):
        return False

    return True


def _prepare_text_for_llm(raw_text: str) -> str:
    """清洗 OCR 文本后再发送给 LLM，减少噪声与无意义上下文。

    入口处先去版面标记：`doc_type_detection` / `llm_extraction` 直接调本函数、
    不经过 `_normalize_ocr_text`，那一侧同样不该把 `<div><img …></div>` 喂给模型
    （白烧 token，还会让模型把标记当字段值抄回来）。
    """
    # 统一换行并拆分候选行（兼容部分 OCR 用 | 作为分隔符）
    normalized = _strip_layout_markup(raw_text).replace("\r\n", "\n").replace("\r", "\n")
    candidates = re.split(r"\n+|\|", normalized)

    seen: set[str] = set()
    cleaned_lines: list[str] = []

    for part in candidates:
        # 合并中英文空白，减少 OCR 抖动导致的重复；但保留英文单词之间的单个空格，
        # 否则 "business license" 这类多词特征词会被粘成一个词、判型时永不命中
        collapsed = re.sub(r"\s+", " ", part)
        line = re.sub(r"(?<![A-Za-z]) | (?![A-Za-z])", "", collapsed).strip()
        if not line:
            continue
        if not _is_meaningful_line(line):
            continue
        if line in seen:
            continue

        seen.add(line)
        cleaned_lines.append(line)

    if not cleaned_lines:
        fallback = raw_text.strip()
        return fallback[:_MAX_LLM_OCR_CHARS]

    # 行数限制
    limited_lines = cleaned_lines[:_MAX_LLM_OCR_LINES]

    # 字符总量限制
    merged: list[str] = []
    current_len = 0
    for line in limited_lines:
        add_len = len(line) + (1 if merged else 0)
        if current_len + add_len > _MAX_LLM_OCR_CHARS:
            break
        merged.append(line)
        current_len += add_len

    prepared = "\n".join(merged)
    return prepared if prepared else "\n".join(limited_lines[:10])[:_MAX_LLM_OCR_CHARS]
