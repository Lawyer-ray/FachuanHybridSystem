"""
湖北电子送达平台 (dzsd.hbfy.gov.cn) 文书下载爬虫

支持两种链路：
1) 免账号短信链接: /hb/msg=...
2) 账号密码入口: /sfsddz（HTTP 优先）
"""

from __future__ import annotations

import base64
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from apps.core.services.browser import BrowserInstallError, browser_binary_available

from ._http import court_client
from .base_court_scraper import as_sync_page
from .daolv_sifa_songda_scraper import DaolvSifaSongdaScraper
from .errors import CourtDocumentDownloadError

logger = logging.getLogger("apps.automation")


class HbfyCourtScraper(DaolvSifaSongdaScraper):  # pragma: no cover
    """湖北电子送达爬虫"""

    # 账号模式（/sfsddz）与免账号 HTTP 分支全程只用 httpx（验证码走 OCR + 前端哈希，
    # 纯 HTTP 即可复现），不需要在任务开始前预建浏览器；只有免账号 HTTP 分支
    # 拿不到文书、降级 Playwright 时才按需懒建（见 _ensure_browser_context）。
    requires_browser = False

    # ── 道律平台域名配置 ────────────────────────────────────────
    _DOMAIN = "dzsd.hbfy.gov.cn"
    _LOGIN_PAGE_URL = "http://dzsd.hbfy.gov.cn/sfsddz"
    _CAPTCHA_IMAGE_URL = "http://dzsd.hbfy.gov.cn:80/deli/images/yanz.png"
    _CAPTCHA_CHECK_URL = "http://dzsd.hbfy.gov.cn:80/deli/deli-login!checkyzmAjaxp.action"
    _LOGIN_URL = "http://dzsd.hbfy.gov.cn:80/deli/easy-login!dologinAjax.action"
    _MAIN_URL = "http://dzsd.hbfy.gov.cn:80/deli/login!main.action"
    _LIST_URLS = (
        "http://dzsd.hbfy.gov.cn:80/deli/TdeliPubRecord/tdelipubrecord!todoList.action",
        "http://dzsd.hbfy.gov.cn:80/deli/TdeliPubRecord/tdelipubrecord!doneList.action",
        "http://dzsd.hbfy.gov.cn:80/deli/TdeliPubRecord/tdelipubrecord!expiredList.action",
    )
    _PASSWORD_PATTERN = re.compile(r"默认密码[：:]\s*([0-9A-Za-z]+)")
    _PLATFORM_LABEL = "湖北"

    # ── 湖北免账号模式专属常量 ──────────────────────────────────
    _PUBLIC_FIND_SMS_INFO_URL = "http://dzsd.hbfy.gov.cn/delimobile/tDeliSms/findSmsInfo"
    _PUBLIC_CAPTCHA_URL = "http://dzsd.hbfy.gov.cn/delimobile/loginCaptcha"

    def run(self) -> dict[str, Any]:  # pragma: no cover
        url = self.task.url
        if "dzsd.hbfy.gov.cn/sfsddz" in url:
            return self._run_account_mode(source_domain="dzsd.hbfy.gov.cn")
        if "dzsd.hbfy.gov.cn/hb/msg=" in url:
            return self._run_public_mode_http_first()
        raise ValueError(f"不支持的湖北送达链接: {url}")

    # ── 免账号短信模式（湖北特有）─────────────────────────────────

    def _run_public_mode_http_first(self) -> dict[str, Any]:  # pragma: no cover
        logger.info("开始处理湖北免账号链接(HTTP优先): %s", self.task.url)
        download_dir = self._prepare_download_dir()
        msg = self._extract_public_msg_code(self.task.url)

        if not msg:
            raise ValueError("湖北免账号链接缺少 msg 参数")

        # follow_redirects=True 对齐 requests.Session 默认行为（httpx 默认不跟）
        # court_client 不做兜底关闭，必须 with 住：返回/抛异常都要确定性释放连接池
        with court_client(follow_redirects=True) as session:
            files = self._download_public_documents_http_first(session, msg, download_dir)

        if files:
            return {
                "source": "dzsd.hbfy.gov.cn",
                "mode": "public_http",
                "files": files,
                "downloaded_count": len(files),
                "failed_count": 0,
                "message": f"湖北免账号模式下载成功: {len(files)} 份",
            }

        logger.warning("湖北免账号HTTP链路未下载到文书，降级Playwright重试")
        return self._run_public_mode_playwright(http_failure_reason="HTTP 分支未下载到任何文书")

    def _download_public_documents_http_first(
        self, session: httpx.Client, msg: str, download_dir: Path
    ) -> list[str]:  # pragma: no cover
        """在调用方已打开的会话上取短信详情并下载文书（会话生命周期由调用方的 with 管）。"""
        session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                ),
                "Referer": "http://dzsd.hbfy.gov.cn/deli-mobile-ui/",
            }
        )

        sms_info = self._find_public_sms_info(session, msg)
        if self._public_need_captcha(sms_info) or not self._public_has_downloadable_docs(sms_info):
            sms_info = self._find_public_sms_info_with_captcha(session, msg)

        return self._download_public_documents(session, sms_info, download_dir)

    def _extract_public_msg_code(self, url: str) -> str:
        match = re.search(r"/hb/msg=([A-Za-z0-9]+)", url)
        if not match:
            return ""
        return match.group(1)

    def _find_public_sms_info(
        self, session: httpx.Client, msg: str, code: str = "", uuid: str = ""
    ) -> dict[str, Any]:  # pragma: no cover
        payload: dict[str, str] = {"msg": msg}
        if code:
            payload["code"] = code
        if uuid:
            payload["uuid"] = uuid

        resp = session.post(
            self._PUBLIC_FIND_SMS_INFO_URL,
            params={"t": str(int(time.time() * 1000))},
            json=payload,
            timeout=20,
        )
        if resp.status_code != 200:
            raise ValueError(f"湖北免账号查询失败: HTTP {resp.status_code}")

        body = resp.json()
        if not isinstance(body, dict):
            return {}
        data = body.get("data")
        if not isinstance(data, dict):
            return {}
        return data

    def _public_need_captcha(self, sms_info: dict[str, Any]) -> bool:
        return str(sms_info.get("isNeedCaptcha") or "N").upper() == "Y"

    def _public_doc_list(self, sms_info: dict[str, Any]) -> list[dict[str, Any]]:
        raw_doc_list = sms_info.get("docList")
        if isinstance(raw_doc_list, dict):
            return [raw_doc_list]
        if isinstance(raw_doc_list, list):
            return [item for item in raw_doc_list if isinstance(item, dict)]
        return []

    def _public_has_downloadable_docs(self, sms_info: dict[str, Any]) -> bool:
        for item in self._public_doc_list(sms_info):
            download_path = str(item.get("downloadPath") or "").strip()
            if download_path:
                return True
        return False

    def _get_public_captcha(self, session: httpx.Client) -> tuple[str, bytes] | None:
        resp = session.post(
            self._PUBLIC_CAPTCHA_URL,
            params={"t": str(int(time.time() * 1000))},
            timeout=20,
        )
        if resp.status_code != 200:
            return None

        body = resp.json()
        if not isinstance(body, dict):
            return None
        data = body.get("data")
        if not isinstance(data, dict):
            return None

        uuid = str(data.get("uuid") or "").strip()
        img_base64 = str(data.get("img") or "").strip()
        if not uuid or not img_base64:
            return None

        if "," in img_base64:
            img_base64 = img_base64.split(",", 1)[1]

        try:
            return uuid, base64.b64decode(img_base64)
        except Exception:
            logger.debug("解析公开验证码图片失败（已忽略）", exc_info=True)
            return None

    def _find_public_sms_info_with_captcha(self, session: httpx.Client, msg: str) -> dict[str, Any]:
        last_sms_info: dict[str, Any] = {}

        for _ in range(12):
            captcha_data = self._get_public_captcha(session)
            if not captcha_data:
                continue

            uuid, image_bytes = captcha_data
            recognizer = self.captcha_recognizer
            if recognizer is None:  # 无私有 plugins 环境下识别能力不可用
                continue
            recognized = recognizer.recognize(image_bytes)
            code = re.sub(r"[^0-9A-Za-z]", "", recognized or "")
            if not code:
                continue

            sms_info = self._find_public_sms_info(session, msg, code=code, uuid=uuid)
            if sms_info:
                last_sms_info = sms_info
            if self._public_has_downloadable_docs(sms_info):
                return sms_info

        if self._public_has_downloadable_docs(last_sms_info):
            return last_sms_info

        raise ValueError("湖北免账号验证码校验后仍未获取到可下载文书")

    def _download_public_documents(  # pragma: no cover
        self, session: httpx.Client, sms_info: dict[str, Any], download_dir: Path
    ) -> list[str]:
        files: list[str] = []

        for item in self._public_doc_list(sms_info):
            download_path = str(item.get("downloadPath") or "").strip()
            if not download_path:
                continue

            if download_path.startswith("http://") or download_path.startswith("https://"):
                full_url = download_path
            else:
                normalized = download_path if download_path.startswith("/") else f"/{download_path}"
                full_url = f"http://dzsd.hbfy.gov.cn/delimobile{normalized}"

            file_resp = session.get(full_url, timeout=30)
            if file_resp.status_code != 200 or not file_resp.content:
                continue

            doc_name = str(item.get("docName") or "湖北送达文书").strip() or "湖北送达文书"
            pdf_path = str(item.get("pdfPath") or "").strip()
            suffix = Path(pdf_path).suffix if pdf_path else ""
            filename = self._safe_filename(f"{doc_name}{suffix or '.pdf'}")
            rel_path = f"{download_dir.relative_to(settings.MEDIA_ROOT).as_posix()}/{filename}"
            saved_name = default_storage.save(rel_path, ContentFile(file_resp.content))
            abs_path = Path(settings.MEDIA_ROOT) / saved_name
            files.append(str(abs_path))

        return files

    def _ensure_browser_context(self) -> bool:  # pragma: no cover
        """确保浏览器上下文可用，返回是否由本次调用新建。

        requires_browser=False 下任务链路不会预建浏览器，免账号 HTTP 分支失败降级
        到 Playwright 时需要在这里按需创建，否则 self.page 为 None 直接死路。
        创建前先真探测 Chromium 二进制，不可用就抛 BrowserInstallError，不盲建。
        """
        if self.page is not None:
            return False
        if not browser_binary_available():
            raise BrowserInstallError(
                "Playwright Chromium 不可用，无法降级到浏览器模式；"
                "修复：uv add playwright && .venv/bin/playwright install chromium"
            )
        logger.info("湖北免账号模式无浏览器上下文，按需创建用于 Playwright 降级")
        context = self.browser_service.create_context(use_anti_detection=True)
        self.context = context
        self.page = context.new_page()
        return True

    def _run_public_mode_playwright(self, http_failure_reason: str = "") -> dict[str, Any]:  # pragma: no cover
        try:
            self._ensure_browser_context()
        except BrowserInstallError as exc:
            reason = http_failure_reason or "HTTP 分支失败原因见上游日志"
            raise CourtDocumentDownloadError(
                "ZXFW_BROWSER_UNAVAILABLE",
                f"免账号模式 HTTP 分支已失败（{reason}），且浏览器不可用：{exc}",
                retriable=False,
                degradable=False,
            ) from exc

        page = as_sync_page(self.page)
        logger.info("开始处理湖北免账号链接: %s", self.task.url)
        download_dir = self._prepare_download_dir()

        self.navigate_to_url(timeout=30000)
        page.wait_for_timeout(3000)
        self._solve_public_captcha_if_present()

        files: list[str] = []
        selectors = [
            "svg.downloadIcon",
            ".downloadIcon",
            "button:has-text('下载全部')",
            "button:has-text('预览文书')",
            "button:has-text('下载')",
        ]

        for selector in selectors:
            filepath = self._try_expect_download(selector, download_dir, prefix="hbfy_public")
            if filepath:
                files.append(filepath)
                break

        if not files:
            try:
                preview_btn = page.locator("button:has-text('预览文书')")
                if preview_btn.count() > 0:
                    preview_btn.first.click(force=True, timeout=3000)
                    page.wait_for_timeout(1000)
                    preview_path = self._try_expect_download(
                        "svg.downloadIcon", download_dir, prefix="hbfy_public_preview"
                    )
                    if preview_path:
                        files.append(preview_path)
            except Exception as exc:
                logger.warning("湖北免账号预览下载尝试失败: %s", exc)

        if not files:
            self._save_page_state("hbfy_public_no_download")
            raise ValueError("湖北免账号链接未下载到任何文书")

        return {
            "source": "dzsd.hbfy.gov.cn",
            "mode": "public_playwright",
            "files": files,
            "downloaded_count": len(files),
            "failed_count": 0,
            "message": f"湖北免账号模式下载成功: {len(files)} 份",
        }

    def _solve_public_captcha_if_present(self) -> None:  # pragma: no cover
        page = as_sync_page(self.page)
        captcha_input = page.locator("input[name='captcha']")
        if captcha_input.count() <= 0:
            return

        captcha_image = page.locator("img.code_img, img[src^='data:image'], img[src*='captcha']")
        submit_button = page.locator("button:has-text('提交验证'), button:has-text('提交')")

        for _ in range(8):
            if captcha_image.count() <= 0 or submit_button.count() <= 0:
                break
            try:
                image_bytes = captcha_image.first.screenshot()
                recognizer = self.captcha_recognizer
                if recognizer is None:  # 无私有 plugins 环境下识别能力不可用
                    break
                recognized = recognizer.recognize(image_bytes)
                captcha_text = re.sub(r"[^0-9A-Za-z]", "", recognized or "")
                if not captcha_text:
                    captcha_image.first.click(force=True, timeout=1000)
                    page.wait_for_timeout(600)
                    continue

                captcha_input.first.click(force=True, timeout=1000)
                captcha_input.first.fill("")
                captcha_input.first.fill(captcha_text)
                submit_button.first.click(force=True, timeout=2000)
                page.wait_for_timeout(1500)

                if page.locator("text=送达文书").count() > 0:
                    return
                if page.locator("button:has-text('下载全部')").count() > 0:
                    return
            except Exception:
                logger.debug("尝试自动识别公开验证码失败（已忽略）", exc_info=True)
                continue

    def _try_expect_download(self, selector: str, download_dir: Path, prefix: str) -> str | None:  # pragma: no cover
        page = as_sync_page(self.page)
        try:
            target = page.locator(selector)
            if target.count() <= 0:
                return None
            with page.expect_download(timeout=15000) as download_info:
                target.first.click(force=True, timeout=3000)
            download = download_info.value
            filename = download.suggested_filename or f"{prefix}_{int(time.time())}.bin"
            filepath = download_dir / self._safe_filename(filename)
            download.save_as(str(filepath))
            logger.info("湖北免账号下载成功: %s", filepath)
            return str(filepath)
        except Exception:
            logger.debug("尝试免登录下载文书失败（已忽略）", exc_info=True)
            return None
