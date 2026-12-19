"""续封申请书 MCP tools —— 让 /bot 的 agent 与首页那张卡片走**同一套动作**。

为什么不是「让 agent 自己写文书」：案号、账户尾号、冻结起止错一个就是废文书。
所以 agent 能做的只有四件事——抽、改、算、渲染，四件都落在既有的确定性实现上，
agent 只负责决定「先做哪件、参数是什么」。这样 agent 抽风时退化成「人点按钮」，
不会出现两套口径。

`update_renewal_draft` 是这套工具里最有用的一件：律师说「被申请人少了森力」
「起始日是 1 月 16 号不是 19 号」，agent 只需给出字段路径与值，改完立刻重算到期日
与缺项清单，不需要重新识别整份文书（也不用再烧一次 LLM）。
"""

from __future__ import annotations

import base64
import copy
import mimetypes
import re
from pathlib import Path
from typing import Any

from mcp_server.client import client
from mcp_server.config import mcp_file_roots

#: `respondents[2].name` / `measures[0].freeze_start` / `court_name`
_PATH_RE = re.compile(r"^(?P<field>[A-Za-z_]+)(?:\[(?P<index>\d+)\])?(?:\.(?P<key>[A-Za-z_]+))?$")

#: file_paths 来自 LLM，不能直接信任：先在本进程拦住白名单根之外、设备/系统文件
#: （/dev/zero 会把共享 MCP 进程读爆）、非普通文件、超大文件与过多文件；后端另有
#: 10 份/20MB 校验，但那时内容已经整份读进内存了。
_MAX_FILE_COUNT = 20
_MAX_FILE_BYTES = 20 * 1024 * 1024
_MAX_TOTAL_BYTES = 40 * 1024 * 1024
_FORBIDDEN_PATH_ROOTS = ("/dev", "/proc", "/sys")


def _readable_file(raw: str) -> tuple[Path, int]:
    """校验一条 ``file_paths``，返回 (已解析路径, 字节数)；不合法抛 ValueError，不读字节。

    两重校验各司其职：直接用符号链接一律拒（原路径 ``is_symlink``），因为根内的链接
    可以指向根外；解析后再要求落在 ``mcp_file_roots()`` 任一白名单根内，挡住跨目录逃逸。
    字节数用 ``stat().st_size`` 取，读完才校验就把内存峰值交给了调用方。
    """
    path = Path(raw).expanduser()
    if path.is_symlink():
        raise ValueError(f"不允许读取符号链接：{raw}")
    resolved = path.resolve()
    if any(resolved.is_relative_to(root) for root in _FORBIDDEN_PATH_ROOTS):
        raise ValueError(f"不允许读取系统路径：{raw}")
    roots = [root.expanduser().resolve() for root in mcp_file_roots()]
    if not any(resolved.is_relative_to(root) for root in roots):
        raise ValueError(f"路径不在允许读取的目录内：{raw}")
    if not resolved.is_file():
        raise ValueError(f"不是可读的常规文件：{raw}")
    size = resolved.stat().st_size
    if size > _MAX_FILE_BYTES:
        raise ValueError(f"单个文书不能超过 {_MAX_FILE_BYTES // (1024 * 1024)}MB：{path.name}")
    return resolved, size


def _content_type(name: str) -> str:
    guessed = mimetypes.guess_type(name)[0]
    return guessed or "application/octet-stream"


def extract_renewal_draft(file_paths: list[str]) -> dict[str, Any]:
    """从本机上的法院文书抽取《续封申请书》要素（可一次给多份，跨文书合并同一账户）。

    file_paths 是**服务端可见的绝对路径**（如收件箱附件、案件文件夹里的文件），且必须落在
    服务端配置的允许目录内（不在目录内、符号链接、单份超 20MB 或合计超 40MB 直接报错）。
    返回的 draft 含 missing（缺哪些字段）与 warnings；degraded=true 表示 AI 未参与、
    字段由规则抽取，必须逐项核对。识别可能耗时数十秒（扫描件要过 OCR）。
    """
    if len(file_paths) > _MAX_FILE_COUNT:
        raise ValueError(f"一次最多读取 {_MAX_FILE_COUNT} 份文书，收到 {len(file_paths)} 份")
    files: list[tuple[str, tuple[str, bytes, str]]] = []
    total_bytes = 0
    for raw in file_paths:
        resolved, size = _readable_file(raw)
        total_bytes += size
        if total_bytes > _MAX_TOTAL_BYTES:
            raise ValueError(
                f"一次读取的文书合计不能超过 {_MAX_TOTAL_BYTES // (1024 * 1024)}MB："
                f"累计到 {raw} 时为 {total_bytes} 字节"
            )
        files.append(("files", (resolved.name, resolved.read_bytes(), _content_type(resolved.name))))
    result: dict[str, Any] = client.upload("/documents/preservation-renewal/extract", files)
    return result


def update_renewal_draft(draft: dict[str, Any], changes: list[dict[str, Any]]) -> dict[str, Any]:
    """按字段路径修正草稿，并重算到期日与缺项清单。

    changes 每项形如 {"path": "measures[0].freeze_start", "value": "2025-01-16"}；
    可改的路径：court_name / execution_number / ruling_number / ruling_date /
    facts_paragraph / applicant.<字段> / respondents[i].<字段> / measures[i].<字段>。
    修改 measures 的 asset_type / freeze_start / term_months 后，到期日会按
    《民诉法解释》487 条的期限口径自动重算（derivation 变为 computed），除非显式给了 freeze_end。
    """
    from apps.documents.services.generation.preservation_renewal.extractor import finalize_draft
    from apps.documents.services.generation.preservation_renewal.schema import Measure, Person, RenewalDraft

    # 在**原始 dict** 上改，改完一次性交给 pydantic 校验。
    # 反过来（先 model_validate 再 setattr）会绕过校验：字符串日期能原样进模型，
    # 一直到 finalize 里算 add_months 才炸，而那时错误已经离现场很远了。
    # deepcopy：后续会写嵌套 applicant/respondents/measures，不能污染调用方入参。
    data: dict[str, Any] = copy.deepcopy(draft)
    applied: list[str] = []
    for change in changes:
        path = str(change.get("path") or "").strip()
        match = _PATH_RE.match(path)
        if match is None:
            continue
        field = match.group("field")
        index = match.group("index")
        key = match.group("key")
        value = change.get("value")

        if index is None:
            if key is None:
                if field in RenewalDraft.model_fields and not isinstance(data.get(field), (dict, list)):
                    data[field] = value
                    applied.append(path)
                continue
            # 字典字段（目前只有 applicant）的子字段，如 applicant.name。
            nested = data.get(field)
            if field == "applicant" and isinstance(nested, dict) and key in Person.model_fields:
                nested[key] = value
                applied.append(path)
            continue

        model_fields = {"measures": Measure.model_fields, "respondents": Person.model_fields}.get(field)
        if model_fields is None or key not in model_fields:
            continue
        collection = data.get(field)
        if not isinstance(collection, list):
            continue
        position = int(index)
        if not 0 <= position < len(collection):
            continue
        row = collection[position]
        if not isinstance(row, dict):
            continue
        row[key] = value
        applied.append(path)

    updated = RenewalDraft.model_validate(data)

    window_changed: list[int] = []
    explicit_ends: set[int] = set()
    for path in applied:
        match = _PATH_RE.match(path)
        if match is None or match.group("field") != "measures":
            continue
        position = match.group("index")
        if position is None:
            continue
        if match.group("key") in ("asset_type", "freeze_start", "term_months"):
            window_changed.append(int(position))
        elif match.group("key") == "freeze_end":
            explicit_ends.add(int(position))

    if not window_changed:
        # 与时限无关的修改不需要重算，直接返回，省得把 derivation 从 text 改成 computed
        updated.missing = finalize_draft(updated).missing
        return {**updated.model_dump(mode="json"), "changed": applied}

    # 改了期限相关字段：先清掉旧止点，让 finalize 按新起始日重算；
    # 同一次 changes 里显式给出的 freeze_end 保留，不被重算覆盖。
    for position in window_changed:
        if position in explicit_ends:
            continue
        updated.measures[position].freeze_end = None

    result = finalize_draft(updated)
    return {**result.model_dump(mode="json"), "changed": applied}


def resolve_renewal_window(
    asset_type: str,
    freeze_start: str | None = None,
    freeze_months: int = 0,
    freeze_end: str | None = None,
) -> dict[str, Any]:
    """算一组冻结期限（不落库、不改草稿），用于回答「按一年算到期日是几号」。

    asset_type 取 bank_deposit / online_funds / movable / real_estate / equity / other；
    freeze_months 为 0 时按资产类型的法定上限（12/24/36）。返回的 derivation 说明结果是
    文书明写（text）还是推算（computed）。
    """
    from datetime import date

    from apps.documents.services.generation.preservation_renewal.term_rules import (
        contradicts,
        resolve_window,
        term_text,
    )

    def _parse(value: str | None) -> date | None:
        if not value:
            return None
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None

    start, end, derivation, months = resolve_window(
        freeze_start=_parse(freeze_start),
        freeze_end=_parse(freeze_end),
        term_months=int(freeze_months or 0),
        asset_type=asset_type,
    )
    return {
        "freeze_start": start.isoformat() if start else None,
        "freeze_end": end.isoformat() if end else None,
        "term_months": months,
        "term_text": term_text(months),
        "derivation": derivation,
        "contradicts": contradicts(freeze_start=start, freeze_end=end, term_months=months),
    }


def render_renewal_application(draft: dict[str, Any]) -> dict[str, Any]:
    """用（agent 或律师确认过的）要素渲染《续封申请书》docx，返回 base64。

    生成前会再跑一次数字校验口径里同样的兜底：facts_paragraph 为空时后端会自动补一段
    标准句式，所以不必先手工拼正文。生成成功会同时留一条留痕记录供以后取回。
    """
    content, filename, content_type = client.download(
        "/documents/preservation-renewal/render", method="POST", json=draft, timeout=180
    )
    return {
        "filename": filename,
        "content_type": content_type,
        "data_base64": base64.b64encode(content).decode(),
    }


def list_renewal_records(status: str = "", limit: int = 20) -> dict[str, Any]:
    """列续封申请书留痕（每次识别与每次生成各一条），用于找回之前生成的稿子。

    status 可传 draft / success / failed 过滤；普通律师只看得到自己建的记录。
    """
    params: dict[str, Any] = {"limit": limit}
    if status:
        params["status"] = status
    result: dict[str, Any] = client.get("/documents/preservation-renewal/records", params=params)
    return result
