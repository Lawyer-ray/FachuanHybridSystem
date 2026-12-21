"""绑定文件夹的「预处理 + AI 整理」：把客户来稿变成能用的卷宗。

一轮整理 = 三步，**每一步都可见、可撤销**：

1. **预处理**（本地同步）：docx/xlsx → markdown（office 后端）、pdf → 文本
   （PyMuPDF）、纯文本直接读。取到的正文只用于**给模型看**，不回写磁盘。
2. **分析**（LLM 直调）：文件名 + 所在目录 + 正文摘录 → 每份文件给出
   「规范文件名 / 归档到哪个标准子目录 / 一句话说明 / 置信度」。
3. **执行**（人工勾选后）：服务端改名、建子目录、移动。模型永远不直接动磁盘。

为什么是「服务端编排 + LLM 直调 + 人工确认」而不是「让 Bot 的 agent 去整理」：

- agent 侧的工具面只有 `list_folder_files` / `read_folder_file` / `rewrite_folder_file`
  / `create_folder_file`，**没有 rename / move**（`backend/mcp_server/tools/contracts/`），
  批量改名归档今天做不到；
- agent 也**没有「跑一轮拿结果」的入口**——只有 SSE 流式（`services/chat/stream.py`）
  与后台任务（`services/task_runner.py`，结果只落库不透出）；
- Bot 与这里的模型同源（都走 `LLMProvider` → `LLMService`），所以「用 Bot 的模型」
  由 `LLMService` 承担，不必为此绕一层会话。

这套形态和 `ContractScanAIClassifyService`（文件夹扫描 → LLM 分类 → 人工复核）一致：
遍历在服务端、模型只出建议、落盘必须人确认。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

from django.utils import timezone

from apps.core.exceptions import BusinessException, ValidationException

logger = logging.getLogger("apps.contracts")

#: 一次 LLM 调用（注入点，测试用假函数替换）
LLMCaller = Callable[[list[dict[str, str]]], str]
#: 单个文件取正文（注入点）
TextExtractFn = Callable[[Path], str]
#: 写「机器人汇报」（注入点：真实现写 AutomationReport，测试里只看参数）
ReportFn = Callable[..., Any]

# 首页「机器人汇报」里的身份。`kind` 是稳定标识（**发布后不能改**，前端可能要按它特判），
# 显示名可以随时改文案。
REPORT_KIND = "folder_organize"
REPORT_SOURCE_LABEL = "AI 整理"

#: 一次最多整理多少份文件：多了提示词装不下、也不该让人一次复核几十行
MAX_FILES = 30
#: 每份文件送给模型的正文上限（字）：够判断「这是什么文书」，又不至于把上下文撑爆
MAX_TEXT_CHARS = 1200
#: 文件名长度上限（含扩展名）：Windows/macOS 都能装下，Finder 里也不折行
MAX_NAME_LEN = 60

_TEXT_SUFFIXES = frozenset({".txt", ".md", ".csv", ".json"})
_OFFICE_SUFFIXES = frozenset({".docx", ".xlsx", ".doc", ".xls"})
#: 图片：客户来稿里最常见的就是微信截图，**必须**参与整理（走本地 OCR 取字再交给模型）
_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"})
#: 压缩包仍不展开（展开属于「收件箱预处理」那条流水线，不在整理范围）
_ANALYZABLE_SUFFIXES = _TEXT_SUFFIXES | _OFFICE_SUFFIXES | _IMAGE_SUFFIXES | frozenset({".pdf"})
#: 一次整理里最多 OCR 多少张图：OCR 是 CPU 密集的，几十张会拖垮一轮（超出的只按文件名判断）。
#: 真正的大批量走后台队列（见 folder_organize job），不在这里堆同步耗时。
MAX_IMAGE_OCR = 8

_SYSTEM_PROMPT = (
    "你是律所案件卷宗的整理助手。用户会给你同一个文件夹里的若干文件"
    "（文件名、所在目录、正文摘录）。请为每个文件给出：\n"
    "1) rename_to：规范化后的文件名。要求：说清「这是什么文书 + 关键要素（当事人/日期/金额）」，"
    f"不超过 {MAX_NAME_LEN} 个字符，不带路径分隔符，保留原扩展名；"
    "不要把「扫描件」「未命名」「IMG_1234」这类信息量低的词留在名字里；\n"
    "2) move_to：建议归档到的子目录名。只能从给定的候选目录里选一个，"
    "或用空字符串表示留在原目录；**拿不准就留空**——只有约定俗成的归档规则"
    "（如发票进发票目录、身份证复印件进身份证明目录）才建议移动，"
    "不要为了「看起来更整齐」把文件搬离它本来就在的那一栏；\n"
    "3) summary：一句话说明这份文件是什么（30 字以内）；\n"
    "4) confidence：0 到 1 的数字，表示你对 rename_to/move_to 的把握。\n"
    "只输出 JSON 数组，不要输出解释、不要代码块围栏。"
    '数组元素结构：{"index": 序号, "rename_to": "…", "move_to": "…", "summary": "…", '
    '"confidence": 0.0}'
)


@dataclass(frozen=True)
class FileBrief:
    """送进模型的一份文件（正文摘录可能为空：取不到内容就只靠文件名）。"""

    subpath: str
    name: str
    size: int
    text: str

    @property
    def parent(self) -> str:
        return self.subpath.rsplit("/", 1)[0] if "/" in self.subpath else ""

    @property
    def suffix(self) -> str:
        return Path(self.name).suffix


def _default_llm_call(messages: list[dict[str, str]]) -> str:
    """生产实现：走统一 LLM 服务（与 Bot 同一个 provider 池）。"""
    from apps.core.llm.service import LLMService

    response = LLMService().chat(
        messages,
        temperature=0.1,
        # 整理是结构化抽取，不是思辨题：关掉思考，别把 token 花在过程文字上
        enable_thinking=False,
        fallback=True,
        max_tokens=8192,
        timeout_seconds=180,
    )
    content = getattr(response, "content", None)
    if content is None and isinstance(response, dict):
        content = response.get("content")
    return str(content or "")


def _default_text_extract(path: Path) -> str:
    """本地预处理的取字：docx/xlsx 走 office 后端，pdf 走 PyMuPDF，纯文本直读。

    任何失败都退化成空串（只靠文件名分析），不让一份坏文件毁掉整轮整理。
    """
    suffix = path.suffix.lower()
    try:
        if suffix in _TEXT_SUFFIXES:
            # 只读前 MAX_TEXT_CHARS 个字符：超大文本文件不该整份读进同步请求内存
            with path.open("r", encoding="utf-8", errors="ignore") as handle:
                return handle.read(MAX_TEXT_CHARS)
        if suffix in _OFFICE_SUFFIXES:
            from apps.document_parsing.services.parser_factory import create_parser

            parsed = create_parser("office").parse_document(str(path), return_markdown=True)
            return str(parsed.markdown or parsed.text or "")[:MAX_TEXT_CHARS]
        if suffix == ".pdf":
            from apps.document_parsing.services.parser_factory import create_parser

            parsed = create_parser("local").parse_document(str(path))
            return str(parsed.text or "")[:MAX_TEXT_CHARS]
        if suffix in _IMAGE_SUFFIXES:
            # 图片直接走 OCR 服务（按 OCR_PROVIDER 路由：Mac 优先 Apple Vision，否则 RapidOCR），不绕 `LocalBackend.parse_document`：
            # 那个入口的 `file_type` 默认 "pdf"、白名单里也没有 webp/tif，
            # 传错类型会被当成 pdf 去开 → 静默返回空串。
            from apps.core.interfaces import ServiceLocator

            ocr = ServiceLocator.get_ocr_service()
            if ocr is None:
                return ""
            return str(ocr.recognize(str(path)) or "")[:MAX_TEXT_CHARS]
    except Exception:
        logger.warning("folder_organize_text_extract_failed path=%s", path, exc_info=True)
    return ""


def _extract_json_array(content: str) -> list[dict[str, Any]]:
    """从模型输出里取出 JSON 数组（容忍 ```json 围栏与前后废话）。"""
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end <= start:
        raise ValidationException("AI 没有返回可解析的整理建议", code="ORGANIZE_LLM_BAD_OUTPUT")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValidationException("AI 返回的整理建议不是合法 JSON", code="ORGANIZE_LLM_BAD_OUTPUT") from exc
    if not isinstance(data, list):
        raise ValidationException("AI 返回的整理建议格式不对", code="ORGANIZE_LLM_BAD_OUTPUT")
    return [row for row in data if isinstance(row, dict)]


def _clean_name(raw: str, *, fallback: str, suffix: str) -> str:
    """把模型给的名字洗成能落盘的文件名：去路径、去控制字符、补扩展名、限长。"""
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "", str(raw or "")).strip().strip(".")
    if not name:
        return fallback
    if suffix and not name.lower().endswith(suffix.lower()):
        name = f"{name}{suffix}"
    if len(name) > MAX_NAME_LEN + len(suffix):
        stem = name[: MAX_NAME_LEN - len(suffix)].strip()
        name = f"{stem}{suffix}"
    return name or fallback


def _versioned_name(name: str, version: int, day: date) -> str:
    """撞名时的备用名：`借条-康某.docx` → `借条-康某-v2-2026.12.01.docx`。

    为什么用「版本号 + 日期」而不是 `_1`：整理是**人看得懂**的场景，`_1` 谁也说不清
    哪份是最新的；带上日期至少能回答「这是哪天留下的那一版」。
    """
    path = Path(name)
    return f"{path.stem}-v{version}-{day:%Y.%m.%d}{path.suffix}"


def _common_parent(subpaths: list[str]) -> str:
    """这些文件共同的父目录（不同层就返回空串：标题里不编一个假的目录名）。"""
    parents = {p.rsplit("/", 1)[0] if "/" in p else "" for p in subpaths if p}
    return parents.pop() if len(parents) == 1 else ""


def _write_automation_report(**kwargs: Any) -> Any:
    """生产实现：写进首页「机器人汇报」（一天一台机器一条，与其它机器人同一张卡）。"""
    from apps.automation.services.automation_report_service import AutomationReportService

    return AutomationReportService().upsert_daily(**kwargs)


def _index_of(row: dict[str, Any]) -> int:
    """模型给的下标 → int；缺/非法一律 -1（**不能写 `raw or -1`**：0 会被吞成 -1）。"""
    try:
        return int(row.get("index", -1))
    except (TypeError, ValueError):
        return -1


def _confidence(raw: Any) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, value))


def _build_prompt(*, folder_label: str, briefs: list[FileBrief], candidates: list[str]) -> list[dict[str, str]]:
    """拼提示词：候选目录必须是**磁盘上真的存在**的那些，避免模型编出不存在的路径。"""
    lines = [
        f"文件夹：{folder_label or '（项目根目录）'}",
        f"候选归档目录：{', '.join(candidates) or '（无）'}",
        "文件：",
    ]
    for i, brief in enumerate(briefs):
        lines.append(f"[{i}] 文件名：{brief.name}｜目录：{brief.parent or '（当前目录）'}｜大小：{brief.size} 字节")
        if brief.text.strip():
            lines.append(f"    正文摘录：{brief.text.strip()[:MAX_TEXT_CHARS]}")
    lines.append("请按上面给定顺序返回 JSON 数组，元素个数必须等于文件个数。")
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


class ContractFolderOrganizeService:
    """把某个目录里的文件整理成「规范名 + 正确目录」。

    ``plan`` 只读：列文件、取正文、问模型，返回建议（不改磁盘）。
    ``apply`` 才写：按调用方勾选的条目改名/建目录/移动，逐条报结果。
    """

    def __init__(
        self,
        *,
        llm_call: LLMCaller | None = None,
        text_extract: TextExtractFn | None = None,
        report: ReportFn | None = None,
    ) -> None:
        self._llm_call = llm_call or _default_llm_call
        self._text_extract = text_extract or _default_text_extract
        self._report = report or _write_automation_report
        # 上一次 plan 里「文件类型不在可分析范围」的份数（压缩包等），供界面提示
        self._last_unsupported = 0
        # 本轮还剩多少张图的 OCR 额度（见 MAX_IMAGE_OCR）
        self._image_ocr_budget = MAX_IMAGE_OCR

    # ---- 依赖装配（便于测试替换） ----------------------------------------

    def _browse(self) -> Any:
        from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

        return ContractFolderBrowseService()

    # ---- 读 ---------------------------------------------------------------

    def _collect(self, *, owner_id: int, subpath: str, access: dict[str, Any], max_files: int) -> list[FileBrief]:
        entries = self._browse().list_entries(owner_id=owner_id, subpath=subpath, **access)
        files = entries.get("files") or []
        briefs: list[FileBrief] = []
        for row in files:
            name = str(row.get("name") or "")
            file_subpath = str(row.get("subpath") or "")
            if not name or not file_subpath or Path(name).suffix.lower() not in _ANALYZABLE_SUFFIXES:
                # 图片（微信截图）/压缩包暂不做内容判断：不静默丢掉，计数交给界面说清楚
                self._last_unsupported += 1
                continue
            if len(briefs) >= max_files:
                # 只取前 max_files 份**可分析**文件：不可分析文件不占名额，超出的只计数不解析
                continue
            try:
                abs_path = self._browse().resolve_file(owner_id=owner_id, subpath=file_subpath, **access)
            except BusinessException:
                continue
            is_image = Path(name).suffix.lower() in _IMAGE_SUFFIXES
            if is_image and self._image_ocr_budget <= 0:
                # 额度用完：仍纳入整理（改名/归档靠文件名），只是不花 CPU 去 OCR
                text = ""
            else:
                if is_image:
                    self._image_ocr_budget -= 1
                text = self._text_extract(Path(abs_path))
            briefs.append(
                FileBrief(
                    subpath=file_subpath,
                    name=name,
                    size=int(row.get("size") or 0),
                    text=text,
                )
            )
        return briefs

    def _candidates(self, *, owner_id: int, subpath: str, access: dict[str, Any]) -> list[str]:
        """候选归档目录 = 当前目录下**已存在**的子目录。

        只给真实存在的目录：模型编出来的名字一旦落盘就会变成满屏「杂项目录」。
        不混入项目根下的目录：plan 的 ``target_subpath`` 恒按 ``brief.parent/move_to``
        拼，根目录候选会被落到「当前目录/同名新建目录」而不是根目录。

        **当前目录及其祖先一律剔除**：真机实测把 `1-律师资料/1-合同` 里的合同建议
        归到 `1-律师资料`，落点会变成 `1-律师资料/1-合同/1-律师资料`——模型只是
        照着候选列表里最像的那个名挑，而那个名本来就属于它的上一层。
        """
        segments = [p for p in subpath.split("/") if p]
        # 自己与所有祖先的名字（顶层那个就足以在根层排除）
        excluded = set(segments)

        names: list[str] = []
        try:
            entries = self._browse().list_entries(owner_id=owner_id, subpath=subpath, **access)
            names.extend(str(f.get("name") or "") for f in entries.get("folders") or [])
        except BusinessException:
            pass
        seen: set[str] = set()
        out: list[str] = []
        for name in names:
            if name and name not in seen and name not in excluded:
                seen.add(name)
                out.append(name)
        return out

    def plan(
        self,
        *,
        owner_id: int,
        subpath: str = "",
        user: Any = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        max_files: int = MAX_FILES,
    ) -> dict[str, Any]:
        """给出整理建议（只读）。返回 ``{"items": [...], "folder": ..., "candidates": [...]}``。"""
        access = {"user": user, "org_access": org_access, "perm_open_access": perm_open_access}
        self._last_unsupported = 0
        self._image_ocr_budget = MAX_IMAGE_OCR
        # 上界钳制：API 传来的 max_files 不能突破单轮硬上限（不然遍历/提示词无界）
        effective_max_files = min(MAX_FILES, max(1, max_files))
        briefs = self._collect(owner_id=owner_id, subpath=subpath, access=access, max_files=effective_max_files)
        if not briefs:
            return {
                "items": [],
                "folder": subpath,
                "candidates": [],
                "skipped": 0,
                "unsupported": self._last_unsupported,
            }

        candidates = self._candidates(owner_id=owner_id, subpath=subpath, access=access)
        content = self._llm_call(_build_prompt(folder_label=subpath, briefs=briefs, candidates=candidates))
        rows = _extract_json_array(content)

        items: list[dict[str, Any]] = []
        for i, brief in enumerate(briefs):
            row = next((r for r in rows if _index_of(r) == i), None)
            if row is None:
                continue
            new_name = _clean_name(str(row.get("rename_to") or ""), fallback=brief.name, suffix=brief.suffix)
            move_to = str(row.get("move_to") or "").strip()
            # 只接受候选目录里的名字：模型偶尔会编一个「其他材料」出来，落盘就是杂项
            if move_to and move_to not in candidates:
                move_to = ""
            items.append(
                {
                    "subpath": brief.subpath,
                    "name": brief.name,
                    "new_name": new_name,
                    "renamed": new_name != brief.name,
                    "move_to": move_to,
                    "target_subpath": f"{brief.parent}/{move_to}".strip("/") if move_to else brief.parent,
                    "summary": str(row.get("summary") or "")[:120],
                    "confidence": _confidence(row.get("confidence")),
                    "has_text": bool(brief.text.strip()),
                }
            )
        logger.info(
            "folder_organize_plan owner=%s subpath=%s files=%d items=%d", owner_id, subpath, len(briefs), len(items)
        )
        return {
            "items": items,
            "folder": subpath,
            "candidates": candidates,
            "skipped": len(briefs) - len(items),
            "unsupported": self._last_unsupported,
        }

    # ---- 写 ---------------------------------------------------------------

    def apply(
        self,
        *,
        owner_id: int,
        items: list[dict[str, Any]],
        user: Any = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        write_markdown: bool = False,
    ) -> dict[str, Any]:
        """执行勾选的整理项：先建目标目录，再改名/移动，逐条返回成败。

        单条失败不影响其余条目（一个文件被占用不该让整轮白跑），失败原因原样带回。

        `write_markdown=True` 时，对每份**能取到正文**的文件在同目录写一份同名 `.md`
        （``借条.pdf`` → ``借条.md``）：律师在卷宗里直接能搜到内容，不必逐个打开原件。
        正文在这里**重新从磁盘取**（不复用 plan 的结果）：apply 是另一个请求，
        若信前端回传的正文，等于让客户端决定往卷宗里写什么。
        """
        access = {"user": user, "org_access": org_access, "perm_open_access": perm_open_access}
        done: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for item in items:
            subpath = str(item.get("subpath") or "")
            new_name = str(item.get("new_name") or "").strip()
            target = str(item.get("target_subpath") or "").strip()
            if not subpath:
                failed.append({"subpath": subpath, "reason": "缺少文件路径"})
                continue
            parent = subpath.rsplit("/", 1)[0] if "/" in subpath else ""
            try:
                if target and target != parent:
                    self._ensure_dir(owner_id=owner_id, parent=parent, name=target.rsplit("/", 1)[-1], access=access)
                    moved = self._browse().move_entry(owner_id=owner_id, subpath=subpath, dest_subpath=target, **access)
                    subpath = str(moved.get("subpath") or subpath)
                if new_name and new_name != Path(subpath).name:
                    subpath = self._rename_unique(owner_id=owner_id, subpath=subpath, new_name=new_name, access=access)
                if write_markdown:
                    self._write_markdown(owner_id=owner_id, subpath=subpath, access=access)
                done.append({"subpath": subpath, "name": Path(subpath).name})
            except BusinessException as exc:
                failed.append({"subpath": subpath, "reason": getattr(exc, "message", str(exc))})
            except OSError as exc:
                failed.append({"subpath": subpath, "reason": f"磁盘操作失败：{exc}"})
        logger.info("folder_organize_apply owner=%s done=%d failed=%d", owner_id, len(done), len(failed))
        # 整理是律师点一下就跑完的动作：跑完如果不吭声，人就不知道它到底动了哪几份。
        # 首页「机器人汇报」是这类无人值守结果的统一出口（同一个机器人一天一条，
        # 多次手动整理累加到同一条上），写失败不影响本次结果。
        if user is not None:
            self._notify_owner(owner=user, owner_id=owner_id, done=done, failed=failed)
        return {"done": done, "failed": failed}

    def _notify_owner(
        self, *, owner: Any, owner_id: int, done: list[dict[str, Any]], failed: list[dict[str, Any]]
    ) -> None:
        """往首页「机器人汇报」写一条：整理了几份、哪几份没动、点哪里进去看。"""
        folder = _common_parent([d["subpath"] for d in done] + [f["subpath"] for f in failed])
        total = len(done) + len(failed)
        level = "info" if not failed else ("error" if not done else "attention")
        title = f"「{folder or '项目根目录'}」整理完成 {len(done)} 份"
        if failed:
            title += f"，{len(failed)} 份没动"
        items: list[dict[str, Any]] = [
            {"label": "打开项目文件夹", "href": f"/projects/{owner_id}", "kind": "page"},
        ]
        for row in done[:5]:
            items.append({"label": row["name"], "hint": row["subpath"], "kind": "material"})
        try:
            self._report(
                owner=owner,
                kind=REPORT_KIND,
                source_label=REPORT_SOURCE_LABEL,
                level=level,
                title=title,
                counts={"total": total, "done": len(done), "failed": len(failed)},
                items=items,
            )
        except Exception:
            logger.warning("folder_organize_report_failed owner=%s", owner_id, exc_info=True)

    def _rename_unique(self, *, owner_id: int, subpath: str, new_name: str, access: dict[str, Any]) -> str:
        """改名；撞名时自动退到 `-v2-<日期>`、`-v3-<日期>`…（最多试 9 次）。

        为什么不先查再改：`rename` 内部「同名即抛」是唯一的原子判据，先 list 再 rename
        中间有窗口。这里用「试 → 被拒 → 换名重试」，每次都以服务端的判断为准。
        """
        day = timezone.localdate()
        candidate = new_name
        for version in range(1, 10):
            try:
                renamed = self._browse().rename(owner_id=owner_id, subpath=subpath, new_name=candidate, **access)
                return str(renamed.get("subpath") or subpath)
            except ValidationException as exc:
                # rename 撞名时抛 ValidationException(errors={"name": 候选名})；按结构化
                # errors 判定，不依赖可改动的中文文案。其它错误（如目录不存在）照常上抛。
                if "name" not in (getattr(exc, "errors", None) or {}):
                    raise
                candidate = _versioned_name(new_name, version + 1, day)
        raise ValidationException("同名文件太多，请先手工整理这一份", code="ORGANIZE_NAME_CONFLICT")

    def _write_markdown(self, *, owner_id: int, subpath: str, access: dict[str, Any]) -> None:
        """把正文写成同名 `.md`（同目录）。取不到正文就跳过，不算失败。"""
        try:
            abs_path = self._browse().resolve_file(owner_id=owner_id, subpath=subpath, **access)
        except BusinessException:
            return
        text = self._text_extract(Path(abs_path))
        if not text.strip():
            return
        md_name = f"{Path(subpath).stem}.md"
        body = f"# {Path(subpath).stem}\n\n> 由「AI 整理」从原件自动提取，仅供检索，正式内容以原件为准。\n\n{text.strip()}\n"
        try:
            self._browse().save_new_file(
                owner_id=owner_id,
                subpath=subpath,
                name=md_name,
                data=body.encode("utf-8"),
                **access,
            )
        except (BusinessException, OSError):
            logger.info("folder_organize_markdown_failed subpath=%s", subpath)

    def _ensure_dir(self, *, owner_id: int, parent: str, name: str, access: dict[str, Any]) -> None:
        """确保 ``parent/name`` 存在（已存在就当成功）。

        口径同 ``invoice_voided_mover._ensure_voided_dir``：`mkdir` 是「同名就抛」的，
        所以先查一次，抛错也当已存在——并发下另一个请求刚建好属于正常情况。
        """
        if not name:
            return
        try:
            entries = self._browse().list_entries(owner_id=owner_id, subpath=parent, **access)
            existing = {str(f.get("name") or "") for f in entries.get("folders") or []}
            if name in existing:
                return
            self._browse().mkdir(owner_id=owner_id, subpath=parent, name=name, **access)
        except BusinessException as exc:
            logger.info("folder_organize_ensure_dir_skipped parent=%s name=%s err=%s", parent, name, exc)
