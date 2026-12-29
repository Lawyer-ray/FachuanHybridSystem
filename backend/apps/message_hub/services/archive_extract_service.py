"""上传压缩包展开 —— zip/rar/7z 拖进材料预处理台直接变成包内文件。

## 行为

```
材料.zip ─┐
合同.rar ─┼─ expand_upload_files() ─→ [a.pdf, b.jpg, 子目录/c.docx, ...]
发票.7z  ─┘      （压内文件逐个过同一套白名单/限额，展开后与逐个上传等价）
```

- **zip**：stdlib ``zipfile``（所有环境可用）。解压前先读 ``infolist`` 核对
  条目数/单条大小/总大小/压缩比（zip 炸弹防线）；**实际解压逐块流式复制**，
  不信任 infolist 谎报的大小（增量计数，超限即中止）。
- **rar / 7z**：``bsdtar``（libarchive）子进程解到临时目录后收集。**解压前**先用
  ``bsdtar -tvf --numeric-owner`` 读取目录列表，按与 zip 相同的口径核对条目数/
  单条大小/未压缩总量，超限直接拒绝（不把解压产物写进临时目录）；listing 无法
  解析时保守拒绝（fail-closed）。解压子进程另加 POSIX 资源限制兜底
  （``RLIMIT_FSIZE`` 防单文件写到磁盘、``RLIMIT_CPU`` 防 CPU 炸弹），防 listing
  谎报或 libarchive 解释差异。二进制缺失时给明确错误而不是 500；具体格式支持面
  取决于系统 libarchive 构建。
- **加密压缩包**：识别 zipfile/bsdtar 的加密特征，明确提示「解密后再上传」。
- **分卷压缩包**（``.part1.rar`` / ``.z01`` / ``.zip.001`` 等）直接预检拒绝，
  提示先合并成完整压缩包。
- **安全**：
  - 路径穿越（zip slip）：条目名清洗为安全的 posix 相对路径，含 ``..``
    或绝对路径成分的条目**直接丢弃并计数**；
  - 容量：单条 ≤ 1GB（与直传单文件上限一致）、单包 ≤ 1000 条 /
    8GB 未压缩总量、zip 压缩比 > 100 判为炸弹拒绝；rar/7z 亦在解压前按同一组
    常量预检（目录条与 zip 同口径不计入条目数）；
  - 白名单：展开后的内层文件走与直传完全相同的扩展名校验；
  - 嵌套压缩包**不递归**（内层 .zip/.rar/.7z 按普通压缩包附件保留，
    需要时用户可再拖一次）——防一层套一层的放大攻击。
- **噪声清理**：``__MACOSX/``、``.DS_Store``、``Thumbs.db``、
  ``desktop.ini`` 等 OS/压缩工具产物静默跳过。
- **内存**：全程流式——压缩包本体与展开产物都落 ``SpooledTemporaryFile``
  （小文件驻内存 8MB，超限自动滚磁盘），不再整包读进内存。
- **溯源**：展开产物带 ``expanded_from`` 属性（来源压缩包名），落库时写进
  附件 meta，前端可展示「来自 xxx.zip」。

展开产物提供与直传上传件同构的 name/size/content_type/seek 接口，
下游落盘/页数统计/追加协议零改动。
"""

from __future__ import annotations

import logging
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from django.core.files.base import File

from apps.core.exceptions import ValidationException
from apps.message_hub.services.upload_policy import (
    _MULTIPART_RE,
    ARCHIVE_EXTENSIONS,
    MANUAL_UPLOAD_MAX_SIZE_BYTES,
    is_archive_filename,
    is_multipart_filename,
    validate_manual_upload_file,
)

# is_archive_filename / is_multipart_filename / validate_manual_upload_file 在此
# re-export：历史调用方按 ``from apps.message_hub.services.archive_extract_service
# import is_archive_filename`` 这种路径取用（含测试），搬到 upload_policy 后这些
# 路径必须继续可用。
__all__ = [
    "ARCHIVE_EXTENSIONS",
    "_MULTIPART_RE",
    "expand_upload_files",
    "is_archive_filename",
    "is_multipart_filename",
    "validate_manual_upload_file",
]

logger = logging.getLogger("apps.message_hub")

#: 单个压缩包展开后的条目数 / 未压缩总量 / 单条大小上限。
#:
#: 单条上限直接引用上传口径（upload_policy），不另设数字：展开后的内层文件
#: 本来就要再过一遍 validate_manual_upload_file，两处数字一旦不一致就会出现
#: 「打包能传、解开被拒」或反之的矛盾。总量给 8 份整包额度——一份 1GB 卷宗
#: 解出十几份百来 MB 的分册是正常业务，200MB 的老值会误杀这类整包。
MAX_ENTRIES = 1000
MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024
MAX_ENTRY_BYTES = MANUAL_UPLOAD_MAX_SIZE_BYTES
#: zip 炸弹防线：未压缩/已压缩 > 该倍数即拒绝
MAX_COMPRESS_RATIO = 100
#: 流式复制块大小
_COPY_CHUNK = 1024 * 1024
#: SpooledTemporaryFile 驻内存上限（超过即滚磁盘）
_SPOOL_MEM_BYTES = 8 * 1024 * 1024
#: bsdtar 子进程墙钟超时（秒）与 CPU 上限（秒，POSIX 资源限制兜底）
_BSDTAR_TIMEOUT_SECONDS = 120
_BSDTAR_CPU_LIMIT_SECONDS = 120
#: bsdtar 目录列表输出上限：1000 条 × 255 字节文件名 + 行头远小于此值；超过即按超限拒绝
_BSDTAR_LISTING_MAX_BYTES = 8 * 1024 * 1024


def _load_posix_resource() -> Any:
    """加载 POSIX ``resource`` 模块；Windows 开发机等无该模块的环境返回 None。"""
    if sys.platform == "win32":
        return None
    try:
        import resource
    except ImportError:  # pragma: no cover - 非 POSIX 兜底
        return None
    return resource


_POSIX_RESOURCE: Any = _load_posix_resource()


def _lower_rlimit(resource_mod: Any, which: int, desired: int) -> None:
    """把 ``which`` 资源软硬上限降到不超过 ``desired``（只降不升，失败不阻断解压）。"""
    try:
        soft, hard = resource_mod.getrlimit(which)
    except (OSError, ValueError):  # pragma: no cover - 平台不支持该资源项
        return
    infinity = resource_mod.RLIM_INFINITY
    new_soft = desired if soft == infinity else min(soft, desired)
    new_hard = desired if hard == infinity else min(hard, desired)
    if new_soft > new_hard:
        new_soft = new_hard
    try:
        resource_mod.setrlimit(which, (new_soft, new_hard))
    except (OSError, ValueError):  # pragma: no cover - 无权限调整时放弃兜底
        return


def _apply_bsdtar_resource_limits() -> None:
    """bsdtar 子进程的 POSIX 资源限制兜底（在 fork 后的子进程里执行）。

    - ``RLIMIT_FSIZE`` = 单条上限：防 listing 谎报/解释差异让单个文件无限写盘；
    - ``RLIMIT_CPU`` = 墙钟超时等长：防高 CPU 压缩算法把解压拖成 CPU 炸弹。
    Windows 无 ``resource`` 时自动跳过。
    """
    resource_mod = _POSIX_RESOURCE
    if resource_mod is None:
        return
    _lower_rlimit(resource_mod, resource_mod.RLIMIT_FSIZE, MAX_ENTRY_BYTES)
    _lower_rlimit(resource_mod, resource_mod.RLIMIT_CPU, _BSDTAR_CPU_LIMIT_SECONDS)


def _bsdtar_preexec_fn() -> Any:
    """返回传给 ``subprocess.run`` 的 ``preexec_fn``（非 POSIX 为 None）。

    Windows 的 ``Popen`` 不接受非空 ``preexec_fn``，且没有 ``resource`` 模块。
    """
    if sys.platform == "win32" or _POSIX_RESOURCE is None:
        return None
    return _apply_bsdtar_resource_limits


#: 系统/压缩工具噪声（不进材料包）
_JUNK_NAMES = {"__MACOSX", ".DS_Store", "Thumbs.db", "desktop.ini"}
_JUNK_PREFIXES = ("__MACOSX/",)

#: 加密特征（zipfile 的 RuntimeError / bsdtar 的 stderr）
_ZIP_ENCRYPTED_MARKERS = ("encrypted", "password required", "password")


def _sanitize_entry_name(raw: str) -> str | None:
    """压缩包条目名 → 安全 posix 相对路径；不安全（穿越/空/噪声）返回 None。"""
    name = (raw or "").strip().replace("\\", "/")
    if not name or name.endswith("/"):
        return None  # 目录条目
    pure = PurePosixPath(name)
    if pure.is_absolute() or any(part in ("..", "") for part in pure.parts if part != ""):
        return None  # 绝对路径 / 上跳 / 双斜杠
    if any(part in _JUNK_NAMES for part in pure.parts):
        return None
    normalized = str(pure)
    if any(normalized.startswith(p) for p in _JUNK_PREFIXES):
        return None
    return normalized


class _ExtractedFile(File):
    """展开产物：显式 size（SpooledTemporaryFile 的 size 探测不可靠）+ 溯源。"""

    def __init__(
        self,
        file_obj: Any,
        name: str,
        size: int,
        content_type: str,
        expanded_from: str = "",
    ) -> None:
        self.file = file_obj
        self.name = name
        self._extracted_size = size
        self.content_type = content_type
        self.expanded_from = expanded_from

    @property
    def size(self) -> int:
        return self._extracted_size


def _make_uploaded(file_obj: Any, name: str, size: int, expanded_from: str = "") -> _ExtractedFile:
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    file_obj.seek(0)
    return _ExtractedFile(file_obj, name, size, mime, expanded_from)


def _reject(reason: str) -> None:
    raise ValidationException(
        f"压缩包无法展开：{reason}",
        code="ARCHIVE_EXTRACT_FAILED",
        errors={"files": reason},
    )


def _stream_copy(src: Any, dst: Any, *, limit_bytes: int, what: str) -> int:
    """逐块复制并增量计数；超过 limit 即中止（防 infolist 谎报的炸弹）。"""
    total = 0
    while True:
        chunk = src.read(_COPY_CHUNK)
        if not chunk:
            return total
        total += len(chunk)
        if total > limit_bytes:
            _reject(f"{what} 实际大小超过上限")
        dst.write(chunk)


def _copy_upload_to_temp(uploaded: Any, tmp_dir: Path) -> Path:
    """把上传的压缩包流式落到临时文件（zipfile/bsdtar 都需要可寻址输入）。"""
    tpath = tmp_dir / "archive.bin"
    size_cap = MAX_TOTAL_BYTES  # 压缩包本体理论上限（与展开总量同级）
    with tpath.open("wb") as dst:
        _stream_copy(uploaded, dst, limit_bytes=size_cap, what="压缩包本体")
    uploaded.seek(0)
    return tpath


def _expand_zip(tpath: Path, archive_name: str) -> list[_ExtractedFile]:
    try:
        zf = zipfile.ZipFile(tpath)
    except (zipfile.BadZipFile, OSError) as exc:
        _reject(f"{archive_name} 不是有效的 zip 文件（{exc}）")
        return []  # pragma: no cover —— _reject 必抛

    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > MAX_ENTRIES:
        _reject(f"{archive_name} 内文件数超过上限（{len(infos)} > {MAX_ENTRIES}）")
    declared_total = sum(i.file_size for i in infos)
    if declared_total > MAX_TOTAL_BYTES:
        _reject(f"{archive_name} 展开后总量超过 {MAX_TOTAL_BYTES // (1024 * 1024)}MB 上限")
    for info in infos:
        if info.file_size > MAX_ENTRY_BYTES:
            _reject(f"{archive_name} 内 {info.filename} 超过单文件 {MAX_ENTRY_BYTES // (1024 * 1024)}MB 上限")
        if info.compress_size > 0 and info.file_size / info.compress_size > MAX_COMPRESS_RATIO:
            _reject(f"{archive_name} 内 {info.filename} 压缩比异常（疑似 zip 炸弹）")

    results: list[_ExtractedFile] = []
    skipped = 0
    actual_total = 0
    for info in infos:
        safe = _sanitize_entry_name(info.filename)
        if safe is None:
            skipped += 1
            continue
        spool: Any = tempfile.SpooledTemporaryFile(max_size=_SPOOL_MEM_BYTES, prefix="fachuan-extract-")
        try:
            with zf.open(info) as src:
                # 限额 = 单条上限 与 剩余总量 中较小者（双保险，防谎报）
                room = min(MAX_ENTRY_BYTES, MAX_TOTAL_BYTES - actual_total)
                written = _stream_copy(src, spool, limit_bytes=room, what=f"{archive_name} 内 {info.filename}")
        except RuntimeError as exc:  # zipfile 对加密条目的标准异常
            spool.close()
            msg = str(exc)
            if any(marker in msg.lower() for marker in _ZIP_ENCRYPTED_MARKERS):
                _reject(f"{archive_name} 是加密压缩包，请解密后再上传（{info.filename} 需要密码）")
            _reject(f"{archive_name} 内 {info.filename} 读取失败（{msg}）")
            return []  # pragma: no cover
        except (zipfile.BadZipFile, OSError) as exc:
            spool.close()
            _reject(f"{archive_name} 内 {info.filename} 读取失败（{exc}）")
            return []  # pragma: no cover
        actual_total += written
        results.append(_make_uploaded(spool, safe, written, expanded_from=archive_name))
    if skipped:
        logger.info("压缩包 %s 跳过 %d 个不安全/噪声条目", archive_name, skipped)
    return results


def _reject_bsdtar_failure(archive_name: str, proc: subprocess.CompletedProcess[bytes]) -> None:
    """解压/列表子进程非零退出：识别加密特征或不支持格式后走统一拒绝。"""
    stderr = (proc.stderr or b"").decode("utf-8", errors="replace")
    lowered = stderr.lower()
    if any(m in lowered for m in ("password", "encrypted", "passphrase")):
        _reject(f"{archive_name} 是加密压缩包，请解密后再上传")
    _reject(f"{archive_name} 解压失败：{stderr.strip()[:200] or '未知错误（可能是不支持的分卷/加密格式）'}")


def _precheck_bsdtar_listing(binary: str, tpath: Path, archive_name: str) -> None:
    """解压前用 ``bsdtar -tvf`` 核对条目数/未压缩总量/单条大小（不落盘）。

    与 zip 分支同口径：先按 listing 声明值预检，超限直接拒绝，不给解压炸弹
    把临时目录写满的机会。解析规则：

    - ``-tvf --numeric-owner`` 每行格式为 ``<mode> <nlink> <uid> <gid> <size>
      <month> <day> <time> <name...>``；``split(None, 8)`` 把带空格的文件名
      保留在最后一个字段里；
    - ``LC_ALL=C`` 让 libarchive 把文件名里的控制字符转义，避免文件名含换行
      时一条记录被拆成多行；
    - 任何无法解析大小/字段不足 9 列的行走保守拒绝（fail-closed）；
    - 符号链接/硬链接在预检阶段即拒绝（解压后的检查保留作纵深）。
    """
    try:
        proc = subprocess.run(  # 二进制路径来自 which、参数固定，无 shell 注入面
            [binary, "-tvf", str(tpath), "--numeric-owner"],
            capture_output=True,
            timeout=_BSDTAR_TIMEOUT_SECONDS,
            check=False,
            env={**os.environ, "LC_ALL": "C", "LANG": "C"},
            preexec_fn=_bsdtar_preexec_fn(),
        )
    except subprocess.TimeoutExpired:
        _reject(f"{archive_name} 解压超时（>{_BSDTAR_TIMEOUT_SECONDS}s）")
        return
    if proc.returncode != 0:
        _reject_bsdtar_failure(archive_name, proc)
        return

    raw = proc.stdout or b""
    if len(raw) > _BSDTAR_LISTING_MAX_BYTES:
        _reject(f"{archive_name} 目录列表过大，疑似条目数超过上限（{MAX_ENTRIES}）")
        return
    entries = 0
    total = 0
    for raw_line in raw.decode("utf-8", errors="replace").splitlines():
        line = raw_line.rstrip("\r")
        if not line.strip():
            continue
        parts = line.split(None, 8)
        if len(parts) < 9:
            _reject(f"{archive_name} 目录列表无法解析，已拒绝解压")
            return
        mode = parts[0]
        try:
            size = int(parts[4])
        except ValueError:
            _reject(f"{archive_name} 目录列表无法解析（无法读取条目大小），已拒绝解压")
            return
        if size < 0:
            _reject(f"{archive_name} 目录列表无法解析（条目大小非法），已拒绝解压")
            return
        if mode[:1] == "d":
            continue  # 目录条不计入条目数（与 zip 分支 `not i.is_dir()` 同口径）
        entries += 1
        if entries > MAX_ENTRIES:
            _reject(f"{archive_name} 内文件数超过上限（{entries} > {MAX_ENTRIES}）")
        if mode[:1] in ("l", "h"):
            kind = "符号链接" if mode[:1] == "l" else "硬链接"
            _reject(f"{archive_name} 内包含{kind}（不允许），已拒绝解压")
        if mode[:1] not in ("-", "d"):
            # 设备/管道/套接字等特殊文件：正常 rar/7z 不会含，出现即按不支持拒绝
            _reject(f"{archive_name} 内包含特殊文件类型（{mode[:1]}），已拒绝解压")
        if size > MAX_ENTRY_BYTES:
            _reject(f"{archive_name} 内 {parts[8]} 超过单文件 {MAX_ENTRY_BYTES // (1024 * 1024)}MB 上限")
        total += size
        if total > MAX_TOTAL_BYTES:
            _reject(f"{archive_name} 展开后总量超过 {MAX_TOTAL_BYTES // (1024 * 1024)}MB 上限")


def _expand_with_bsdtar(tpath: Path, archive_name: str, tmp_dir: Path) -> list[_ExtractedFile]:
    """rar/7z 经 bsdtar（libarchive）解到临时目录后收集文件。"""
    # 只认 bsdtar（libarchive）：GNU tar 不支持 rar/7z，回退到它只会把「缺包」误报成「包坏了」
    binary = shutil.which("bsdtar")
    if binary is None:
        _reject(
            f"服务器未安装 bsdtar（libarchive-tools），无法解压 {Path(archive_name).suffix} 压缩包"
            "（zip 不受影响；Ubuntu/Debian: sudo apt-get install -y libarchive-tools）"
        )
        return []  # pragma: no cover

    _precheck_bsdtar_listing(binary, tpath, archive_name)
    extract_dir = tmp_dir / "out"
    extract_dir.mkdir()
    try:
        # B-INJ-13 纵深：`--no-same-permissions` 不把压缩包里的 mode 位（如 setuid）
        # 带到解压产物上；libarchive 默认不跟随符号链接，但仍会创建链接本身，
        # 所以解压后还要逐项检查符号/硬链接（见下）。
        proc = subprocess.run(  # 二进制路径来自 which、参数固定，无 shell 注入面
            [
                binary,
                "-xf",
                str(tpath),
                "-C",
                str(extract_dir),
                "--no-same-owner",
                "--no-same-permissions",
            ],
            capture_output=True,
            timeout=_BSDTAR_TIMEOUT_SECONDS,
            check=False,
            # POSIX 子进程资源限制兜底；Windows 无 resource 模块且 Popen 不接受非空 preexec_fn
            preexec_fn=_bsdtar_preexec_fn(),
        )
    except subprocess.TimeoutExpired:
        _reject(f"{archive_name} 解压超时（>{_BSDTAR_TIMEOUT_SECONDS}s）")
        return []  # pragma: no cover
    if proc.returncode != 0:
        _reject_bsdtar_failure(archive_name, proc)
        return []  # pragma: no cover

    root = extract_dir
    # B-INJ-13 纵深：先拒任何符号链接 / 硬链接（多余 nlink 的普通文件），不静默跳过——
    # 存在链接就意味着压缩包可能是恶意构造，直接拒整包更清楚。`os.walk(followlinks=False)`
    # 不进入链接指向的目录；硬链接在 rar/7z 里并不常见，出现即可疑。
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for name in (*dirnames, *filenames):
            entry = base / name
            if entry.is_symlink():
                _reject(f"{archive_name} 内包含符号链接（不允许），已拒绝解压")
            try:
                if entry.is_file() and entry.stat(follow_symlinks=False).st_nlink > 1:
                    _reject(f"{archive_name} 内包含硬链接（不允许），已拒绝解压")
            except OSError:
                continue
    # 只收普通文件（链接已在上一步拒掉；这里保留 not is_symlink 作纵深）
    files = sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink())
    if len(files) > MAX_ENTRIES:
        _reject(f"{archive_name} 内文件数超过上限（{len(files)} > {MAX_ENTRIES}）")
    total = sum(p.stat().st_size for p in files)
    if total > MAX_TOTAL_BYTES:
        _reject(f"{archive_name} 展开后总量超过 {MAX_TOTAL_BYTES // (1024 * 1024)}MB 上限")

    results: list[_ExtractedFile] = []
    for path in files:
        if path.stat().st_size > MAX_ENTRY_BYTES:
            _reject(f"{archive_name} 内 {path.name} 超过单文件 {MAX_ENTRY_BYTES // (1024 * 1024)}MB 上限")
        safe = _sanitize_entry_name(path.relative_to(root).as_posix())
        if safe is None:
            continue
        results.append(_make_uploaded(path.open("rb"), safe, path.stat().st_size, expanded_from=archive_name))
    return results


def expand_upload_files(files: list[Any]) -> list[Any]:
    """把上传文件列表中的压缩包展开为包内文件（非压缩包原样保留）。

    展开后的内层文件复用 :func:`upload_policy.validate_manual_upload_file` 的
    白名单与大小校验（与直传完全同口径）；嵌套压缩包按普通附件保留不递归。
    全部展开后一个文件都没有（空压缩包）由调用方判定报错。
    """
    expanded: list[Any] = []
    for uploaded in files:
        name = str(getattr(uploaded, "name", "") or "")
        if not is_archive_filename(name):
            expanded.append(uploaded)
            continue
        if is_multipart_filename(name):
            _reject(f"{name} 是分卷压缩包，请先在本地合并成完整压缩包再上传")
        with tempfile.TemporaryDirectory(prefix="fachuan-archive-") as tmp:
            tpath = _copy_upload_to_temp(uploaded, Path(tmp))
            if Path(name).suffix.lower() == ".zip":
                inner = _expand_zip(tpath, name)
            else:
                inner = _expand_with_bsdtar(tpath, name, Path(tmp))
        for item in inner:
            validate_manual_upload_file(item)
        expanded.extend(inner)
        logger.info(
            "压缩包 %s 展开：%d 个文件进入材料包（嵌套压缩包按附件保留）",
            name,
            len(inner),
        )
    return expanded
