"""Business logic services."""

import tempfile
import zipfile
from pathlib import Path
from typing import Any

from apps.core.filesystem.upload_paths import unique_arcname
from apps.documents.services.generation.path_utils import safe_arcname


class ZipPackager:
    def create(self, folder_structure: dict[str, Any], documents: list[tuple[str, bytes, str]]) -> bytes:
        """把文件夹骨架 + 文书打成 ZIP，返回整包字节。

        为什么先落盘再读回（而不是 ``BytesIO``）：``BytesIO.getvalue()`` 会把内部
        缓冲再复制一份，一份 100 MiB 的卷宗 ZIP 峰值就是 2 × 100 MiB。写到临时文件
        再读回只有 1 份字节驻留，且临时文件在 ``finally`` 里删掉（成功失败都不留）。
        保留 bytes 返回值是因为下载接口的响应体与调用方契约（含存量测试）都要字节；
        等下载链路改成流式响应，再把它换成一个「返回临时路径 + 调用方负责清理」的入口。
        """
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="zip-package-", suffix=".zip", delete=False) as handle:
                tmp_path = Path(handle.name)
                with zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as zip_file:
                    self._write_entries(zip_file, folder_structure, documents)
            return tmp_path.read_bytes()
        finally:
            # 打包半途失败（脏数据 / 磁盘满 / 被打断）也不留垃圾临时文件。
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def _write_entries(
        self, zip_file: zipfile.ZipFile, folder_structure: dict[str, Any], documents: list[tuple[str, bytes, str]]
    ) -> None:
        self._create_folders_in_zip(zip_file, folder_structure, "")
        # 安全审计（2026-10-19）：ZIP 根目录名与骨架节点名来自文件夹模板结构、
        # 文件名来自案件/当事人数据，统一经 safe_arcname 清洗（拒 .. 与绝对路径形态）后写入，
        # 防止恶意名称造成解压路径穿越（zip slip）。
        root = safe_arcname(str(folder_structure.get("name", "") or "folder")) or "folder"
        seen_arcnames: set[str] = set()
        for folder_path, content, filename in documents:
            # 安全审计（2026-10-19）：目录段与文件名分别清洗后再拼接（整体清洗无法剥掉中段的
            # 盘符等绝对路径片段），拒 .. 与绝对路径形态，防解压路径穿越（zip slip）。
            file_path = "/".join(part for part in (root, safe_arcname(folder_path), safe_arcname(filename)) if part)
            # 同名条目经 unique_arcname 追加 _2/_3 后缀，避免解压时后写覆盖先写（静默丢材料）。
            zip_file.writestr(unique_arcname(file_path, seen_arcnames), content)

    def _create_folders_in_zip(self, zip_file: zipfile.ZipFile, structure: dict[str, Any], parent_path: str) -> None:
        if not structure:
            return
        folder_name = safe_arcname(str(structure.get("name", "") or ""))
        if not folder_name:
            return
        current_path = f"{parent_path}/{folder_name}" if parent_path else folder_name
        zip_file.writestr(f"{current_path}/", "")
        children = structure.get("children", [])
        for child in children:
            self._create_folders_in_zip(zip_file, child, current_path)
