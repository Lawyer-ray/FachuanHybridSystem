"""按文件头（魔数）判断「内容是不是它自称的类型」。

## 为什么需要它

上传校验原来看三样东西：扩展名、客户端声明的 `Content-Type`、以及
`mimetypes.guess_type(扩展名)` —— **三样全是「声明值」互相比对，一次都没读文件头**。
把任意内容改名成 `.pdf` 就能进库，再交给 PyMuPDF / Pillow / python-docx 去解析。

## 这个模块解决什么、不解决什么

**解决**：让「.zip 冒充 .pdf」这类**内容与扩展名不符**在落盘前被拒，并给出
「检测到的是 X」这种可执行的错误文案。这是**正确性**问题——错标文件会让下游解析器
拿到它没预期的格式。

**不解决**：防病毒。真正的木马/宏病毒在文件头层面与正常文件无法区分；恶意 PDF
本身就是合法 PDF。防「服务器被拿下」靠的是依赖及时打补丁 + 解析跑在受限子进程里，
不是这里。（2026-12-08 决策：本仓不装 ClamAV，只做魔数校验。）

## 判定口径：宁放行、不误杀

只有「**两边都认得，且不一致**」才拒。满足以下任一条一律放行：
- 扩展名不在表里（`.txt` / `.csv` / `.md` 等本来就没有魔数）；
- 文件头认不出来（冷门格式、带前导空白的文本…）。

反过来做（认不出就拒）会误杀大量正常上传，而收益只是「更严格」——
真正的坏文件在「两边都认得」这一档里已经被拦住了。
"""

from __future__ import annotations

from pathlib import PurePosixPath

#: 魔数 → 家族。顺序有意义：先试长的、特征更唯一的。
_SIGNATURES: tuple[tuple[str, tuple[bytes, ...]], ...] = (
    ("pdf", (b"%PDF-",)),
    ("png", (b"\x89PNG\r\n\x1a\n",)),
    ("jpeg", (b"\xff\xd8\xff",)),
    ("gif", (b"GIF87a", b"GIF89a")),
    ("tiff", (b"II*\x00", b"MM\x00*")),
    ("webp", (b"RIFF",)),  # 第 8-12 字节另判 "WEBP"
    ("bmp", (b"BM",)),
    ("ole2", (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)),
    ("zip", (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")),
)

#: 扩展名 → 家族（只列「有确定魔数」的；其余一律放行）
_EXT_FAMILY: dict[str, str] = {
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".jfif": "jpeg",
    ".gif": "gif",
    ".tif": "tiff",
    ".tiff": "tiff",
    ".webp": "webp",
    ".bmp": "bmp",
    # Office 现代格式与 zip 同为 PK 容器（docx/xlsx/pptx 本质是 zip）
    ".zip": "zip",
    ".docx": "zip",
    ".xlsx": "zip",
    ".pptx": "zip",
    ".odt": "zip",
    ".ods": "zip",
    ".odp": "zip",
    ".epub": "zip",
    # Office 旧格式与 msg 同为 OLE2 复合文档
    ".doc": "ole2",
    ".xls": "ole2",
    ".ppt": "ole2",
    ".msg": "ole2",
}

#: 互认的家族对：`.doc` 存成 `.docx`（或反过来）是常见的「扩展名写错但内容完好」，
#: 两者都是 Office 复合容器、Word/Excel 自己都靠内容嗅探打开。为这一对保留放行，
#: 避免把真实工作流误杀成「文件损坏」。（真要严格到这一档，先有真实误杀数据再说。）
_COMPATIBLE = (frozenset({"zip", "ole2"}),)

#: 上传附件扩展名白名单：收件箱两类上传（律师手动 / 客户链接）与合同/案件绑定文件夹
#: 上传共用同一口径（文档 / 图片 / 压缩包）。定义放在 core 而不是业务 app，是因为
#: `bound_folder_browse`（core）与 `upload_policy`（message_hub）都要用它，而 core
#: 不允许反向依赖业务 app（见 tests/ci/structure/test_core_no_business_deps.py）。
ATTACHMENT_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".txt",
        ".md",
        ".csv",
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".bmp",
        ".tiff",
        ".heic",
        ".zip",
        ".rar",
        ".7z",
    }
)

#: 读多少字节足够判定。webp 需要看到第 12 字节（RIFF....WEBP）。
HEAD_BYTES = 16

#: 错误文案里给用户看的类型名
FAMILY_LABELS: dict[str, str] = {
    "pdf": "PDF",
    "png": "PNG 图片",
    "jpeg": "JPEG 图片",
    "gif": "GIF 图片",
    "tiff": "TIFF 图片",
    "webp": "WebP 图片",
    "bmp": "BMP 图片",
    "ole2": "旧版 Office 文档（.doc/.xls/.ppt）或 .msg",
    "zip": "ZIP 容器（可能是 .docx/.xlsx/.pptx/.zip）",
}


def extension_of(filename: str) -> str:
    """取小写扩展名（含点）；无扩展名返回空串。"""
    return PurePosixPath((filename or "").replace("\\", "/")).suffix.lower()


def sniff_family(head: bytes) -> str | None:
    """按文件头判家族；认不出返回 None（= 无法判定，调用方应放行）。"""
    if not head:
        return None
    for family, magics in _SIGNATURES:
        for magic in magics:
            if not head.startswith(magic):
                continue
            if family == "webp":
                # RIFF 是通用容器前缀，必须再看 "WEBP" 才算 WebP
                return "webp" if head[8:12] == b"WEBP" else None
            return family
    return None


def expected_family(ext: str) -> str | None:
    """扩展名对应的家族；没有确定魔数的扩展名返回 None（= 不校验）。"""
    return _EXT_FAMILY.get((ext or "").lower())


def check_content_matches_extension(head: bytes, filename: str) -> tuple[bool, str]:
    """内容是否与扩展名相符。返回 ``(ok, detail)``；``ok=False`` 时 detail 说明原因。

    只有「扩展名认得 + 文件头认得 + 两者不同 + 不属于互认家族对」才返回 False。
    """
    ext = extension_of(filename)
    expected = expected_family(ext)
    if expected is None:
        return True, ""
    actual = sniff_family(head)
    if actual is None:
        return True, ""
    if actual == expected:
        return True, ""
    if frozenset({actual, expected}) in _COMPATIBLE:
        return True, ""
    return False, (
        f"文件内容与扩展名 {ext} 不符：检测到的是 {FAMILY_LABELS.get(actual, actual)}。"
        f"请改用与内容相符的扩展名（或把文件另存为 {ext}）。"
    )


__all__ = [
    "ATTACHMENT_ALLOWED_EXTENSIONS",
    "FAMILY_LABELS",
    "HEAD_BYTES",
    "check_content_matches_extension",
    "expected_family",
    "extension_of",
    "sniff_family",
]
