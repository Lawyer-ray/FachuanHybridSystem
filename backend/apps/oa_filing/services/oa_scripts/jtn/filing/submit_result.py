"""OA 立案表单提交响应判定（HTTP 与 Playwright 共用）。"""

from __future__ import annotations

import re

# 2026-12-21 实测 OA 存草稿响应：
# <script language=javascript>alert('案件已保存未提交，您可至【我的申请列表】中编辑后重新提交！');
# location.href='../projflw/index.aspx?...';</script>
# 旧代码写的是「案件保存未提交」（少一个「已」字），与实际响应永远不匹配；
# 两种文案都收录，避免 OA 侧回退历史文案时再次失配。
_SUCCESS_MARKERS = (
    "案件已保存未提交",
    "案件保存未提交",
    "保存并提交成功",
)

# 只匹配真实 JS 调用 alert('...')；旧写法 r"alert\\('...'\\)" 把反斜杠当成了字面量，
# 永远匹配不到任何响应。
_ALERT_PATTERN = re.compile(r"""alert\(\s*(?:'([^']*)'|"([^"]*)")\s*\)""")


def extract_alert_message(response_text: str) -> str | None:
    """从 OA 的弹窗脚本响应中提取 alert('...') 文案；没有则返回 None。"""
    match = _ALERT_PATTERN.search(response_text)
    if not match:
        return None
    message = match.group(1) if match.group(1) is not None else match.group(2)
    return message.strip()


def is_submit_success_text(text: str, *, allow_generic_success: bool = False) -> bool:
    """判断保存结果文案是否为成功。

    ``allow_generic_success`` 仅供 Playwright 的 dialog 文案使用：那里拿到的是
    单独一句提示文本，旧逻辑允许「含成功且不含失败」；HTTP 响应是整页 HTML，
    不能拿泛化的「成功」判，否则页面里偶发出现该词就会误判。
    """
    if "失败" in text:
        return False
    if any(marker in text for marker in _SUCCESS_MARKERS):
        return True
    return allow_generic_success and "成功" in text
