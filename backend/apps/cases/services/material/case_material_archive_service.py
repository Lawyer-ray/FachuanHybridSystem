"""归档落盘服务：把拆解好的扫描件写进案件绑定的「立案材料」目录。

## 谁是唯一的写磁盘方

`scan_archive_naming` 只算「叫什么、落到哪个子目录、哪几份是副本」，一行磁盘操作都没有；
真正 `open(..., "wb")` 的只有本服务。其它调用方一律走 `archive()`，不要各自再写一份落盘
逻辑——否则「不覆盖」「副本目录」「核对说明」这三件事会各写各的，卷宗迟早出现两种规矩。

## 四件容易写错的事

1. **不覆盖**：目标文件名已存在时追加 `_2`、`_3`。律师会留着上一轮归档结果做对照，
   覆盖等于销毁原件，且不可逆。
2. **副本只认页指纹，且缺省只留正本**：`page_signatures` 对得上（容忍副本之间差一页）
   的若干份是同一份文书的重复件（一式三份），缺省只写组内第一份；`write_duplicates=True`
   时其余份才进 `其余副本（第2、3份）` 并带 `（第N份）` 后缀。
   没有指纹的一律当正本——宁可多留一份，也不能把两份不同材料合成一份。
3. **立案材料目录靠关键字定位**：模板节点名带序号且各家不同（`1-立案材料` /
   `2-立案材料（一审）`），所以浅层优先按关键字找，找不到就用绑定根本身。
4. **不是所有材料都进立案材料**：委托代理合同 / 风险告知书 / 办案质量监督卡是律所与
   委托人之间的合同档案，要落 `<案件根>/1-律师资料/1-合同`；信封 / 包装袋 / 空白页是
   废页，一律不落盘（列进核对说明的「未归档条目」）。这两条按**文书名**判，不看
   `segment_type`——授权委托书、所函的 `segment_type` 同样是「委托材料」，但它们确实
   属于立案材料。判据都是 `scan_archive_naming` 里的纯函数。

## 建目录的边界

只在既有「立案材料」或「律师资料」目录下补建缺的目标子目录；绑定根不可访问直接抛
`ValidationException`，绝不替用户把整棵案件目录树建出来——那样的空目录树对律师只是
噪声，还会把「什么都没做」伪装成「归档成功」。
"""

from __future__ import annotations

import logging
import os
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Sequence

from apps.cases.models import Case
from apps.cases.services.material.scan_archive_naming import (
    DUPLICATE_SUBDIR,
    JUNK_SKIP_REASON,
    LAWYER_CONTRACT_SUBDIR_DEFAULT,
    LAWYER_ZONE_KEYWORD,
    PAREN_CLOSE,
    PAREN_OPEN,
    assert_safe_filename,
    build_archive_name,
    canonical_doc_type,
    clean_doc_type,
    documents_match,
    fallback_subdir,
    group_copies,
    infer_target_name,
    is_junk_document,
    is_lawyer_material,
    parse_document_name,
    resolve_lawyer_subdir,
    resolve_subdir,
)
from apps.cases.services.template.folder_binding_service import CaseFolderBindingService
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.filesystem.path_validator import FolderPathValidator

logger = logging.getLogger(__name__)

#: 「立案材料」目录的节点名关键字（序号前缀各家模板不同，只认关键字）
MATERIAL_DIR_KEYWORD = "立案材料"

#: 从绑定根往下找「立案材料」的最大层数：够得着 `3-一审/1-立案材料`，
#: 又不会把整棵阶段目录树走一遍（大案卷宗轻松上万文件）
MAX_MATERIAL_DIR_DEPTH = 4

#: 核对说明文件名：`00-` 前缀保证它排在本目录所有材料文件之前
NOTICE_FILENAME = "00-拆分与核对说明.md"


@dataclass(frozen=True)
class ArchiveItem:
    """一份待落盘的扫描件（一条拆解结果）。

    `material_type` 是 `pdf_splitting` 的 `segment_type` 或人工填的 `type_name`，
    只用于映射目标子目录；`subdir` 非空时直接用它，不再看 `material_type`。
    `page_signatures` 是页级图像指纹，只有它能判定「这几份是同一份文书的重复件」。
    """

    doc_type: str
    material_type: str
    content: bytes
    page_signatures: Sequence[Sequence[float]] = ()
    subdir: str = ""


@dataclass
class ArchivedFile:
    """一份落盘成功的文书（`subdir` 相对绑定根给出，便于直接展示）。"""

    filename: str
    subdir: str
    absolute_path: str
    is_duplicate: bool


@dataclass
class ArchiveResult:
    """一次归档的结果：写成了什么、哪几组是重复件、哪些没写、核对说明在哪。"""

    root: str
    written: list[ArchivedFile] = field(default_factory=list)
    #: 每组重复件的 doc_type 列表（组内第一份是正本）
    duplicates: list[list[str]] = field(default_factory=list)
    #: 未归档条目：`{"doc_type": ..., "reason": ...}`
    skipped: list[dict[str, str]] = field(default_factory=list)
    notice_path: str | None = None


class _Placement(NamedTuple):
    """目标目录定不下来时 `directory is None` + `reason` 说明缘由。"""

    directory: Path | None
    reason: str = ""


class _Outcome(NamedTuple):
    """单份文书的落盘结果；`archived is None` 表示被跳过。"""

    archived: ArchivedFile | None
    reason: str = ""


class _NoticeRow(NamedTuple):
    """核对说明表格的一行（字节数取实际写入的 content 长度）。"""

    doc_type: str
    subdir: str
    filename: str
    size: int
    is_duplicate: bool


def _cell(text: str) -> str:
    """Markdown 表格单元格：竖线会把列切断，换成全角。"""
    return str(text).replace("|", "｜")


class CaseMaterialArchiveService:
    """把拆解好的扫描件写进案件绑定的「立案材料」目录（唯一写磁盘的一方）。"""

    def __init__(self, binding_service: CaseFolderBindingService | None = None) -> None:
        """支持注入绑定服务（测试与上层复用）；默认即时构造。"""
        self._binding_service = binding_service

    @property
    def binding_service(self) -> CaseFolderBindingService:
        if self._binding_service is None:
            self._binding_service = CaseFolderBindingService()
        return self._binding_service

    def archive(
        self,
        *,
        case_id: int,
        items: Sequence[ArchiveItem],
        date: str,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        write_duplicates: bool = False,
        write_notice: bool = True,
    ) -> ArchiveResult:
        """把 `items` 逐份写进案件卷宗，返回写入明细。

        `date` 是 8 位 `YYYYMMDD`，只用于文件名里的版本日期与核对说明落款。

        `write_duplicates` 缺省 **False**：一式三份的扫描件只留正本。律师的原话是
        「重复的材料只拿 1 份就好」——旧默认把第 2、3 份也写进 `其余副本（第2、3份）`，
        卷宗里于是每份材料都有三份，找东西反而更难（且副本目录自己不会整理）。
        要保留副本就显式传 True（仍按 `其余副本（第2、3份）` 分目录）。
        不落盘的副本仍会出现在 `ArchiveResult.duplicates` 里，并写进核对说明的
        「未归档条目」——「少了一份」必须能看见，不能静默消失。
        权限校验不在本服务：`user` / `org_access` / `perm_open_access` 原样交给
        `CaseFolderBindingService.get_binding()`，它同时保证「案件存在且本人可访问」。
        """
        binding = self.binding_service.get_binding(
            case_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        folder_path = str(getattr(binding, "resolved_folder_path", "") or "").strip() if binding is not None else ""
        if not folder_path:
            raise ValidationException(
                message="案件未绑定文件夹",
                code="CASE_FOLDER_NOT_BOUND",
                errors={"case_id": case_id},
            )

        case = self._load_case(case_id)
        return self.archive_to_bound_folder(
            folder_path=folder_path,
            owner_name=str(case.name or ""),
            items=items,
            date=date,
            write_duplicates=write_duplicates,
            write_notice=write_notice,
        )

    def archive_to_bound_folder(
        self,
        *,
        folder_path: str,
        owner_name: str,
        items: Sequence[ArchiveItem],
        date: str,
        write_duplicates: bool = False,
        write_notice: bool = True,
    ) -> ArchiveResult:
        """把 `items` 写进**任意已绑定的卷宗根**（案件与合同项目共用这一份落盘实现）。

        ## 为什么从 `archive()` 里抽出来

        非诉专项（如发律师函）只有委托合同、没有案件，但客户盖章寄回的材料要落的目录形状
        与案件卷宗完全一样（`1-律师资料/1-合同`、`2-客户资料`、`3-办案`）。再写第二份落盘
        代码，等于把「不覆盖 / 副本目录 / 核对说明」三件规矩各写两遍，迟早分叉（文件头已
        写过这条约束：「真正 `open(..., "wb")` 的只有本服务」）。

        所以这里只收**已解析好的绑定根与目标名**，不碰权限、不查库：谁的绑定谁来解析
        （案件走 `archive()`，合同由调用方拿 `FolderBindingService` 取到 `resolved_folder_path`
        后传进来）。`owner_name` 只用于文件名里的案名/项目名。
        """
        # 安全审计 093-be-core-1（纵深防御）：POSIX 前导 `//` 会被 Path.resolve()
        # 折成单斜杠本地目录，历史脏绑定可能靠它指向允许根之外；写入入口再复核一次。
        FolderPathValidator().ensure_not_posix_double_slash(folder_path, message="案件文件夹不可写")
        # resolve() 之后所有派生路径都在同一个坐标系里，`relative_to(root)` 才可靠
        root = Path(folder_path).expanduser().resolve()
        material_dir = self._locate_material_dir(root)
        if not material_dir.is_dir():
            raise ValidationException(
                message="案件文件夹不可访问",
                code="CASE_FOLDER_INACCESSIBLE",
                errors={"folder_path": str(material_dir)},
            )

        # 律师资料区（`1-律师资料/1-合同`）不在立案材料目录下，要单独定位；
        # 没有这个区的案子（如纯立案卷宗）由 `_lawyer_placement` 明确跳过，不默默塞进
        # `9-其他立案材料`。
        # 案件目录树的根：真实卷宗的绑定根常常是**阶段目录**（`…/案名/3-一审`），
        # 而 `1-律师资料` 在案名下一层。往上找到含律师资料区的那一层，落位、越界收敛
        # 与核对说明的「相对路径」都按它算，否则律师资料类材料只会被判「未找到目录」。
        tree_root = self._tree_root(root)
        lawyer_dir = self._locate_lawyer_dir(tree_root)
        subdir_names = self._subdir_names(material_dir)
        copy_groups = self._copy_groups(items)
        copy_numbers = {index: position for group in copy_groups for position, index in enumerate(group, start=1)}
        # 同一次归档里已占用的文件名：磁盘枚举看不到本次刚写的，必须单独记账
        claimed: dict[Path, set[str]] = {}
        # 已落盘文件的页指纹缓存：跨运行判重要读卷宗里的旧文件，一份只能渲染一次
        signature_cache: dict[Path, list[list[float]]] = {}

        written: list[ArchivedFile] = []
        rows: list[_NoticeRow] = []
        skipped: list[dict[str, str]] = []
        for index, item in enumerate(items):
            copy_no = copy_numbers.get(index, 1)
            if copy_no >= 2 and not write_duplicates:
                logger.info(
                    "扫描件副本未落盘（write_duplicates=False）: doc_type=%s, 第%s份",
                    item.doc_type,
                    copy_no,
                )
                skipped.append(
                    {
                        "doc_type": item.doc_type,
                        "reason": f"重复件（第{copy_no}份），与正本同一份材料，未写入",
                    }
                )
                continue
            outcome = self._archive_item(
                item=item,
                copy_no=copy_no,
                root=tree_root,
                material_dir=material_dir,
                lawyer_dir=lawyer_dir,
                subdir_names=subdir_names,
                owner_name=owner_name,
                date=date,
                claimed=claimed,
                write_duplicates=write_duplicates,
                signature_cache=signature_cache,
            )
            if outcome.archived is None:
                logger.warning("扫描件归档跳过: doc_type=%s, reason=%s", item.doc_type, outcome.reason)
                skipped.append({"doc_type": item.doc_type, "reason": outcome.reason})
                continue
            written.append(outcome.archived)
            rows.append(
                _NoticeRow(
                    doc_type=item.doc_type,
                    subdir=outcome.archived.subdir,
                    filename=outcome.archived.filename,
                    size=len(item.content),
                    is_duplicate=outcome.archived.is_duplicate,
                )
            )

        notice_dir = self._notice_dir(tree_root, material_dir, [Path(item.absolute_path).parent for item in written])
        notice_path = self._write_notice(notice_dir, date=date, rows=rows, skipped=skipped) if write_notice else None
        logger.info(
            "扫描件归档完成: 目标=%s, 目录=%s, 写入=%s, 跳过=%s",
            owner_name or root.name,
            material_dir,
            len(written),
            len(skipped),
        )
        return ArchiveResult(
            root=str(root),
            written=written,
            duplicates=[[items[index].doc_type for index in group] for group in copy_groups],
            skipped=skipped,
            notice_path=notice_path,
        )

    # ── 落盘 ────────────────────────────────────────────────────────────────

    def _archive_item(
        self,
        *,
        item: ArchiveItem,
        copy_no: int,
        root: Path,
        material_dir: Path,
        lawyer_dir: Path | None,
        subdir_names: Sequence[str],
        owner_name: str,
        date: str,
        claimed: dict[Path, set[str]],
        write_duplicates: bool = False,
        signature_cache: dict[Path, list[list[float]]] | None = None,
    ) -> _Outcome:
        """写一份文书；`copy_no >= 2` 表示它是同组重复件里的第 2、3 份。"""
        if not item.content:
            return _Outcome(None, "内容为空")
        # 废页先于落位判定：信封/包装袋/空白页没有任何一个立案材料子目录是它的家，
        # 落到「9-其他立案材料」只是把拆分噪声变成卷宗噪声。
        if is_junk_document(item.doc_type, item.material_type):
            return _Outcome(None, JUNK_SKIP_REASON)

        placement = self._placement(material_dir, subdir_names, item, root=root, lawyer_dir=lawyer_dir)
        if placement.directory is None:
            return _Outcome(None, placement.reason)
        target_dir = placement.directory
        write_dir = target_dir if copy_no < 2 else target_dir / DUPLICATE_SUBDIR

        # 跨运行判重：一式三份常常是**三次扫描、三封邮件、三个归档任务**，每次运行
        # 只看得到自己那几段，`_copy_groups` 认不出它们是一份。要保留副本时（显式传
        # write_duplicates=True）不做这一步——那是律师明确要留多份。
        if not write_duplicates:
            existing = self._same_document_already_filed(target_dir, item, claimed, signature_cache)
            if existing is not None:
                return _Outcome(None, f"与卷宗已有的《{existing}》是同一份材料（逐页比对一致），未写入")

        # 序号/版本按**主目录**推断：副本与正本是同一份文书，必须共用序号与版本，
        # 而副本目录里的文件名带 `（第N份）`，拿去解析反而会算错
        target = infer_target_name(
            self._known_names(target_dir, claimed),
            doc_type=item.doc_type,
            case_name=owner_name,
        )
        filename = build_archive_name(
            ordinal=target.ordinal,
            # 命中同名文书时用卷宗里的写法（「退费账户确认书」而不是拆解侧的
            # 「诉讼费用退费账户确认书」），避免同一份材料在卷宗里出现两种叫法
            # 落盘的文书名一律去掉清洗时换出来的下划线（卷宗里不用那个字符）
            doc_type=clean_doc_type(target.doc_type or item.doc_type),
            case_name=owner_name,
            version=target.version,
            # 命中同名文书时用它的版本日期（V4_20261106 的草稿 → 签章件也是
            # V4_20261106）；未命中才是新文书，用调用方给的归档日期
            date=target.date or date,
        )
        if copy_no >= 2:
            filename = self._with_suffix_marker(filename, f"{PAREN_OPEN}第{copy_no}份{PAREN_CLOSE}")

        write_dir.mkdir(parents=True, exist_ok=True)
        filename = self._unique_name(write_dir, filename, claimed)
        # B-INJ-12 纵深：落盘前再断言一次（clean_doc_type / build_archive_name 已清洗，
        # 这里拦调用方绕过、既有文件名被篡改、或目标路径本身是符号链接逃逸的情况）。
        try:
            assert_safe_filename(filename)
        except ValueError:
            return _Outcome(None, f"文件名越界：{filename}")
        path = write_dir / filename
        resolved_root = root.resolve()
        if path.is_symlink() or not path.resolve().is_relative_to(resolved_root):
            return _Outcome(None, f"目标文件越界：{filename}")
        with path.open("wb") as handle:
            handle.write(item.content)
        claimed.setdefault(write_dir, set()).add(filename)

        logger.info("扫描件已归档: path=%s, 副本=%s", path, copy_no >= 2)
        return _Outcome(
            ArchivedFile(
                filename=filename,
                subdir=self._relative_label(root, write_dir),
                absolute_path=str(path),
                is_duplicate=copy_no >= 2,
            )
        )

    def _placement(
        self,
        material_dir: Path,
        subdir_names: Sequence[str],
        item: ArchiveItem,
        *,
        root: Path,
        lawyer_dir: Path | None,
    ) -> _Placement:
        """定目标目录：`item.subdir` → 律师资料区 → 材料类型映射 → 兜底子目录 → 立案材料目录本身。"""
        if item.subdir:
            directory = self._confined_dir(material_dir, item.subdir)
            if directory is None:
                return _Placement(None, f"子目录越界：{item.subdir}")
            return _Placement(directory)

        # 律师资料先于材料类型：委托代理合同的 material_type 是「委托材料」，
        # 按类型映射会落到立案材料的 `3-委托材料`——那正是这次要修的错误落位。
        if is_lawyer_material(item.doc_type, item.material_type):
            return self._lawyer_placement(root=root, lawyer_dir=lawyer_dir)

        name = resolve_subdir(subdir_names, item.material_type) or fallback_subdir(subdir_names)
        if name is not None:
            directory = self._confined_dir(material_dir, name)
            if directory is None:
                return _Placement(None, f"子目录越界：{name}")
            return _Placement(directory)

        if not subdir_names:
            # 立案材料目录下没有子目录（模板未建层级）：直接落在它本身
            return _Placement(material_dir)
        return _Placement(None, f"未找到匹配的子目录：{item.material_type}")

    def _lawyer_placement(self, *, root: Path, lawyer_dir: Path | None) -> _Placement:
        """律师资料类文书 → `<案件根>/1-律师资料/1-合同`。

        合同子目录缺了就补建模板里的 `1-合同`：补的是**既有**律师资料区下的一层，
        与「只在既有立案材料目录下补子目录」同一条边界。
        整个律师资料区都不存在时不猜位置、不建顶层目录树——跳过并说明原因，
        律师在核对说明的「未归档条目」里能看到，而不是又默默落进 `9-其他立案材料`。
        """
        if lawyer_dir is None:
            return _Placement(None, f"未找到「{LAWYER_ZONE_KEYWORD}」目录，未归档")
        name = resolve_lawyer_subdir(self._subdir_names(lawyer_dir)) or LAWYER_CONTRACT_SUBDIR_DEFAULT
        # 越界收敛的基准是律师资料区自己：绑定根可能只是阶段目录（`…/3-一审`），
        # 而律师资料区在案名下一层，拿绑定根当基准会把正确落位误判成「越界」。
        directory = self._confine(lawyer_dir, lawyer_dir / name)
        if directory is None:
            return _Placement(None, f"子目录越界：{lawyer_dir.name}/{name}")
        return _Placement(directory)

    def _confined_dir(self, material_dir: Path, name: str) -> Path | None:
        """把子目录名收敛到立案材料目录内；`..` 或符号链接逃逸一律返回 None。"""
        return self._confine(material_dir, material_dir / name)

    def _confine(self, base: Path, candidate: Path) -> Path | None:
        """把候选目录收敛到 `base` 内（`resolve()` 后比，符号链接逃逸也算越界）。"""
        resolved = candidate.resolve()
        try:
            resolved.relative_to(base)
        except ValueError:
            return None
        return resolved

    def _known_names(self, directory: Path, claimed: Mapping[Path, set[str]]) -> list[str]:
        """推断序号/版本要看的既有文件名：磁盘上的 + 本次已写入的。"""
        names: list[str] = []
        if directory.is_dir():
            try:
                names = [child.name for child in directory.iterdir()]
            except OSError:
                logger.warning("枚举目标子目录失败，退化为只看本次已写入的文件: %s", directory)
        names.extend(sorted(claimed.get(directory, set())))
        return names

    def _unique_name(self, directory: Path, filename: str, claimed: Mapping[Path, set[str]]) -> str:
        """目标文件名被占用时追加 `_2`、`_3`……绝不覆盖既有文件。"""
        taken = claimed.get(directory, set())
        candidate = filename
        counter = 2
        while candidate in taken or (directory / candidate).exists():
            candidate = self._with_suffix_marker(filename, f"_{counter}")
            counter += 1
        return candidate

    def _with_suffix_marker(self, filename: str, marker: str) -> str:
        """在扩展名前插标记：`1-起诉状（案名）V4_20261106.pdf` → `…V4_20261106_2.pdf`。"""
        path = Path(filename)
        return f"{path.stem}{marker}{path.suffix}"

    def _same_document_already_filed(
        self,
        directory: Path,
        item: ArchiveItem,
        claimed: Mapping[Path, set[str]],
        signature_cache: dict[Path, list[list[float]]] | None,
    ) -> str | None:
        """卷宗里是不是已经有同一份材料（同名 + 逐页比对一致）；有就返回它的文件名。

        只比**同一份卷宗目录里、文书名归一后相同**的已存在 PDF：
        - 同名是硬约束（不同版式的表单页指纹可能比真副本还像，见 `scan_archive_naming`）；
        - 逐页比对用 `documents_match`（容忍副本差一页、容忍不同一次扫描）。

        代价：命中同名文件时要把卷宗里那份 PDF 渲染一遍算指纹（一份一次，缓存在
        `signature_cache` 里）。一份十页的扫描件约 0.5s，只在“卷宗里已有同名材料”时发生。
        """
        if not item.page_signatures:
            return None
        wanted = canonical_doc_type(item.doc_type)
        if not wanted:
            return None
        for name in self._known_names(directory, claimed):
            parsed = parse_document_name(name)
            if parsed is None or canonical_doc_type(parsed.doc_type) != wanted:
                continue
            path = directory / name
            if not path.is_file():
                continue
            signatures = self._file_page_signatures(path, signature_cache)
            if signatures and documents_match(item.page_signatures, signatures):
                return name
        return None

    def _file_page_signatures(
        self,
        path: Path,
        cache: dict[Path, list[list[float]]] | None,
    ) -> list[list[float]]:
        """算一份**已落盘** PDF 的逐页指纹（带缓存）；读不出来就当没有指纹。

        指纹实现复用拆分域那一份（`page_fingerprint.page_signature`）：两处各写一套，
        阈值就再也对不上了。延迟导入是为了不让 cases 在模块层反向依赖 pdf_splitting。
        """
        if cache is not None and path in cache:
            return cache[path]
        signatures: list[list[float]] = []
        try:
            import pymupdf

            from apps.pdf_splitting.services.split.page_fingerprint import page_signature

            with pymupdf.open(str(path)) as document:
                signatures = [page_signature(page) for page in document]
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("读取卷宗内已有材料的页指纹失败，按「不同材料」处理: %s (%s)", path, exc)
            signatures = []
        if cache is not None:
            cache[path] = signatures
        return signatures

    def _relative_label(self, root: Path, directory: Path) -> str:
        """展示用的子目录：相对绑定根（如 `3-一审/1-立案材料/1-起诉状`）。"""
        try:
            return directory.relative_to(root).as_posix()
        except ValueError:
            return str(directory)

    # ── 目录发现 ────────────────────────────────────────────────────────────

    def _locate_material_dir(self, root: Path) -> Path:
        """从绑定根浅层优先找「立案材料」目录；找不到就用绑定根本身。"""
        queue: deque[tuple[Path, int]] = deque([(root, 0)])
        while queue:
            current, depth = queue.popleft()
            if depth and MATERIAL_DIR_KEYWORD in current.name:
                return current
            if depth >= MAX_MATERIAL_DIR_DEPTH:
                continue
            queue.extend((child, depth + 1) for child in self._child_dirs(current))
        return root

    def _tree_root(self, root: Path) -> Path:
        """案件目录树的根：绑定根本身，或它上面两层内**含律师资料区**的那一层。

        真实卷宗里绑定根常常只是阶段目录（`…/案名/3-一审`，实测本案就是这样），
        而 `1-律师资料` 在案名下一层。判据是「这一层下面找得到律师资料区」而不是
        写死往上跳几层：绑定根就是案名时第一轮就命中，不会跑到别人的目录去。
        找不到律师资料区时仍返回绑定根——行为与改造前完全一致。
        """
        for base in (root, *list(root.parents)[:2]):
            if self._has_lawyer_zone_directly(base):
                return base
        return root

    def _has_lawyer_zone_directly(self, base: Path) -> bool:
        """这一层底下有没有「律师资料」区（只看**直接子级**）。

        不能复用 `_locate_lawyer_dir` 的两层搜索：往上爬时两层命中会把**兄弟测试/
        兄弟案件目录**里的 `1-律师资料` 也算进来，于是整棵上级目录都被当成案件根。
        """
        if LAWYER_ZONE_KEYWORD in base.name:
            return True
        return any(LAWYER_ZONE_KEYWORD in child.name for child in self._child_dirs(base))

    def _locate_lawyer_dir(self, root: Path) -> Path | None:
        """找「律师资料」区（模板固定在案件根下一层：`1-律师资料`）；找不到返回 None。

        只认**目录名**关键字，不按整个路径做子串匹配：案由目录名（`…买卖合同纠纷一案`）
        里也有「合同」，按路径子串匹配会让整棵案件目录都看起来像合同区。
        最深只看到两层：律师资料区是一个**区**，不是散落的子目录；再深找会把
        `3-一审/1-立案材料/…` 里的东西误当律师资料。
        """
        if LAWYER_ZONE_KEYWORD in root.name:
            return root
        for child in self._child_dirs(root):
            if LAWYER_ZONE_KEYWORD in child.name:
                return child
        for child in self._child_dirs(root):
            for grandchild in self._child_dirs(child):
                if LAWYER_ZONE_KEYWORD in grandchild.name:
                    return grandchild
        return None

    def _child_dirs(self, directory: Path) -> list[Path]:
        try:
            return sorted((child for child in directory.iterdir() if child.is_dir()), key=lambda p: p.name)
        except OSError:
            logger.warning("列举案件目录失败，跳过该层: %s", directory)
            return []

    def _subdir_names(self, material_dir: Path) -> list[str]:
        return [child.name for child in self._child_dirs(material_dir)]

    # ── 副本分组 ────────────────────────────────────────────────────────────

    def _copy_groups(self, items: Sequence[ArchiveItem]) -> list[list[int]]:
        """按页指纹把「同一份文书的重复件」分组，组内条目下标有序（第一个是正本）。

        **只在同名文书内部比对**（`doc_type` 必须完全一致）。仅靠图像距离区分不了
        版式相近的不同单页表格：送达地址确认书与退费账号确认书都是「一页表头 + 表格」，
        像素级相似度可能高于同一份文书的两份扫件；而尾部这些表格的文书名本来就不一样。
        端到端测试就是这个组合报出来的错（把两份不同文书并成了一组）。

        没有 `page_signatures` 的条目一律不参与——判不了就当正本，宁可多留一份。
        """
        by_doc_type: dict[str, dict[str, list[list[float]]]] = {}
        for index, item in enumerate(items):
            if not item.page_signatures:
                continue
            key = item.doc_type.strip()
            by_doc_type.setdefault(key, {})[str(index)] = [list(page) for page in item.page_signatures]

        groups: list[list[int]] = []
        for signatures in by_doc_type.values():
            if len(signatures) < 2:
                continue
            groups.extend([int(key) for key in group] for group in group_copies(signatures))
        # 组内/组间都按原始顺序：下游用 copy_no 算「第N份」，顺序不稳会写出不同的文件名
        return sorted((sorted(group) for group in groups), key=lambda group: group[0])

    # ── 核对说明 ────────────────────────────────────────────────────────────

    def _notice_dir(self, root: Path, material_dir: Path, written_dirs: Sequence[Path]) -> Path:
        """核对说明写哪里：跟随整批出区的那一组材料的公共父目录。

        缺省写在立案材料（律师默认先看那里），但一批扫描件可能**整批都不属于**
        立案材料——实测一份律师资料快递件全落 `1-律师资料/1-合同`，说明若还写在
        立案材料，律师打开律师资料目录核对时根本看不到它。所以：

        - 全部落立案材料目录内（历史常态）→ 仍写立案材料，行为不变；
        - **整批**都落在立案材料之外（如全进律师资料）→ 写到那一组的公共父目录；
        - 混装（两边都有）→ 仍写立案材料，且**只写一份**，不两边各写一条容易分叉的记录。
        公共父目录退到案件根或不落在案件根下时，一律退回立案材料，绝不把说明丢在案根。
        """
        if not written_dirs:
            return material_dir
        outside = [directory for directory in written_dirs if not self._is_within(material_dir, directory)]
        if not outside or len(outside) != len(written_dirs):
            return material_dir
        try:
            common = Path(os.path.commonpath([str(directory) for directory in outside]))
        except ValueError:
            # Windows 跳盘符等无法求公共父目录的情形：退回老位置
            return material_dir
        if common == root or root not in common.parents:
            return material_dir
        return common

    def _is_within(self, base: Path, candidate: Path) -> bool:
        """`candidate` 是否在 `base` 下（含相等）。"""
        try:
            candidate.relative_to(base)
        except ValueError:
            return False
        return True

    def _write_notice(
        self,
        notice_dir: Path,
        *,
        date: str,
        rows: Sequence[_NoticeRow],
        skipped: Sequence[Mapping[str, str]],
    ) -> str:
        """写 `00-拆分与核对说明.md`（律师据此核对落位与命名）；写在本次落盘目录里。"""
        lines = [
            "# 拆分与核对说明",
            "",
            f"本文件由系统自动生成（归档日期：{date}）。请按本表核对每份文书的落位与命名。",
            "",
            "| 序号 | 文书名 | 目标子目录 | 文件名 | 字节数 | 是否副本 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for index, row in enumerate(rows, start=1):
            lines.append(
                f"| {index} | {_cell(row.doc_type)} | {_cell(row.subdir)} | {_cell(row.filename)} "
                f"| {row.size} | {'是' if row.is_duplicate else '否'} |"
            )
        if skipped:
            lines.extend(["", "## 未归档条目", ""])
            lines.extend(f"- {_cell(item['doc_type'])}：{_cell(item['reason'])}" for item in skipped)

        path = notice_dir / NOTICE_FILENAME
        with path.open("wb") as handle:
            handle.write(("\n".join(lines) + "\n").encode("utf-8"))
        return str(path)

    # ── 案件 ────────────────────────────────────────────────────────────────

    def _load_case(self, case_id: int) -> Case:
        """取案名（文件名里要带）。权限已由绑定服务在 `get_binding()` 里校验过。"""
        case = Case.objects.filter(id=case_id).first()
        if case is None:
            raise NotFoundError(
                message="案件不存在",
                code="CASE_NOT_FOUND",
                errors={"case_id": f"ID 为 {case_id} 的案件不存在"},
            )
        return case
