"""结构守卫：前端动态注入的第三方脚本必须带 SRI + CORS，且 SPA 入口有 CSP 兜底（安全审计 215-fe-auth-1）。

背景
----
``frontend/src/features/auth/components/SocialQrPanel.tsx`` 的 ``loadFeishuQrSdk()``
从第三方 CDN（``lf-package-cn.feishucdn.com``）动态注入 ``<script>`` 执行飞书扫码 SDK。
该脚本能直读 ``localStorage`` 里的 ``access_token`` / ``refresh_token``：一旦 CDN / DNS /
TLS 被投毒，没有 SRI 时浏览器会照常执行被篡改的 JS。同源 SPA 入口由 nginx 静态直出、
不经过 Django ``SecurityHeadersMiddleware``，所以前端侧也没有 CSP ``script-src`` 兜底。

本守卫钉住两件事（缺任一条都会静默回退）：

1. **注入的第三方 script 必须带 integrity(SRI) + crossOrigin=anonymous**：
   - ``FEISHU_QR_SDK_URL`` 必须把版本号钉在文件名里（``...-1.0.3.js``），
     ``FEISHU_QR_SDK_SRI`` 必须是 ``sha384-...`` 形态；
   - ``SocialQrPanel.tsx`` 必须在 append 之前对 script 同时设置 ``integrity`` 与
     ``crossOrigin = 'anonymous'``（CDN 返回 ``access-control-allow-origin: *``，
     ``use-credentials`` 会加载失败）；
   - ``frontend/src`` 里其它 ``document.createElement('script')`` 若把**硬编码的外链 URL**
     当 src，同样必须带 integrity 与 crossOrigin。当前唯一另一处 ``onlyoffice/load-api-js.ts``
     的 ``docserver_url`` 来自系统配置（运行时才知道、无法预埋 SRI），在显式豁免表里登记。
2. **SPA 入口 CSP（nginx 模板 + README 说明）**：
   - ``scripts/ops/nginx/fachuan.conf.example`` 的 SPA ``location = /index.html`` 块内带
     ``Content-Security-Policy``，其中 ``script-src`` 含飞书 CDN 放行源、
     ``'wasm-unsafe-eval'``（pdf.js 6.x WASM 解码必需）与**与 ``frontend/index.html``
     内联主题脚本逐字节一致的 sha256 哈希**——三者任一缺失都会静默坏功能；
     且 ``script-src`` 不得放 ``'unsafe-inline'``；
   - ``frame-src`` 放行飞书二维码 iframe 的 ``https://passport.feishu.cn``；
   - ``frontend/README.md`` 的部署说明写明外部网关需照抄该 CSP（防网关层漏配）。
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
AUTH_COMPONENT = REPO_ROOT / "frontend" / "src" / "features" / "auth" / "components" / "SocialQrPanel.tsx"
AUTH_CONSTANTS = REPO_ROOT / "frontend" / "src" / "features" / "auth" / "constants.ts"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"
FRONTEND_INDEX = REPO_ROOT / "frontend" / "index.html"
FRONTEND_README = REPO_ROOT / "frontend" / "README.md"
NGINX_CONF = REPO_ROOT / "scripts" / "ops" / "nginx" / "fachuan.conf.example"

#: 允许「动态注入 script 但无 SRI」的显式豁免（路径相对 ``frontend/src``，附理由）。
#: 只登记无法预埋 SRI 的运行时配置源；新增第三方硬编码 CDN 脚本不得往这里加。
SRI_UNPINNABLE_EXEMPT = {
    "components/shared/onlyoffice/load-api-js.ts": (
        "docserver_url 来自后端系统配置（ONLYOFFICE_DOCSERVER_URL），URL 运行时才知道，"
        "无法把哈希写进源码；它加载的是 OnlyOffice Document Server 自己的 api.js"
    ),
}

_SCRIPT_CREATE_RE = re.compile(r"document\.createElement\(\s*['\"]script['\"]\s*\)")
_SCRIPT_SRC_ASSIGN_RE = re.compile(r"\.src\s*=\s*([^\n;]+)")
_EXTERNAL_URL_RE = re.compile(r"https?://[^\s'\"`)]+")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _non_test_frontend_files() -> list[Path]:
    files: list[Path] = []
    for path in sorted(FRONTEND_SRC.rglob("*")):
        if path.suffix not in {".ts", ".tsx"}:
            continue
        name = path.name
        if ".test." in name or ".spec." in name or "__tests__" in path.parts:
            continue
        files.append(path)
    return files


def _inline_theme_script_sha256() -> str:
    """``frontend/index.html`` 内联主题脚本的 sha256（与浏览器 CSP 校验同源：脚本正文逐字节）。"""
    html = _read(FRONTEND_INDEX)
    match = re.search(r"<script>(.*?)</script>", html, re.DOTALL)
    assert match, "frontend/index.html 找不到内联主题 <script>（CSP hash 依赖它）"
    digest = hashlib.sha256(match.group(1).encode("utf-8")).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")


def _csp_line() -> str:
    """nginx 模板里唯一的 Content-Security-Policy 指令行（去注释前缀后）。"""
    lines = [line for line in _read(NGINX_CONF).splitlines() if "add_header Content-Security-Policy" in line]
    assert len(lines) == 1, f"nginx 模板应恰有 1 条 CSP add_header，实际 {len(lines)} 条"
    return lines[0]


def _csp_directive(line: str, directive: str) -> str:
    """从 CSP 指令行里取某条 directive 的取值（到分号为止）。"""
    match = re.search(rf"{re.escape(directive)}\s+([^;\"]+)", line)
    assert match, f"CSP 缺少 {directive} 指令：{line}"
    return match.group(1).strip()


# ── 1. 飞书扫码 SDK：固定版本 + SRI + crossOrigin ────────────────────────────


def test_feishu_sdk_url_is_version_pinned() -> None:
    """SDK URL 必须把版本号钉死在文件名里（不能是 latest / 无版本路径）。"""
    text = _read(AUTH_CONSTANTS)
    match = re.search(r"FEISHU_QR_SDK_URL\s*=\s*\n?\s*['\"]([^'\"]+)['\"]", text)
    assert match, "constants.ts 找不到 FEISHU_QR_SDK_URL"
    url = match.group(1)
    assert url.startswith("https://lf-package-cn.feishucdn.com/"), url
    assert re.search(r"LarkSSOSDKWebQRCode-\d+\.\d+\.\d+\.js$", url), f"SDK URL 必须钉死版本号：{url}"


def test_feishu_sdk_sri_constant_is_sha384() -> None:
    """FEISHU_QR_SDK_SRI 必须是核对过的 sha384 摘要（实测 1.0.3 文件哈希）且与 URL 成对存在。"""
    text = _read(AUTH_CONSTANTS)
    match = re.search(r"FEISHU_QR_SDK_SRI\s*=\s*\n?\s*['\"]([^'\"]+)['\"]", text)
    assert match, "constants.ts 找不到 FEISHU_QR_SDK_SRI"
    sri = match.group(1)
    assert re.fullmatch(r"sha384-[A-Za-z0-9+/]{64}", sri), f"SRI 期望 sha384-<64 base64>：{sri}"


def test_social_qr_panel_sets_integrity_and_crossorigin_before_append() -> None:
    """SocialQrPanel 注入 script 时必须设置 integrity + crossOrigin='anonymous' 且先于 appendChild。"""
    text = _read(AUTH_COMPONENT)
    assert "script.integrity = FEISHU_QR_SDK_SRI" in text, "SocialQrPanel 未把 SRI 常量赋给 script.integrity"
    assert "script.crossOrigin = 'anonymous'" in text, "SocialQrPanel 未设 script.crossOrigin = 'anonymous'"

    integrity_pos = text.index("script.integrity = FEISHU_QR_SDK_SRI")
    crossorigin_pos = text.index("script.crossOrigin = 'anonymous'")
    append_pos = text.index("document.head.appendChild(script)")
    assert integrity_pos < append_pos and crossorigin_pos < append_pos, (
        "integrity/crossOrigin 必须在 appendChild 之前设置"
    )


def test_every_dynamic_script_with_hardcoded_external_url_has_sri() -> None:
    """frontend/src 所有 ``createElement('script')``：硬编码外链 src 必须同时带 integrity 与 crossOrigin。

    这是对整类回归的守卫——以后再加第三方 CDN 脚本时不会漏 SRI。
    """
    offenders: list[str] = []
    for path in _non_test_frontend_files():
        text = _read(path)
        if not _SCRIPT_CREATE_RE.search(text):
            continue
        rel = path.relative_to(FRONTEND_SRC).as_posix()
        if rel in SRI_UNPINNABLE_EXEMPT:
            continue
        src_assigns = _SCRIPT_SRC_ASSIGN_RE.findall(text)
        has_external = any(
            _EXTERNAL_URL_RE.search(expr) or re.search(r"\bFEISHU_QR_SDK_URL\b", expr) for expr in src_assigns
        )
        if not has_external:
            continue
        if "integrity" not in text or "crossOrigin" not in text:
            offenders.append(f"frontend/src/{rel}")

    assert offenders == [], (
        "动态注入的外链 script 缺 integrity/crossOrigin（会绕过 SRI 校验）；"
        "请设置 SRI 并把无法预埋 SRI 的运行时配置源登记进 SRI_UNPINNABLE_EXEMPT：\n" + "\n".join(offenders)
    )


def test_sri_exemptions_are_real_and_still_dynamic() -> None:
    """豁免表里的文件必须真实存在且确实创建 script（避免死条目掩盖回归）。"""
    for rel, reason in SRI_UNPINNABLE_EXEMPT.items():
        assert reason.strip(), f"{rel} 豁免理由不能为空"
        path = FRONTEND_SRC / rel
        assert path.is_file(), f"豁免条目指向不存在的文件：{rel}"
        assert _SCRIPT_CREATE_RE.search(_read(path)), f"{rel} 已不再创建 script，请从豁免表删除"


# ── 2. SPA 入口 CSP（nginx 模板 + README 部署说明）───────────────────────────


def test_nginx_spa_entry_has_csp_header() -> None:
    """nginx 模板 SPA 托管示例的 ``location = /index.html`` 块内必须带 CSP 头。"""
    text = _read(NGINX_CONF)
    # SPA 块整体是注释态示例：逐行去掉前导 '# ' 后按 location 解析
    uncommented = "\n".join(re.sub(r"^\s*#\s?", "", line) for line in text.splitlines())
    match = re.search(r"location\s*=\s*/index\.html\s*\{", uncommented)
    assert match, "nginx 模板找不到 SPA 的 location = /index.html 块"
    start = match.end() - 1
    depth = 0
    end = start
    for idx in range(start, len(uncommented)):
        ch = uncommented[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = idx
                break
    body = uncommented[start : end + 1]
    assert "add_header Content-Security-Policy" in body, "SPA 入口 location = /index.html 未带 CSP add_header"


def test_csp_script_src_allows_feishu_cdn_hash_and_wasm() -> None:
    """CSP script-src：放行飞书 CDN + 与 index.html 一致的 sha256 + 'wasm-unsafe-eval'，且无 'unsafe-inline'。"""
    line = _csp_line()
    script_src = _csp_directive(line, "script-src")
    assert "https://lf-package-cn.feishucdn.com" in script_src, "CSP script-src 漏放行飞书扫码 SDK CDN"
    assert "'wasm-unsafe-eval'" in script_src, (
        "CSP script-src 缺 'wasm-unsafe-eval'：pdf.js 6.x WASM 解码会被拦（扫描件静默缺字）"
    )
    assert "'unsafe-inline'" not in script_src, "CSP script-src 不得放 'unsafe-inline'（请用 hash/nonce）"

    expected_hash = _inline_theme_script_sha256()
    assert expected_hash in script_src, (
        f"CSP script-src 里的内联主题脚本哈希已漂移：应为 {expected_hash}；"
        "改 frontend/index.html 内联脚本后必须同步重算哈希"
    )


def test_csp_frame_src_allows_feishu_passport() -> None:
    """CSP frame-src 必须放行飞书二维码 iframe 的 origin（缺了二维码空白）。"""
    line = _csp_line()
    frame_src = _csp_directive(line, "frame-src")
    assert "https://passport.feishu.cn" in frame_src, (
        "CSP frame-src 漏放行 https://passport.feishu.cn（飞书二维码 iframe）"
    )
    assert "'self'" in frame_src, "CSP frame-src 需含 'self'（同源 /media PDF 预览 iframe）"


def test_csp_keeps_object_base_frame_ancestors_locked() -> None:
    """CSP 基线指令不丢失：object-src 'none' / base-uri 'self' / frame-ancestors 'none'。"""
    line = _csp_line()
    assert _csp_directive(line, "object-src") == "'none'"
    assert _csp_directive(line, "base-uri") == "'self'"
    assert _csp_directive(line, "frame-ancestors") == "'none'"
    img_src = _csp_directive(line, "img-src")
    assert "data:" in img_src and "blob:" in img_src, "img-src 需含 data:（OA 扫码）与 blob:（图片预览 object URL）"
    assert "frame-src 'self'" in line


def test_frontend_readme_documents_spa_csp_for_external_gateways() -> None:
    """frontend/README.md 部署说明必须写明外部网关直出 dist 时要照抄的 CSP 与关键取舍。"""
    text = _read(FRONTEND_README)
    assert "Content-Security-Policy" in text, "frontend/README.md 未写 SPA 入口 CSP 部署说明"
    assert "lf-package-cn.feishucdn.com" in text
    assert "wasm-unsafe-eval" in text
    assert "passport.feishu.cn" in text
    assert "sha256-" in text
