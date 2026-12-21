"""OA 立案提交结果判定的共享纯函数测试。"""

from __future__ import annotations

from apps.oa_filing.services.oa_scripts.jtn.filing.submit_result import extract_alert_message, is_submit_success_text


def test_extract_alert_message_supports_single_and_double_quotes() -> None:
    assert extract_alert_message("alert('错误一');") == "错误一"
    assert extract_alert_message('alert("错误二")') == "错误二"
    assert extract_alert_message("alert('请修正'案件'名称');") is None
    assert extract_alert_message("alert('提示含\"双引号\"');") == '提示含"双引号"'


def test_extract_alert_message_returns_none_without_alert() -> None:
    assert extract_alert_message("<html>nothing</html>") is None


def test_submit_success_real_oa_message() -> None:
    message = "案件已保存未提交，您可至【我的申请列表】中编辑后重新提交！"
    assert is_submit_success_text(message) is True
    # 保留旧文案兼容
    assert is_submit_success_text("案件保存未提交成功") is True
    assert is_submit_success_text("保存并提交成功") is True


def test_submit_failure_text_is_never_success() -> None:
    assert is_submit_success_text("保存失败") is False
    assert is_submit_success_text("案件已保存未提交失败") is False


def test_generic_success_only_allowed_for_dialog_messages() -> None:
    assert is_submit_success_text("操作成功") is False
    assert is_submit_success_text("操作成功", allow_generic_success=True) is True
    assert is_submit_success_text("操作失败，成功数 0", allow_generic_success=True) is False
