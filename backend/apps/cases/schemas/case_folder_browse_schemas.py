"""案件绑定文件夹浏览的 API schemas。"""

from __future__ import annotations

from .base import Schema

__all__: list[str] = [
    "CaseFolderSubfolderSchema",
    "CaseFolderFileSchema",
    "CaseFolderEntriesResponseSchema",
    "CaseFolderEntryNameIn",
    "CaseFolderCopyIn",
    "CaseFolderPathIn",
    "CaseFolderSaveOut",
]


class CaseFolderSubfolderSchema(Schema):
    name: str
    """绑定根下的相对路径（posix，不含开头斜杠），下钻时原样回传"""

    subpath: str
    """子目录下**一层**文件数（不递归、跳隐藏文件）；前端折叠目录据此显示子项数"""
    file_count: int = 0


class CaseFolderFileSchema(Schema):
    name: str
    subpath: str
    size: int
    modified_at: str


class CaseFolderEntriesResponseSchema(Schema):
    browsable: bool
    message: str | None = None
    path_display: str = ""
    subpath: str = ""
    parent_subpath: str = ""
    folders: list[CaseFolderSubfolderSchema] = []
    files: list[CaseFolderFileSchema] = []


class CaseFolderEntryNameIn(Schema):
    """新建 / 重命名共用入参：subpath 定位目标（mkdir 为父目录、rename 为条目本身），name 为新名字。"""

    subpath: str = ""
    name: str


class CaseFolderCopyIn(Schema):
    """复制入参：subpath 为复制源，dest_subpath 为目标目录（空 = 绑定根）。"""

    subpath: str
    dest_subpath: str = ""


class CaseFolderPathIn(Schema):
    """删除入参：subpath 定位要移入回收目录的条目。"""

    subpath: str


class CaseFolderSaveOut(Schema):
    """原地覆写保存结果：新 subpath / 文件名 / 字节大小 / modified_at（供乐观锁刷新）。"""

    subpath: str
    name: str
    size: int = 0
    modified_at: str | None = None
