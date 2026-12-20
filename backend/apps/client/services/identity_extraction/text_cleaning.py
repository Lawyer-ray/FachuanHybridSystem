"""OCR 文本清洗与日志脱敏（纯函数，无 IO）。"""

from __future__ import annotations

import re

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
