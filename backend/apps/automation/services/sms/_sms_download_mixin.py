"""短信下载任务管理 Mixin"""

import logging
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from apps.automation.models import CourtSMS, CourtSMSStatus, ScraperTask, ScraperTaskStatus, ScraperTaskType
from apps.core.services.browser import browser_binary_available
from apps.core.tasking import submit_task

from .preservation_term_notice import detect_term_notice

logger = logging.getLogger("apps.automation")


class SMSDownloadMixin:
    """负责下载任务创建和等待状态检查"""

    HBFY_ACCOUNT_PATTERN = re.compile(r"账号\s*([0-9]{15,20})")
    HBFY_PASSWORD_PATTERN = re.compile(r"默认密码[：:]\s*([0-9A-Za-z]+)")
    SFDW_VERIFICATION_CODE_PATTERN = re.compile(r"验证码[：:]\s*(\w{4,6})")
    SFDW_GUANGXI_HOST = "171.106.48.55:28083"

    @classmethod
    def _normalize_phone_tail6(cls, raw: str | None) -> str | None:
        digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
        return digits[-6:] if len(digits) >= 6 else None

    @classmethod
    def _normalize_phone_tail4(cls, raw: str | None) -> str | None:
        """一张网核验用的后四位：证件号后四位可能是字母，所以保留字母数字。

        不是恰好 4 位就当没填：宁可让下游报「缺后四位」，也不要拿半截串去核验
        （核验失败只会变成一次多输，看不出是哪里错）。
        """
        code = "".join(ch for ch in str(raw or "") if ch.isalnum())
        return code if len(code) == 4 else None

    @classmethod
    def _host_equals_or_subdomain(cls, host: str, domain: str) -> bool:
        return host == domain or host.endswith(f".{domain}")

    @classmethod
    def _is_sfdw_url(cls, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        return (
            cls._host_equals_or_subdomain(host, "sfpt.cdfy12368.gov.cn")
            or (host == "171.106.48.55" and parsed.port == 28083)
            or "/sfsdw//r/" in path
        )

    @classmethod
    def _is_jysd_url(cls, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        query = parse_qs(parsed.query)
        return cls._host_equals_or_subdomain(host, "jysd.10102368.com") or (path.endswith("/sd") and "key" in query)

    @classmethod
    def _is_hbfy_account_url(cls, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        return (cls._host_equals_or_subdomain(host, "dzsd.hbfy.gov.cn") and path.endswith("/sfsddz")) or path.endswith(
            "/sfsddz"
        )

    @classmethod
    def _is_zxfw_url(cls, url: str) -> bool:
        """判断是否为一张网链接（纯 API 可用，不依赖 Playwright）"""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return cls._host_equals_or_subdomain(host, "zxfw.court.gov.cn")

    @classmethod
    def _get_required_platform_name(cls, url: str) -> str | None:
        """获取 URL 对应的平台名称，如果该平台需要 Playwright 则返回名称，否则返回 None。

        一张网(zxfw)支持纯 API 模式，不需要 Playwright，返回 None。
        白名单内的其他平台都需要 Playwright，返回平台中文名。

        返回 None 有两种：zxfw（纯 API 可下载）与白名单外的未知平台。未知平台**不在
        这里预检**——认平台是 scraper 层的职责，由它的 HTTP 探针识别；这里只挡
        「白名单已知平台 + 浏览器不可用」这类建任务必然失败的组合。
        """
        if cls._is_zxfw_url(url):
            return None  # 一张网支持纯 API，不强制要求 Playwright
        if cls._is_hbfy_account_url(url):
            return "湖北电子送达"
        if cls._is_jysd_url(url):
            return "简易送达"
        if cls._is_sfdw_url(url):
            return "司法送达网"
        # 检查广东电子送达
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if cls._host_equals_or_subdomain(host, "sd.gdems.com"):
            return "广东电子送达"
        # 未知平台不在此预检：交给 scraper 层的 HTTP 探针识别（探不到再开浏览器）
        return None

    @classmethod
    def _is_playwright_available(cls) -> bool:
        """浏览器是否真可用：Playwright 包 + Chromium 二进制都在。

        委托 ``apps.core.services.browser.browser_binary_available()``：只判断
        ``import playwright`` 成功是不够的——二进制缺失时建出来的任务必然失败。
        本方法只做薄委托，调用点（含测试的可打桩面）保持不变。
        """
        return browser_binary_available()

    def _collect_lawyer_phone_tail6_candidates(self, sms: CourtSMS) -> list[str]:
        """基于现有律师手机号优先级，提取后6位候选并去重。"""
        tails: list[str] = []
        seen: set[str] = set()

        for phone in self._collect_lawyer_phones(sms):
            tail = self._normalize_phone_tail6(phone)
            if tail and tail not in seen:
                seen.add(tail)
                tails.append(tail)

        return tails

    def _extract_hbfy_credentials(self, content: str) -> tuple[str | None, str | None]:
        account_match = self.HBFY_ACCOUNT_PATTERN.search(content)
        password_match = self.HBFY_PASSWORD_PATTERN.search(content)
        account = account_match.group(1).strip() if account_match else None
        password = password_match.group(1).strip() if password_match else None
        return account, password

    def _extract_sfdw_verification_code(self, content: str) -> str | None:
        code_match = self.SFDW_VERIFICATION_CODE_PATTERN.search(content)
        return code_match.group(1).strip() if code_match else None

    def _collect_lawyer_phones(self, sms: CourtSMS) -> list[str]:
        """收集律师手机号列表，优先发起任务律师，再所有律师。

        简易送达链接需要用律师手机号登录，按优先级排列：
        1. 关联案件的承办律师（通过 assignment）
        2. 管理员律师
        3. 所有有手机号的律师
        """
        phones: list[str] = []
        seen: set[str] = set()

        def _add_phone(phone: str) -> None:
            cleaned = phone.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                phones.append(cleaned)

        # 优先从关联案件获取承办律师手机号
        if sms.case:
            try:
                from apps.cases.models import CaseAssignment

                for assignment in CaseAssignment.objects.select_related("lawyer").filter(case=sms.case).order_by("id"):
                    lawyer = assignment.lawyer
                    phone = str(getattr(lawyer, "phone", "") or "").strip()
                    if phone:
                        _add_phone(phone)
            except Exception as exc:
                logger.warning("短信 %s 获取案件承办律师失败: %s", sms.id, exc)

        # 补充管理员律师
        try:
            from apps.core.interfaces import ServiceLocator

            lawyer_service = ServiceLocator.get_lawyer_service()
            admin_lawyer = lawyer_service.get_admin_lawyer()
            if admin_lawyer and admin_lawyer.phone:
                _add_phone(admin_lawyer.phone)
        except Exception as exc:
            logger.warning("短信 %s 获取管理员律师失败: %s", sms.id, exc)

        # 最后补充所有有手机号的律师
        try:
            from apps.organization.models import Lawyer

            for lawyer in Lawyer.objects.exclude(phone__isnull=True).exclude(phone="").order_by("id"):
                _add_phone(str(lawyer.phone).strip())
        except Exception as exc:
            logger.warning("短信 %s 获取全部律师手机号失败: %s", sms.id, exc)

        return phones

    def _create_download_task(
        self,
        sms: CourtSMS,
        process_options: dict[str, Any] | None = None,
    ) -> ScraperTask | None:  # pragma: no cover
        """创建下载任务并关联到短信记录，然后提交到 Django Q 队列执行"""
        if not sms.download_links:
            return None

        task: ScraperTask | None = None
        try:
            download_url = sms.download_links[0]

            # 去重防御：同短信同 URL 已有活跃任务（含任务级自重试翻回 PENDING 的）
            # 时直接复用，不再新建。SMS 级重试与任务级重试并发触发时（状态翻回
            # PENDING 与 SMS 重试排程存在竞态），避免重复下载同一送达。
            active_statuses = [
                ScraperTaskStatus.PENDING,
                ScraperTaskStatus.RUNNING,
                ScraperTaskStatus.WAITING_FOR_CAPTCHA,
            ]
            existing_task = (
                ScraperTask.objects.filter(
                    task_type=ScraperTaskType.COURT_DOCUMENT,
                    url=download_url,
                    status__in=active_statuses,
                    config__court_sms_id=sms.id,
                )
                .order_by("-created_at")
                .first()
            )
            if existing_task is not None:
                logger.info(
                    "短信 %s 已有活跃下载任务 Task ID=%s（状态 %s），复用不再新建",
                    sms.id,
                    existing_task.id,
                    existing_task.status,
                )
                return existing_task

            # 检查该 URL 是否需要 Playwright，若需要但未安装则直接标记失败
            platform_name = self._get_required_platform_name(download_url)
            if platform_name and not self._is_playwright_available():
                error_msg = (
                    f"「{platform_name}」平台需要 Playwright 浏览器支持，"
                    "但 Playwright 未安装。请运行: uv add playwright && playwright install chromium"
                )
                logger.warning("短信 %s 跳过下载任务创建: %s", sms.id, error_msg)
                # 创建一个失败状态的任务，让流程继续而非卡住
                task = ScraperTask.objects.create(
                    task_type=ScraperTaskType.COURT_DOCUMENT,
                    url=download_url,
                    case=sms.case,
                    config={"court_sms_id": sms.id, "auto_download": True, "source": "court_sms"},
                    status=ScraperTaskStatus.FAILED,
                    error_message=error_msg,
                )
                return task

            task_config: dict[str, Any] = {"court_sms_id": sms.id, "auto_download": True, "source": "court_sms"}

            if self._is_hbfy_account_url(download_url):
                account, password = self._extract_hbfy_credentials(sms.content)
                if account and password:
                    logger.info("短信 %s 提取到湖北账号模式凭证，将在下载阶段临时使用（不落库）", sms.id)
                else:
                    logger.warning("短信 %s 为湖北账号模式但未提取到完整凭证", sms.id)

            if self._is_jysd_url(download_url):
                lawyer_phones = self._collect_lawyer_phones(sms)
                if lawyer_phones:
                    task_config["jysd_lawyer_phones"] = lawyer_phones
                    logger.info("短信 %s 为简易送达链接，注入 %s 个律师手机号", sms.id, len(lawyer_phones))
                else:
                    logger.warning("短信 %s 为简易送达链接但未找到律师手机号", sms.id)

            if self._is_zxfw_url(download_url):
                # 用户在网页卡片手工补输的后四位（无插件机型必填）：随任务配置下发，不落库。
                manual_tail4 = self._normalize_phone_tail4(
                    process_options.get("zxfw_phone_tail4") if isinstance(process_options, dict) else None
                )
                if manual_tail4:
                    task_config["zxfw_phone_tail4"] = manual_tail4
                    logger.info("短信 %s 为一张网链接，注入手工手机号后4位", sms.id)

            if self._is_sfdw_url(download_url):
                verification_code = self._extract_sfdw_verification_code(sms.content)
                if verification_code:
                    task_config["sfdw_verification_code"] = verification_code
                    logger.info("短信 %s 为司法送达网链接，注入验证码", sms.id)

                manual_tail6 = self._normalize_phone_tail6(
                    process_options.get("sfdw_phone_tail6") if isinstance(process_options, dict) else None
                )
                if manual_tail6:
                    task_config["sfdw_phone_tail6"] = manual_tail6
                    logger.info("短信 %s 为司法送达网链接，注入手工手机号后6位", sms.id)
                else:
                    tail_candidates = self._collect_lawyer_phone_tail6_candidates(sms)
                    if tail_candidates:
                        task_config["sfdw_phone_tail6_candidates"] = tail_candidates
                        logger.info(
                            "短信 %s 为司法送达网链接，注入 %s 个律师手机号后6位候选",
                            sms.id,
                            len(tail_candidates),
                        )
                    else:
                        logger.warning("短信 %s 为司法送达网链接但未找到可用手机号后6位", sms.id)

            task = ScraperTask.objects.create(
                task_type=ScraperTaskType.COURT_DOCUMENT,
                url=download_url,
                case=sms.case,
                config=task_config,
            )

            from apps.core.security.scrub import mask_url_for_log

            logger.info("创建下载任务成功: Task ID=%s, URL=%s", task.id, mask_url_for_log(download_url))

            queue_task_id = submit_task(
                "apps.automation.tasks.execute_scraper_task", task.id, task_name=f"court_document_download_{task.id}"
            )

            logger.info("提交下载任务到队列: Task ID=%s, Queue Task ID=%s", task.id, queue_task_id)

            return task

        except Exception as e:
            logger.error("创建下载任务失败: SMS ID=%s, 错误: %s", sms.id, e)
            # 建完任务但 submit_task 失败：把 PENDING 僵尸任务翻成 FAILED，
            # 否则活跃去重查询会反复复用它，SMS 被置 DOWNLOADING 后再无后续信号
            if task is not None and task.status == ScraperTaskStatus.PENDING:
                task.status = ScraperTaskStatus.FAILED
                task.error_message = f"提交下载任务到队列失败: {e}"
                task.save(update_fields=["status", "error_message"])
            return None

    def _should_wait_for_document_download(self, sms: CourtSMS) -> bool:
        """检查是否需要等待文书下载完成后再进行匹配"""
        try:
            if sms.party_names or not sms.download_links or not sms.scraper_task:
                return False

            fresh_task = self._refresh_scraper_task(sms)
            if fresh_task is None:
                return False

            if fresh_task.status in [ScraperTaskStatus.SUCCESS, ScraperTaskStatus.FAILED]:
                self._log_completed_task_files(sms, fresh_task)
                return False

            if not hasattr(fresh_task, "documents"):
                return fresh_task.status in [ScraperTaskStatus.PENDING, ScraperTaskStatus.RUNNING]

            return self._check_documents_wait_status(sms, fresh_task)

        except Exception as e:
            logger.error("检查下载状态失败: SMS ID=%s, 错误: %s", sms.id, e)
            return False

    def _refresh_scraper_task(self, sms: CourtSMS) -> Any:
        """刷新并返回最新的 ScraperTask，不存在则返回 None"""
        try:
            if sms.scraper_task is None:
                return None
            fresh_task = ScraperTask.objects.get(id=sms.scraper_task.id)
            sms.scraper_task = fresh_task
            logger.info("短信 %s 刷新下载任务状态: %s", sms.id, fresh_task.status)
            return fresh_task
        except Exception:
            logger.warning("短信 %s 的下载任务不存在，无需等待", sms.id)
            return None

    def _log_completed_task_files(self, sms: CourtSMS, task: Any) -> None:
        """记录已完成任务的文件信息"""
        logger.info("短信 %s 的下载任务已完成（状态: %s），不再等待", sms.id, task.status)
        if task.result and isinstance(task.result, dict):
            files = task.result.get("files", [])
            if files:
                logger.info("短信 %s 从任务结果中发现 %s 个已下载文件", sms.id, len(files))

    def _check_documents_wait_status(self, sms: CourtSMS, task: Any) -> bool:  # pragma: no cover
        """根据文书记录状态判断是否需要等待"""
        all_docs = task.documents.all()
        if not all_docs.exists():
            running = task.status in [ScraperTaskStatus.PENDING, ScraperTaskStatus.RUNNING]
            wait_msg = "需要" if running else "不再"
            running_msg = "进行中但" if running else ""
            logger.info("短信 %s 的下载任务%s没有文书记录，%s等待", sms.id, running_msg, wait_msg)
            return running

        successful = all_docs.filter(download_status="success")
        pending = all_docs.filter(download_status="pending")
        downloading = all_docs.filter(download_status="downloading")

        logger.info(
            "短信 %s 文书状态统计: 总数=%s, 成功=%s, 待下载=%s, 下载中=%s",
            sms.id,
            all_docs.count(),
            successful.count(),
            pending.count(),
            downloading.count(),
        )

        if successful.exists():
            logger.info("短信 %s 已有下载成功的文书，可以进行匹配", sms.id)
            return False

        if task.status in [ScraperTaskStatus.SUCCESS, ScraperTaskStatus.FAILED]:
            logger.info("短信 %s 的下载任务已完成（状态: %s），不再等待", sms.id, task.status)
            return False

        if (
            task.status == ScraperTaskStatus.RUNNING
            and all_docs.count() > 0
            and successful.count() == 0
            and pending.count() == 0
            and downloading.count() == 0
        ):
            logger.info("短信 %s 的下载任务运行中但所有文书都已失败，不再等待", sms.id)
            return False

        should_wait = (
            pending.exists()
            or downloading.exists()
            or task.status in [ScraperTaskStatus.PENDING, ScraperTaskStatus.RUNNING]
        )
        logger.info(
            "短信 %s %s",
            sms.id,
            "还有文书在下载中或任务进行中，需要等待" if should_wait else "下载状态检查完成，无需等待",
        )
        return should_wait

    def handle_scraper_task_status_change(self, scraper_task: ScraperTask) -> None:
        """当 ScraperTask 状态变为 SUCCESS/FAILED 时，触发关联 SMS 的后续处理流程。

        此方法从 Model 层 @hook 薄调用，业务逻辑集中在 Service 层。
        """
        if scraper_task.status not in [ScraperTaskStatus.SUCCESS, ScraperTaskStatus.FAILED]:
            return

        try:
            from apps.automation.services.sms.court_sms_service import _process_lock

            court_sms_records = CourtSMS.objects.filter(scraper_task=scraper_task)
            for sms in court_sms_records:
                if sms.status not in [CourtSMSStatus.DOWNLOADING, CourtSMSStatus.MATCHING]:
                    continue
                with _process_lock(sms.id) as acquired:
                    if not acquired:
                        logger.warning(
                            "短信 %s 正在被另一个 worker 处理，跳过状态变更信号: Task ID=%s",
                            sms.id,
                            scraper_task.id,
                        )
                        continue
                    if scraper_task.status == ScraperTaskStatus.SUCCESS:
                        self._handle_sms_download_success(sms, scraper_task)
                    elif scraper_task.status == ScraperTaskStatus.FAILED:
                        if self._handle_sms_download_failed(sms, scraper_task):
                            continue
        except Exception as e:
            logger.exception(
                "❌ 处理下载完成信号失败: Task ID=%s, 错误: %s",
                scraper_task.id,
                e,
                extra={"action": "download_signal_failed", "task_id": scraper_task.id, "error": str(e)},
            )

    def _handle_sms_download_success(self, sms: CourtSMS, scraper_task: ScraperTask) -> None:  # pragma: no cover
        """处理下载成功的 SMS"""
        # 先提交后续处理任务再改状态：submit_task 抛异常时 SMS 不会停在
        # MATCHING 却没有任何后续任务（外层 handler 会记 exception）。
        # 走「从匹配阶段开始」的专用入口，不走 process_sms。
        # process_sms 是从 PENDING 一路往下推的全流程入口，会重新进入
        # `_process_downloading_or_matching`；下载刚成功时那里若再建任务，
        # 就是「成功→MATCHING→再下载」的死循环（2026-11-17 SMS 296/297）。
        # _process_from_matching 只跑匹配→重命名→通知，不可能回头下载。
        task_id = submit_task(
            "apps.automation.workers.court_sms_tasks.process_sms_from_matching",
            sms.id,
            task_name=f"court_sms_continue_{sms.id}",
        )
        logger.info("提交后续处理任务（从匹配阶段）: SMS ID=%s, Queue Task ID=%s", sms.id, task_id)

        if sms.status == CourtSMSStatus.DOWNLOADING:
            sms.status = CourtSMSStatus.MATCHING
            sms.save()
            logger.info("✅ 下载任务完成，进入匹配阶段: SMS ID=%s, Task ID=%s", sms.id, scraper_task.id)
        elif sms.status == CourtSMSStatus.MATCHING:
            logger.info("✅ 下载任务完成，继续匹配流程: SMS ID=%s, Task ID=%s", sms.id, scraper_task.id)

    def _handle_sms_download_failed(self, sms: CourtSMS, scraper_task: ScraperTask) -> bool:  # pragma: no cover
        """处理下载失败的 SMS，返回是否需要 continue（跳过后续处理）。

        **不在 SMS 级自动重试，直接落终态 FAILED**，理由三条：

        1. 任务级已有 3 次指数退避重试（``apps.automation.tasks.scraping_tasks``）。
           SMS 级再排 3 次 ``retry_download_task``，同一条送达最多执行 16 次：
           只放大法院接口压力，成功率不涨。
        2. ``sms.retry_count`` 与匹配熔断共用（``court_sms_service._process_matching``
           的 ``retry_count >= 3`` → 待人工）。下载重试会把它推到 3，于是**下载成功后
           也会被误判成「匹配反复失败」**，把人推去做无意义的人工处理。
        3. ``retry_download_task`` worker 仍然保留——``recover_court_sms_tasks`` 与
           人工「重试处理」都还在用它，只是不再由这里自动排程。

        ``error_message`` 原样搬运 ``scraper_task.error_message``（含 scraper 层可能带的
        ``[CODE]`` 前缀）：把它替换成重试计数文案会把真因洗掉，而前端
        ``CourtSmsFlowDialog`` 优先展示 ``sms.error_message``。
        """
        if sms.status == CourtSMSStatus.MATCHING:
            logger.info("下载失败但继续匹配流程: SMS ID=%s", sms.id)
            task_id = submit_task(
                "apps.automation.workers.court_sms_tasks.process_sms",
                sms.id,
                task_name=f"court_sms_continue_after_download_failed_{sms.id}",
            )
            logger.info("下载失败后继续处理任务: SMS ID=%s, Queue Task ID=%s", sms.id, task_id)
            return True

        # 任务级自重试已接管时交还给它：BaseScraper.execute 失败先落 FAILED（触发本
        # hook），execute_scraper_task 随即将任务翻回 PENDING 并排程指数退避重试。
        # 此处以最新库内状态为准——任务仍会自重试时不落终端失败，否则一条还在
        # 重试的送达会被提前判死（真因看到的是半路那次的错误）。
        fresh_task = ScraperTask.objects.filter(pk=scraper_task.pk).first()
        if fresh_task is not None and fresh_task.status != ScraperTaskStatus.FAILED:
            logger.info(
                "下载任务 %s 已回到 %s 状态（任务级自重试已排程），等待其自行重试，不落终端失败: SMS ID=%s",
                scraper_task.id,
                fresh_task.status,
                sms.id,
            )
            return False

        sms.status = CourtSMSStatus.FAILED
        sms.error_message = f"下载失败：{scraper_task.error_message or '下载任务失败'}"
        sms.save()
        logger.error(
            "⚠️ 下载任务终态失败，不再自动重试: SMS ID=%s, Task ID=%s, 错误: %s",
            sms.id,
            scraper_task.id,
            sms.error_message,
        )
        return False

    def _process_downloading_or_matching(
        self,
        sms: CourtSMS,
        process_options: dict[str, Any] | None = None,
    ) -> CourtSMS:  # pragma: no cover
        """根据是否有下载链接决定进入下载或匹配阶段。

        **MATCHING 且已有下载任务时必须直接进入匹配，不得再建任务**。

        死循环事故（2026-11-17，SMS 296/297 无限重复签收+下载）：

            process_sms(MATCHING) → 有 download_links → 新建任务 → 置 DOWNLOADING
              → 任务成功 → _handle_sms_download_success 置回 MATCHING 并提交 process_sms
                → process_sms(MATCHING) → 又新建任务 → …… 无终止

        根因：MATCHING 有两种来源，这里只对其中一种成立——

        1. 客户转交通道建记录即置 MATCHING（没有解析/下载两步可走）→ 需要建任务；
        2. 下载成功后被 `_handle_sms_download_success` 置回 MATCHING → **产物已就绪**，
           建任务只会重复签收法院接口、重复下载同一份文书。

        用 `scraper_task` 区分：它只在建过下载任务后才有值，是「已经走过下载」的可靠标记。
        转交通道的记录 `scraper_task` 为空，仍走原逻辑。
        """
        already_downloaded = sms.status == CourtSMSStatus.MATCHING and sms.scraper_task_id
        if already_downloaded:
            logger.info(
                "短信 %s 处于匹配阶段且已有下载任务 %s，跳过建任务直接匹配（避免重复签收/重复下载）",
                sms.id,
                sms.scraper_task_id,
            )
            return sms

        if sms.download_links:
            logger.info("短信 %s 有下载链接，创建下载任务", sms.id)
            scraper_task = self._create_download_task(sms, process_options=process_options)
            if scraper_task:
                sms.scraper_task = scraper_task
                if scraper_task.status == ScraperTaskStatus.FAILED:
                    # 预检分支直接建了 FAILED 任务（不经过 AFTER_UPDATE hook）：
                    # 置 DOWNLOADING 会永远等不到信号，改为带原因继续匹配流程。
                    sms.status = CourtSMSStatus.MATCHING
                    sms.error_message = f"下载失败：{scraper_task.error_message or '下载任务失败'}"
                    sms.save()
                    logger.warning(
                        "下载任务预检失败，直接进入匹配: SMS ID=%s, Task ID=%s, 原因=%s",
                        sms.id,
                        scraper_task.id,
                        scraper_task.error_message,
                    )
                else:
                    sms.status = CourtSMSStatus.DOWNLOADING
                    sms.save()
                    logger.info("下载任务创建成功: SMS ID=%s, Task ID=%s", sms.id, scraper_task.id)
            else:
                logger.warning("下载任务创建失败，直接进入匹配: SMS ID=%s", sms.id)
                sms.status = CourtSMSStatus.MATCHING
                sms.save()
        else:
            # 期限告知类：文书不在法院平台，而在短信给的第三方短链/二维码页后面。
            # 法院平台下载任务那条路走不通（`_create_download_task` 只认法院 URL），
            # 所以这里先用 `DocumentEntryResolver` 把它抓回来，再进匹配。
            self._resolve_entry_documents(sms)
            logger.info("短信 %s 无下载链接，直接进入匹配", sms.id)
            sms.status = CourtSMSStatus.MATCHING
            sms.save()

        return sms

    def _resolve_entry_documents(self, sms: CourtSMS) -> bool:
        """把「期限告知」短信里的第三方文书入口抓成本地文件，写回 `document_file_paths`。

        为什么写回这个字段而不是新字段：下游（`_should_wait_for_document_download`、
        通知附件、案件文件夹归档、以及「记一笔」送识别的 `_resolved_document_paths`）
        已经在读它 —— 写进这里，整条归档与期限识别链路无需改动即可接上。

        幂等：已有文件就直接返回（重试路径不能重复抓，否则同一条短信会反复打第三方站）。
        失败**不抛异常**：抓不到是常态（页面改版 / 人机核验 / 文件已删），
        结果写进 `error_message` 供人工上传，主线继续。
        """
        if sms.document_file_paths:
            return True

        notice = detect_term_notice(sms.content)
        if notice is None or not notice.document_links:
            return False

        from .document_entry_resolver import DocumentEntryResolver

        outcome = DocumentEntryResolver().resolve(notice.document_links, sms_id=sms.id)
        if outcome.ok:
            fetched = [doc.file_path for doc in outcome.documents if doc.file_path]
            sms.document_file_paths = [*sms.document_file_paths, *fetched]
            sms.save()
            logger.info(
                "短信 %s 已自动取回第三方文书 %s 份（%s）",
                sms.id,
                len(fetched),
                "、".join(doc.describe() for doc in outcome.documents),
            )
            return True

        # 追加而不是覆盖：解析阶段写进去的「[保全期限告知] …」待办说明更有用，
        # 失败原因作为后附一行传给最终文案（`_compose_term_notice_message` 会把它捡回来）。
        failure_note = f"自动获取未成功：{outcome.reason}"
        sms.error_message = f"{sms.error_message}\n{failure_note}" if sms.error_message else failure_note
        sms.save()
        logger.warning("短信 %s 第三方文书自动获取失败：%s", sms.id, outcome.reason)
        return False
