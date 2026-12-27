"""OnlyOffice 演示域 API：建会话 / 取会话副本 / 读修订证据。

演示域只服务演示合同（`demo_files/contract-cn-th.docx` 的会话副本），
与真实合同/案件完全隔离。三个端点都要求登录态；sid 本身是 32 hex 的
不可枚举凭证（见 services/demo_session.py）。
"""

from __future__ import annotations

import logging
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from django.http import FileResponse, Http404, HttpRequest
from lxml import etree
from ninja import Router, Schema

from apps.core.security.auth import JWTOrSessionAuth

from ..services.demo_session import DEMO_FILE_NAME, create_session, session_dir

logger = logging.getLogger(__name__)

router = Router(tags=["OnlyOffice"], auth=JWTOrSessionAuth())

#: 返回给前端的展示名（磁盘上的副本固定叫 contract.docx，避免路径随标题漂移）
DEMO_DISPLAY_NAME = "泰国工厂保安服务合同（中英双语）.docx"
DEMO_FILE_URL_TEMPLATE = "/api/v1/onlyoffice/demo/{sid}/file"

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_INS = f"{{{_W}}}ins"
_W_DEL = f"{{{_W}}}del"
_W_T = f"{{{_W}}}t"
_W_DEL_TEXT = f"{{{_W}}}delText"
_W_COMMENT = f"{{{_W}}}comment"
_W_AUTHOR = f"{{{_W}}}author"
_W_DATE = f"{{{_W}}}date"

#: 证据文案上限：面板一行展示，超长只截断不换行（前端也不做二次截断）
EVIDENCE_TEXT_LIMIT = 120

EvidenceKind = Literal["ins", "del", "comment"]


class DemoSessionOut(Schema):
    sid: str
    file_url: str
    file_name: str
    expires_at: str


class DemoEvidenceItem(Schema):
    author: str
    kind: EvidenceKind
    text: str
    at: str = ""


class DemoEvidenceOut(Schema):
    items: list[DemoEvidenceItem]
    file_size: int = 0
    saved_at: str = ""


@router.post("/demo-session", response=DemoSessionOut, summary="新建 OnlyOffice 演示会话")
def create_demo_session(request: HttpRequest) -> DemoSessionOut:
    """复制一份演示合同到新会话目录（不碰任何真实合同），返回 sid 与取文件地址。"""
    session = create_session()
    return DemoSessionOut(
        sid=session.sid,
        file_url=DEMO_FILE_URL_TEMPLATE.format(sid=session.sid),
        file_name=DEMO_DISPLAY_NAME,
        expires_at=session.expires_at.isoformat(),
    )


@router.get("/demo/{sid}/file", summary="取演示会话的合同副本")
def download_demo_file(request: HttpRequest, sid: str) -> FileResponse:
    """会话无效 / 过期返回 404；sid 不匹配任何会话时一律 404（不泄露存在性）。"""
    directory = session_dir(sid)
    if directory is None:
        raise Http404("演示会话不存在或已过期")
    path = directory / DEMO_FILE_NAME
    if not path.is_file():
        raise Http404("演示合同副本不存在")
    return FileResponse(path.open("rb"), as_attachment=True, filename=DEMO_DISPLAY_NAME)


@router.get("/demo/{sid}/evidence", response=DemoEvidenceOut, summary="演示合同修订证据")
def demo_evidence(request: HttpRequest, sid: str) -> DemoEvidenceOut:
    """读会话副本里的修订与批注，按时间升序返回。

    - `word/document.xml` 的 `w:ins` / `w:del`：`w:author` + 文本
      （删除内容在 `w:delText` 里，不能只找 `w:t`）；
    - `word/comments.xml` 的 `w:comment`：`w:author` + `w:text`；
    - 会话有效但副本缺失 / XML 损坏时返回空列表——证据面板宁可空着，
      也不能让演示页因为一份坏 docx 整页报错。
    """
    directory = session_dir(sid)
    if directory is None:
        raise Http404("演示会话不存在或已过期")
    path = directory / DEMO_FILE_NAME
    if not path.is_file():
        return DemoEvidenceOut(items=[])

    stat = path.stat()
    saved_at = datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat()
    return DemoEvidenceOut(items=_collect_evidence(path), file_size=stat.st_size, saved_at=saved_at)


def _node_text(node: etree._Element) -> str:
    """拼接节点内的可见文本：普通文本在 w:t，删除的文本在 w:delText。"""
    text = "".join(child.text or "" for child in node.iter(_W_T, _W_DEL_TEXT))
    return text[:EVIDENCE_TEXT_LIMIT]


def _collect_evidence(docx: Path) -> list[DemoEvidenceItem]:
    """从 docx 里抽取修订/批注，按 `at` 升序。

    docx 就是 zip，只读需要的两个 part；不改文件、不依赖 python-docx
    （它没有修订/批注的高层读取 API，绕不开裸 XML）。
    """
    try:
        with zipfile.ZipFile(docx) as zf:
            document_xml = zf.read("word/document.xml")
            try:
                comments_xml = zf.read("word/comments.xml")
            except KeyError:
                comments_xml = b""
    except (OSError, KeyError, zipfile.BadZipFile):
        logger.warning("演示合同不是可解析的 docx: %s", docx, exc_info=True)
        return []

    from apps.core.utils.safe_xml import parse_xml

    items: list[DemoEvidenceItem] = []
    try:
        revision_kinds: tuple[tuple[str, EvidenceKind], ...] = ((_W_INS, "ins"), (_W_DEL, "del"))
        # B-INJ-20 纵深：显式关闭实体解析 / 网络访问 / huge_tree
        document_root = parse_xml(document_xml)
        for tag, kind in revision_kinds:
            for node in document_root.iter(tag):
                items.append(
                    DemoEvidenceItem(
                        author=node.get(_W_AUTHOR) or "",
                        kind=kind,
                        text=_node_text(node),
                        at=node.get(_W_DATE) or "",
                    )
                )
        if comments_xml:
            comments_root = parse_xml(comments_xml)
            for node in comments_root.iter(_W_COMMENT):
                items.append(
                    DemoEvidenceItem(
                        author=node.get(_W_AUTHOR) or "",
                        kind="comment",
                        text=_node_text(node),
                        at=node.get(_W_DATE) or "",
                    )
                )
    except etree.XMLSyntaxError:
        logger.warning("演示合同 XML 损坏，证据为空: %s", docx, exc_info=True)
        return []

    return sorted(items, key=lambda item: item.at)
