"""绑定文件夹「预处理 + AI 整理」的 API 契约。

两段式：`plan` 只读返回建议，`apply` 执行律师勾选过的那些条目。
拆成两个端点而不是一个 `?dry_run=`：前端要能让人在两步之间改名字、取消勾选，
建议本身也不该跟「有没有写权限」耦合在一起（只读也能先看方案）。
"""

from __future__ import annotations

from ninja import Schema

__all__: list[str] = [
    "FolderOrganizePlanIn",
    "FolderOrganizeItemOut",
    "FolderOrganizePlanOut",
    "FolderOrganizeApplyItemIn",
    "FolderOrganizeApplyIn",
    "FolderOrganizeApplyOut",
]


class FolderOrganizePlanIn(Schema):
    """整理哪个目录：空串 = 项目根目录。"""

    subpath: str = ""
    max_files: int = 30


class FolderOrganizeItemOut(Schema):
    """一条整理建议（前端逐行勾选/改名）。"""

    subpath: str
    """文件当前相对路径"""
    name: str
    """文件当前名"""
    new_name: str
    """建议的新文件名（可能等于原名）"""
    renamed: bool
    """是否需要改名（前端据此决定要不要高亮）"""
    move_to: str
    """建议归档到的子目录名（空 = 留在原目录）"""
    target_subpath: str
    """归档后的目录相对路径"""
    summary: str = ""
    """一句话说明这份文件是什么"""
    confidence: float = 0.0
    has_text: bool = False
    """是否取到了正文（False 表示只按文件名判断，可信度要打折）"""


class FolderOrganizePlanOut(Schema):
    folder: str = ""
    items: list[FolderOrganizeItemOut] = []
    candidates: list[str] = []
    """可选的归档目录（只含磁盘上已存在的）"""
    skipped: int = 0
    """取不到建议的条目数"""
    unsupported: int = 0
    """文件类型不在可分析范围（图片 / 压缩包）的份数：界面要说清楚「不是没文件」"""


class FolderOrganizeApplyItemIn(Schema):
    subpath: str
    new_name: str = ""
    target_subpath: str = ""


class FolderOrganizeApplyIn(Schema):
    items: list[FolderOrganizeApplyItemIn]
    write_markdown: bool = True
    """同时为每份能取到正文的文件写一份同名 `.md` 旁注（界面默认勾选）"""


class FolderOrganizeApplyOut(Schema):
    done: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
