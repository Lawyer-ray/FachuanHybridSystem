"""结构守卫：CSP 强制下 legacy 落地页模板不得残留内联事件处理器 / 无 nonce 内联脚本。

背景
----
``DEFAULT_CSP_POLICY`` 的 ``script-src`` 不含 ``'unsafe-inline'``，且非 DEBUG 默认强制执行
（安全审计 B-INJ-16 follow-up）。浏览器对 ``onclick="..."`` 一类内联事件处理器一律按
``'unsafe-inline'`` 判定，加 nonce 也不放行；内联 ``<script>`` 必须带每请求 nonce
（``request.csp_nonce``，由 ``SecurityHeadersMiddleware`` 注入策略并替换占位符）。

旧落地页 ``/index/``（``backend/apiSystem/templates/index.html`` + ``index/_*.html``）在
强制前含 14 个 ``onclick=`` 与 2 段内联脚本，直接默认强制会把「播放演示 / 重置」按钮与
粒子背景、时间线动画全拦坏。本守卫把修复钉住：

1. legacy 模板里不得出现 ``on*=`` 内联事件处理器属性（HTML 注释里也别写带引号的示例）；
2. legacy 模板里每个 ``<script>`` 要么有 ``src``（外链/静态文件），要么必须带
   ``nonce="{{ request.csp_nonce }}"``。

Django admin（``/admin/``）走独立的 ``CONTENT_SECURITY_POLICY_ADMIN*``（默认空，不强制），
其模板不在本守卫范围内。
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[4]
_INDEX_TEMPLATES = _REPO / "backend" / "apiSystem" / "templates"

_INLINE_EVENT_HANDLER = re.compile(r"\son[a-z]+\s*=\s*[\"']")
_SCRIPT_TAG = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)


def _legacy_templates() -> list[Path]:
    templates = [_INDEX_TEMPLATES / "index.html", *_INDEX_TEMPLATES.joinpath("index").glob("*.html")]
    return sorted(p for p in templates if p.is_file())


def test_legacy_templates_exist() -> None:
    """模板被挪走/改名时守卫不能静默变空。"""
    templates = _legacy_templates()
    assert len(templates) >= 10, f"legacy 落地页模板清单异常：{[p.name for p in templates]}"
    assert _INDEX_TEMPLATES / "index.html" in templates


def test_no_inline_event_handler_attributes() -> None:
    """legacy 模板不得再出现 onclick/oninput/onload 等内联事件处理器。"""
    offenders: list[str] = []
    for path in _legacy_templates():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if _INLINE_EVENT_HANDLER.search(line):
                offenders.append(f"{path.relative_to(_REPO)}:{lineno}: {line.strip()[:120]}")
    assert offenders == [], "legacy 模板残留内联事件处理器（CSP script-src 强制会拦）：\n" + "\n".join(offenders)


def test_inline_scripts_carry_csp_nonce_or_src() -> None:
    """每个内联 <script> 必须带每请求 nonce；外链 <script src> 不受此限。"""
    offenders: list[str] = []
    for path in _legacy_templates():
        text = path.read_text(encoding="utf-8")
        for match in _SCRIPT_TAG.finditer(text):
            attrs = match.group(1)
            if re.search(r"\bsrc\s*=", attrs, re.IGNORECASE):
                continue
            if 'nonce="{{ request.csp_nonce }}"' in attrs:
                continue
            lineno = text[: match.start()].count("\n") + 1
            offenders.append(f"{path.relative_to(_REPO)}:{lineno}: <script{attrs}>")
    assert offenders == [], "内联 <script> 缺 nonce（CSP script-src 强制会拦）：\n" + "\n".join(offenders)


def test_legacy_landing_inline_scripts_are_nonce_protected() -> None:
    """_js.html 与 _gsxt_flow.html 的内联脚本确实是 nonce 形态（避免守卫空跑）。"""
    for rel in ("index/_js.html", "index/_gsxt_flow.html"):
        text = (_INDEX_TEMPLATES / rel).read_text(encoding="utf-8")
        assert '<script nonce="{{ request.csp_nonce }}">' in text, f"{rel} 缺少带 nonce 的内联脚本"
