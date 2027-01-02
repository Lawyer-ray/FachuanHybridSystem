"""FolderSlotResolver & 盖章定稿/寄出留痕命名工具（纯计算 + 只读目录探测）。

严格贴合律师真实工作目录习惯：
- 诉讼与常法项目根下均优先查找既有目录（先命中既有，不存在才按新范式创建）；
- 寄出留痕：`<邮件往来槽>/YYYY.MM.DD-邮寄<标的>给<对象>/<原扫描文件名>`；
- 盖章定稿：`<合同槽>/<文书简称>（<项目名>）_<YYYYMMDD>盖章.pdf` +
  `律师办案服务质量监督卡（<项目名>）_<YYYYMMDD>盖章.pdf`。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Sequence

from apps.cases.services.material.scan_archive_naming import assert_safe_filename

#: 语义槽位关键字优先级表
OUTBOUND_MAIL_DIR_KEYWORDS: tuple[str, ...] = (
    "邮件往来",
    "邮寄",
)

CONTRACT_ZONE_KEYWORDS: tuple[str, ...] = ("律师资料",)
CONTRACT_SUBDIR_KEYWORDS: tuple[str, ...] = ("合同", "合同发票")
INVOICE_SUBDIR_KEYWORDS: tuple[str, ...] = ("发票", "合同发票")

_UNSAFE_SEGMENT_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')
_DOT_RUN_RE = re.compile(r"\.{2,}")

#: 从同目录既有 docx 提取「文书简称」的正则（匹配 `1-民商事合同（...）V1_20261224.docx` 或 `顾问合同（...）V1_...`）
_EXISTING_CONTRACT_PREFIX_RE = re.compile(r"^(?:\d+-)?(?P<prefix>.+?)[（(]")


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def safe_segment(text: str, fallback: str = "未命名") -> str:
    """将任意文本清洗成安全的单层路径片段（不含路径分隔符与 ..）。"""
    cleaned = _UNSAFE_SEGMENT_RE.sub("", _nfkc(text))
    cleaned = _DOT_RUN_RE.sub(".", cleaned).strip(" .")
    return cleaned or fallback


def _list_child_dirs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.name)


def _find_dir_by_keywords(dirs: Sequence[Path], keywords: Sequence[str]) -> Path | None:
    for kw in keywords:
        for d in dirs:
            if kw in _nfkc(d.name):
                return d
    return None


class FolderSlotResolver:
    """语义目录槽位解析器：给定项目根，解析各业务槽位的落盘目录。"""

    def resolve_contract_signed_dir(self, project_root: Path) -> Path:
        """解析「1-律师资料/1-合同」槽位（兼容诉讼与常法新老命名）。"""
        top_dirs = _list_child_dirs(project_root)

        # 1. 优先找 `<根>/*律师资料/*合同*`（如 `1-律师资料/1-合同` 或 `0-律师资料/1-合同发票`）
        lawyer_zone = _find_dir_by_keywords(top_dirs, CONTRACT_ZONE_KEYWORDS)
        if lawyer_zone is not None:
            sub = _find_dir_by_keywords(_list_child_dirs(lawyer_zone), CONTRACT_SUBDIR_KEYWORDS)
            if sub is not None:
                return sub
            return lawyer_zone / "1-合同"

        # 2. 老常法项目：根下直接有 `1-合同` / `1-合同发票`
        direct = _find_dir_by_keywords(top_dirs, CONTRACT_SUBDIR_KEYWORDS)
        if direct is not None:
            nested = _find_dir_by_keywords(_list_child_dirs(direct), ("合同",))
            return nested or direct

        # 3. 均不存在时按新范式创建
        return project_root / "1-律师资料" / "1-合同"

    def resolve_outbound_mail_root(self, project_root: Path) -> Path:
        """解析「邮件往来 / 邮寄」父槽位（优先项目根下既有 `3-邮件往来` 等目录）。"""
        top_dirs = _list_child_dirs(project_root)

        # 1. 项目根下直接匹配 `3-邮件往来` / `4-邮件往来` / `5-邮件往来` / `2-邮寄`
        direct = _find_dir_by_keywords(top_dirs, OUTBOUND_MAIL_DIR_KEYWORDS)
        if direct is not None:
            return direct

        # 2. 若根下没有，查一级阶段目录（如 `3-一审/4-邮件往来`）
        for stage_dir in reversed(top_dirs):
            sub = _find_dir_by_keywords(_list_child_dirs(stage_dir), OUTBOUND_MAIL_DIR_KEYWORDS)
            if sub is not None:
                return sub

        # 3. 均不存在时按新范式在根下建 `3-邮件往来`
        return project_root / "3-邮件往来"

    def resolve_invoice_dir(self, project_root: Path) -> Path:
        """解析发票槽位（`1-律师资料/3-发票` → `3-发票` → `0-律师资料/1-合同发票`）。"""
        top_dirs = _list_child_dirs(project_root)
        lawyer_zone = _find_dir_by_keywords(top_dirs, CONTRACT_ZONE_KEYWORDS)
        if lawyer_zone is not None:
            sub = _find_dir_by_keywords(_list_child_dirs(lawyer_zone), INVOICE_SUBDIR_KEYWORDS)
            if sub is not None:
                return sub
            return lawyer_zone / "3-发票"

        direct = _find_dir_by_keywords(top_dirs, INVOICE_SUBDIR_KEYWORDS)
        if direct is not None:
            return direct
        return project_root / "1-律师资料" / "3-发票"


def build_outbound_mail_folder_name(
    *,
    mail_date: date,
    subject_target: str = "合同",
    recipient_role: str = "客户",
) -> str:
    """拼出 `YYYY.MM.DD-邮寄<标的>给<对象>`（如 `2026.12.29-邮寄合同给客户`）。"""
    target = safe_segment(subject_target, fallback="材料")
    role = safe_segment(recipient_role, fallback="客户")
    folder_name = f"{mail_date.strftime('%Y.%m.%d')}-邮寄{target}给{role}"
    assert_safe_filename(folder_name)
    return folder_name


def infer_contract_short_title(
    existing_filenames: Sequence[str],
    *,
    doc_title: str = "",
    is_retainer: bool = False,
) -> str:
    """从同目录既有 `.docx` 推断盖章件简称（如 `民商事合同`、`顾问合同`）。"""
    for name in existing_filenames:
        if not name.lower().endswith((".docx", ".doc")):
            continue
        match = _EXISTING_CONTRACT_PREFIX_RE.match(_nfkc(name))
        if match:
            prefix = safe_segment(match.group("prefix"), fallback="")
            if prefix:
                return prefix

    normalized = _nfkc(doc_title)
    if "顾问" in normalized or is_retainer:
        return "顾问合同"
    if "刑事" in normalized:
        return "刑事合同"
    if "执行" in normalized:
        return "执行合同"
    return "民商事合同"


def build_stamped_contract_filename(
    *,
    doc_short_title: str,
    project_name: str,
    stamp_date: date,
    ext: str = "pdf",
) -> str:
    """拼出盖章定稿文件名：`<文书简称>（<项目名>）_<YYYYMMDD>盖章.pdf`。"""
    title = safe_segment(doc_short_title, fallback="代理合同")
    proj = safe_segment(project_name, fallback="未命名项目")
    stamp_ymd = stamp_date.strftime("%Y%m%d")
    safe_ext = re.sub(r"[^A-Za-z0-9]", "", ext.lstrip(".")) or "pdf"
    filename = f"{title}（{proj}）_{stamp_ymd}盖章.{safe_ext}"
    assert_safe_filename(filename)
    return filename


def build_supervision_card_filename(
    *,
    project_name: str,
    stamp_date: date,
    ext: str = "pdf",
) -> str:
    """拼出办案质量监督卡盖章文件名：`律师办案服务质量监督卡（<项目名>）_<YYYYMMDD>盖章.pdf`。"""
    return build_stamped_contract_filename(
        doc_short_title="律师办案服务质量监督卡",
        project_name=project_name,
        stamp_date=stamp_date,
        ext=ext,
    )
