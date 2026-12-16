"""一张网申请担保流程（到 gFive 预览页，不提交）。"""

from __future__ import annotations

import contextlib
import logging
from typing import Any

from playwright.sync_api import Page

from .base_mixin import GuaranteeBaseMixin, _random_wait
from .data_mixin import GuaranteeDataMixin
from .dialog_mixin import GuaranteeDialogMixin
from .form_filling_mixin import GuaranteeFormFillingMixin
from .upload_mixin import GuaranteeUploadMixin

logger = logging.getLogger("apps.automation")


class CourtZxfwGuaranteeService(  # pragma: no cover
    GuaranteeDataMixin,
    GuaranteeBaseMixin,
    GuaranteeFormFillingMixin,
    GuaranteeDialogMixin,
    GuaranteeUploadMixin,
):
    """一张网申请担保流程（到 gFive 预览页，不提交）。"""

    GUARANTEE_URL = "https://zxfw.court.gov.cn/yzwbqww/index.html#/CreateGuarantee/applyGuaranteeInformation/gOne"
    MAX_SLOW_WAIT_MS = 180000
    DEFAULT_POLL_MS = 1200

    def __init__(self, page: Page, *, save_debug: bool = False) -> None:  # pragma: no cover
        self.page = page
        self.save_debug = save_debug
        self._api_error_log: list[dict[str, Any]] = []
        self._response_listener_attached = False

        def _on_response(response: Any) -> None:  # pragma: no cover
            url = response.url
            if "baoquan" not in url and "ssbq" not in url:
                return
            if response.status >= 400:
                try:
                    body = response.text()[:500]
                except Exception:
                    body = "<无法读取>"
                self._api_error_log.append({"url": url, "status": response.status, "body": body})
                # 只保留最近 10 条（与返回切片一致），避免长会话内存无界增长
                del self._api_error_log[:-10]
                logger.info("gTwo API error: %s status=%s body=%s", url, response.status, body[:500])

        self._on_response = _on_response

    def _attach_response_listener(self) -> None:  # pragma: no cover
        if self._response_listener_attached:
            return
        self.page.on("response", self._on_response)
        self._response_listener_attached = True

    def _detach_response_listener(self) -> None:  # pragma: no cover
        if not self._response_listener_attached:
            return
        remove = getattr(self.page, "remove_listener", None)
        if callable(remove):
            with contextlib.suppress(KeyError, ValueError):
                remove("response", self._on_response)
        self._response_listener_attached = False

    def apply_guarantee(self, case_data: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover
        self._attach_response_listener()
        try:
            return self._apply_guarantee(case_data)
        finally:
            self._detach_response_listener()

    def _apply_guarantee(self, case_data: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover
        self.page.goto(self.GUARANTEE_URL, timeout=60000, wait_until="domcontentloaded")
        _random_wait(4, 6)
        raw_paths = case_data.get("material_paths") or []
        self._material_items: list[dict[str, str]] = []
        for item in raw_paths:
            if isinstance(item, dict):
                p = str(item.get("path") or "")
                if p:
                    self._material_items.append(
                        {
                            "path": p,
                            "type_name": str(item.get("type_name") or ""),
                            "original_name": str(item.get("original_name") or ""),
                        }
                    )
            else:
                p = str(item)
                if p:
                    self._material_items.append({"path": p, "type_name": "", "original_name": ""})

        insurance_company_name = str(case_data.get("insurance_company_name") or "").strip()
        consultant_code = str(case_data.get("consultant_code") or "").strip()
        if not consultant_code and "阳光财产保险股份有限公司" in insurance_company_name:
            consultant_code = "08740007"

        preserve_category_text = str(case_data.get("preserve_category") or "诉前保全").strip() or "诉前保全"
        done: dict[str, Any] = {
            "court": self._choose_court(str(case_data.get("court_name") or "")),
            "preserve_type": self._click_radio_in_form_item(["保全类型"], "财产保全")
            or self._click_radio_by_text("财产保全"),
            "preserve_category": self._click_radio_in_form_item(["保全类别"], preserve_category_text)
            or self._click_radio_by_text(preserve_category_text),
            "case_number": self._fill_case_number(case_data),
            "cause": self._fill_case_cause(
                str(case_data.get("cause_of_action") or ""),
                [str(item) for item in (case_data.get("cause_candidates") or [])],
            ),
            "insurance": self._choose_insurance(insurance_company_name),
            "consultant_code": self._fill_consultant_code(consultant_code),
            "amount": self._fill_amount(case_data.get("preserve_amount")),
            "identity": self._click_radio_in_form_item(["提交人身份"], "律师") or self._click_radio_by_text("律师"),
        }

        failed_steps = self._collect_failed_steps(done, case_data=case_data, consultant_code=consultant_code)
        if failed_steps:
            final_url = self.page.url
            final_errors = self._get_visible_form_errors()
            logger.warning("担保流程字段填写未完成，停止提交: failed_steps=%s", failed_steps)
            return {
                "success": False,
                "message": f"担保流程字段填写未完成，未提交申请：{'、'.join(failed_steps)}",
                "url": final_url,
                "stage": "gOne",
                "filled": done,
                "apply_clicked": None,
                "g_two_result": None,
                "upload_result": None,
                "final_errors": final_errors,
                "api_error_log": self._api_error_log[-10:] if self._api_error_log else [],
            }

        apply_btn = self._submit_apply_and_wait_g_two()
        _random_wait(0.8, 1.2)

        g_two_result: dict[str, Any] | None = None
        if "gTwo" in self.page.url:
            g_two_result = self._complete_g_two(case_data)

        upload_result: dict[str, Any] | None = None
        if "gThree" in self.page.url:
            upload_result = self._complete_g_three(case_data)

        self._advance_to_g_five()

        final_url = self.page.url
        success = "gFive" in final_url
        final_errors = self._get_visible_form_errors() if not success else []
        message = "担保流程执行完成（已到预览页，未提交）"
        if not success:
            message = "担保流程已执行，未到 gFive，请人工确认页面"
            if final_errors:
                message = f"{message}；当前错误：{'；'.join(final_errors[:3])}"

        return {
            "success": success,
            "message": message,
            "url": final_url,
            "stage": "gFive" if success else "unknown",
            "filled": done,
            "apply_clicked": apply_btn,
            "g_two_result": g_two_result,
            "upload_result": upload_result,
            "final_errors": final_errors,
            "api_error_log": self._api_error_log[-10:] if self._api_error_log else [],
        }

    def _collect_failed_steps(
        self, done: dict[str, Any], *, case_data: dict[str, Any], consultant_code: str
    ) -> list[str]:  # pragma: no cover
        """把各步填写结果转成失败步骤名；可选字段为空时不算失败。"""
        failed: list[str] = []
        for name, value in done.items():
            if name == "case_number" and isinstance(value, dict):
                has_case_number = bool(str(case_data.get("case_number") or "").strip())
                if has_case_number and not any(value.values()):
                    failed.append(name)
                continue
            if name == "consultant_code" and not consultant_code:
                continue
            if not value:
                failed.append(name)
        return failed

    def _advance_to_g_five(self) -> bool:  # pragma: no cover
        stash_clicked = False
        for _ in range(8):
            if "gFive" in self.page.url:
                return True

            errors = self._get_visible_form_errors()
            if "gThree" in self.page.url:
                if any("身份证明材料" in err for err in errors):
                    self._retry_identity_material_upload_in_g_three()
                    _random_wait(1.4, 2.0)
                if any("请上传证据材料" in err or "证据" in err for err in errors):
                    self._retry_evidence_material_upload_in_g_three()
                    _random_wait(1.4, 2.0)
                errors = self._get_visible_form_errors()

            blocking_errors = [err for err in errors if "成功" not in err]
            if blocking_errors:
                logger.warning("gOne→gFive 页面存在未解决错误，停止推进: %s", blocking_errors[:3])
                return False

            candidates = ["下一步", "保存并下一步"]
            if not stash_clicked:
                candidates.append("暂存")
            clicked = self._click_first_enabled_button(candidates)
            if not clicked:
                logger.warning("gOne→gFive 未找到可点击的下一步/暂存按钮，停止推进")
                return False
            if clicked == "暂存":
                stash_clicked = True
            _random_wait(1.2, 1.8)
        return "gFive" in self.page.url

    def _submit_apply_and_wait_g_two(self, retries: int = 4) -> str | None:  # pragma: no cover
        for _ in range(retries):
            clicked = self._click_first_enabled_button(["申请担保", "下一步", "保存并下一步"])
            if not clicked:
                _random_wait(0.6, 0.9)
                continue

            for _ in range(10):
                if "gTwo" in self.page.url:
                    return clicked
                _random_wait(0.25, 0.45)

            # 申请担保点击可能弹出确认框：只点一次确认并继续等跳转，
            # 绝不在未确认未提交时重复点击「申请担保」（慢跳转重复创建申请）。
            self._click_first_enabled_button(["确定", "知道了", "我知道了", "继续"])
            self._close_popovers()
            for _ in range(10):
                if "gTwo" in self.page.url:
                    return clicked
                _random_wait(0.25, 0.45)
            logger.warning("点击「%s」后未进入 gTwo，停止重试以避免重复提交", clicked)
            return None

        return None
