"""当事人编辑页对象工具条：纯文字、统一胶囊样式与 POST 表单契约。"""

from __future__ import annotations

import re
from pathlib import Path

from apps.client.admin.client_admin import ClientAdmin

TEMPLATE = Path(__file__).resolve().parents[4] / "apps/client/templates/admin/client/change_form.html"
ADMIN_SOURCE = Path(__file__).resolve().parents[4] / "apps/client/admin/client_admin.py"

# 覆盖常见 emoji、Misc Symbols / Dingbats 区间与 U+FE0F 变体选择符
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]")


def _extract_object_tools_items(html: str) -> str:
    start = html.index("{% block object-tools-items %}")
    end = html.index("{% endblock %}", start)
    return html[start:end]


def _css_blocks_with(html: str, needle: str) -> list[str]:
    return [block for block in re.findall(r"[^{}]*\{[^{}]*\}", html, re.DOTALL) if needle in block]


def test_object_tools_items_have_no_emoji_and_keep_plain_text() -> None:
    block = _extract_object_tools_items(TEMPLATE.read_text(encoding="utf-8"))

    assert not EMOJI_RE.search(block)
    for label in ("身份证裁剪合并", "获取企业信用报告", "利冲检查"):
        assert label in block
    assert block.count('class="historylink"') == 3


def test_fetch_gsxt_report_entry_keeps_post_form_and_csrf_without_bare_inline_style() -> None:
    block = _extract_object_tools_items(TEMPLATE.read_text(encoding="utf-8"))
    idx = block.index("client_client_fetch_gsxt_report")
    form_start = block[:idx].rfind("<form")
    assert form_start >= 0
    form_block = block[form_start : block.index("</form>", idx)]
    assert 'method="post"' in form_block
    assert "{% csrf_token %}" in form_block

    button_start = form_block.index("<button")
    button_tag = form_block[button_start : form_block.index(">", button_start)]
    assert "background:none" not in button_tag.replace(" ", "").lower()


def test_object_tools_css_styles_links_and_buttons_as_same_capsule() -> None:
    html = TEMPLATE.read_text(encoding="utf-8")

    assert ".object-tools a" in html
    assert ".object-tools button" in html

    button_blocks = _css_blocks_with(html, ".object-tools button")
    assert button_blocks, "模板样式缺少 .object-tools button 规则"
    capsule_block = next(
        (
            block
            for block in button_blocks
            if "var(--object-tools-bg)" in block and "var(--object-tools-fg)" in block and "border-radius" in block
        ),
        None,
    )
    assert capsule_block is not None, "缺少链接与按钮共用的胶囊规则"
    assert ".object-tools a" in capsule_block
    for expected in (
        "var(--object-tools-bg)",
        "var(--object-tools-fg)",
        "padding: 3px 12px",
        "border-radius: 15px",
        "font-size: 0.6875rem",
        "font-weight: 400",
        "letter-spacing: 0.5px",
        "border: 0",
        "cursor: pointer",
        "text-decoration: none",
    ):
        assert expected in capsule_block

    assert any("var(--object-tools-hover-bg)" in block for block in button_blocks)


def test_change_form_conflict_modal_title_has_no_emoji() -> None:
    html = TEMPLATE.read_text(encoding="utf-8")
    match = re.search(r'<h2 id="client-conflict-title">(.*?)</h2>', html)
    assert match is not None
    title = match.group(1)
    assert "利益冲突检查" in title
    assert not EMOJI_RE.search(title)


def test_batch_conflict_action_and_inline_heading_have_no_emoji() -> None:
    description = getattr(ClientAdmin.batch_conflict_http_check, "short_description", "")
    assert description == "批量 HTTP 利冲预检（最多 20 名当事人）"
    assert not EMOJI_RE.search(description)

    source = ADMIN_SOURCE.read_text(encoding="utf-8")
    match = re.search(r'<h2 id="batch-conflict-title">(.*?)</h2>', source)
    assert match is not None
    heading = match.group(1)
    assert "批量利益冲突预检" in heading
    assert not EMOJI_RE.search(heading)
