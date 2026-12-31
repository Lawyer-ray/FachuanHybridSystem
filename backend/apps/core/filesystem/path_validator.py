"""Module for path validator."""

import re
from typing import Any

from apps.core.exceptions import ValidationException
from apps.core.utils.path import Path

# 外层成对引号映射：终端 / Finder 复制路径时常见在路径前后带一层或多层引号。
# 只剥「首尾互相配对」的引号；未闭合、只在一端出现或位于路径中间的引号一律原样保留，
# 后续仍交给 validate_folder_path 的原有分支判定（例如中间的双引号仍按非法字符拒绝）。
_OUTER_QUOTE_PAIRS: dict[str, str] = {
    "'": "'",
    '"': '"',
    "`": "`",
    "‘": "’",
    "“": "”",
    "「": "」",
    "『": "』",
    "＂": "＂",
}


def normalize_folder_path(raw: str | None) -> str:
    """规范化文件夹路径的统一入口：去首尾空白，反复剥掉成对包裹的外层引号。

    支持 ASCII 单引号 / 双引号 / 反引号，以及常见中文成对引号（‘ ’、“ ”、「 」、「 』、全角 ＂）。
    纯空白（或剥完后为空）返回空串；未闭合引号按原样返回，仍走原有校验。
    """
    if raw is None:
        return ""
    value = str(raw).strip()
    while len(value) >= 2:
        closing = _OUTER_QUOTE_PAIRS.get(value[0])
        if closing is None or value[-1] != closing:
            break
        inner = value[1:-1].strip()
        if not inner:
            return ""
        value = inner
    return value


class FolderPathValidator:
    def is_smb_or_unc_path(self, path: str) -> bool:
        """是否为真正的远程路径：``smb://`` 或 UNC ``\\\\host\\share``。

        注意不含 POSIX 前导 ``//``：它在 POSIX 上只是本地路径的写法，
        ``Path('//tmp').resolve() == Path('/tmp')``。把它当网络路径放行会绕过
        浏览根校验（安全审计 093-be-core-1，P0），因此只有 ``smb://`` / UNC
        才享有「可直绑但不支持在线浏览」的语义。
        """
        value = normalize_folder_path(path)
        return value.lower().startswith("smb://") or value.startswith("\\\\")

    def is_posix_double_slash_path(self, path: str) -> bool:
        """是否为 POSIX 前导双斜杠绝对路径（``//host/share`` / ``//tmp``）。

        与 Windows UNC（反斜杠）区分开：POSIX 前导 ``//`` 会被 ``Path.resolve()``
        折成单斜杠本地路径，绝不能按网络路径放行。
        """
        value = normalize_folder_path(path)
        return value.startswith("//")

    def is_network_path(self, path: str) -> bool:
        """是否为网络路径（smb:// / UNC `\\\\host\\share` / POSIX 双斜杠 `//host/share`）。

        B-INJ-23：`//host/share` 在 POSIX 上 `Path(...).resolve()` 会折成
        `/host/share`（可能恰好是本地合法目录），不识别就会被当作本地路径绑定/浏览。
        因此统一把前导 `//` 也归为网络路径。正常绝对路径只有一个前导 `/`，不受影响。

        安全审计 093-be-core-1：这个更宽的判定只用于「拒绝在线浏览」；绑定时的
        「是否放行跳过允许根校验」必须用更窄的 :meth:`is_smb_or_unc_path`。
        """
        return self.is_smb_or_unc_path(path) or self.is_posix_double_slash_path(path)

    def ensure_not_posix_double_slash(self, path: str, *, message: str = "绑定目录越界") -> None:
        """拒绝 POSIX 前导双斜杠路径（纵深防御，防历史脏绑定绕过允许根）。"""
        if self.is_posix_double_slash_path(path):
            raise ValidationException(
                message=message,
                code="BINDING_ROOT_FORBIDDEN",
                errors={"folder_path": "不允许 POSIX 双斜杠绝对路径"},
            )

    def validate_folder_path(self, path: str) -> tuple[bool, str | None]:
        value = normalize_folder_path(path)
        if not value:
            return False, "请输入文件夹路径"

        if value.startswith("//"):
            # 安全审计 093-be-core-1（P0）：POSIX 前导 `//` 会被 Path.resolve() 折成
            # 单斜杠真实路径，既不是 smb:// 也不是 UNC；放行会绕过绑定允许根校验。
            return False, "不允许 POSIX 双斜杠绝对路径"

        if value.startswith("/"):
            if re.search(r'[<>:"|?*]', value):
                return False, "路径包含非法字符"
            return True, None

        if re.match(r"^[A-Za-z]:[\\/]", value):
            rest = value[2:]
            if ":" in rest:
                return False, "路径包含非法字符"
            if re.search(r'[<>"|?*]', rest):
                return False, "路径包含非法字符"
            return True, None

        if value.lower().startswith("smb://") or value.startswith("\\\\"):
            return True, None

        return False, "请输入有效的文件夹路径"

    def sanitize_file_name(self, file_name: str) -> str:
        raw = "" if file_name is None else str(file_name)
        if not raw or not raw.strip():
            raise ValidationException(
                message="文件名不能为空", code="INVALID_FILE_NAME", errors={"file_name": "文件名不能为空"}
            )

        name = raw
        if "/" in name or "\\" in name:
            raise ValidationException(
                message="文件名包含非法路径分隔符",
                code="INVALID_FILE_NAME",
                errors={"file_name": "文件名不能包含路径分隔符"},
            )

        base = Path(name).name
        if not str(base).strip() or base in {".", ".."}:
            raise ValidationException(
                message="文件名无效", code="INVALID_FILE_NAME", errors={"file_name": "文件名无效"}
            )

        return str(base)

    def sanitize_relative_dir(self, dir_path: str) -> list[str]:
        if not dir_path or not str(dir_path).strip():
            raise ValidationException(
                message="子目录路径无效", code="INVALID_SUBDIR", errors={"subdir": "子目录路径不能为空"}
            )

        raw = str(dir_path).strip().replace("\\", "/")
        if raw.startswith("/"):
            raise ValidationException(
                message="子目录路径必须为相对路径", code="INVALID_SUBDIR", errors={"subdir": "子目录路径必须为相对路径"}
            )
        if re.match(r"^[A-Za-z]:[\\/]", raw):
            raise ValidationException(
                message="子目录路径必须为相对路径", code="INVALID_SUBDIR", errors={"subdir": "子目录路径必须为相对路径"}
            )

        parts = [p for p in raw.split("/") if p not in {"", "."}]
        if not parts or any(part == ".." for part in parts):
            raise ValidationException(
                message="子目录路径包含非法片段", code="INVALID_SUBDIR", errors={"subdir": "子目录路径不能包含 .."}
            )

        return parts

    def normalize_relative_path(self, relative_path: str) -> str:
        if relative_path is None:
            raise ValidationException(
                message="相对路径不能为空", code="INVALID_RELATIVE_PATH", errors={"relative_path": relative_path}
            )

        raw = str(relative_path).strip().replace("\\", "/")
        if raw.startswith("/") or raw.startswith("~"):
            raise ValidationException(
                message="禁止使用绝对路径", code="INVALID_RELATIVE_PATH", errors={"relative_path": relative_path}
            )
        if re.match(r"^[A-Za-z]:[\\/]", raw):
            raise ValidationException(
                message="禁止使用绝对路径", code="INVALID_RELATIVE_PATH", errors={"relative_path": relative_path}
            )

        parts = [p for p in raw.split("/") if p not in {"", "."}]
        if any(p == ".." for p in parts):
            raise ValidationException(
                message="路径包含非法跳转", code="INVALID_RELATIVE_PATH", errors={"relative_path": relative_path}
            )

        for p in parts:
            if re.search(r'[<>:"|?*]', p):
                raise ValidationException(
                    message="路径包含非法字符", code="INVALID_RELATIVE_PATH", errors={"relative_path": relative_path}
                )

        return "/".join(parts)

    def sanitize_zip_member_path(self, member_name: str) -> list[str]:
        if not member_name:
            raise ValidationException(message="压缩包条目无效", code="INVALID_ZIP_ENTRY", errors={"entry": "空条目"})

        name = member_name.replace("\\", "/")
        while name.startswith("/"):
            name = name[1:]

        if not name or name in {".", ".."}:
            raise ValidationException(message="压缩包条目无效", code="INVALID_ZIP_ENTRY", errors={"entry": member_name})

        if ":" in name.split("/", 1)[0]:
            raise ValidationException(
                message="压缩包条目包含非法路径", code="INVALID_ZIP_ENTRY", errors={"entry": member_name}
            )

        parts = [p for p in name.split("/") if p not in {"", "."}]
        if not parts or any(p == ".." for p in parts):
            raise ValidationException(
                message="压缩包条目包含非法片段", code="INVALID_ZIP_ENTRY", errors={"entry": member_name}
            )

        return parts

    def ensure_within_base(self, base_dir: Path, target_path: Path) -> None:
        base_abs = str(Path(str(base_dir))).rstrip("/\\")
        target_abs = str(Path(str(target_path)))
        if target_abs == base_abs:
            return
        if not target_abs.startswith(base_abs + "/") and not target_abs.startswith(base_abs + "\\"):
            raise ValidationException(message="路径越界", code="PATH_TRAVERSAL", errors={"path": str(target_path)})

    def mkdirs(self, path_obj: Any) -> None:
        if hasattr(path_obj, "makedirs_p"):
            path_obj.makedirs_p()
            return
        if hasattr(path_obj, "mkdir"):
            try:
                path_obj.mkdir(parents=True, exist_ok=True)
            except TypeError:
                path_obj.mkdir()
            return
        raise ValidationException(message="无法创建目录", code="MKDIR_FAILED", errors={"path": str(path_obj)})
