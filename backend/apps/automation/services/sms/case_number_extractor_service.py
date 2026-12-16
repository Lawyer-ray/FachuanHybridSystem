"""
案号提取服务

负责从法院文书中提取案号并同步到案件。
从 CourtSMSService 中解耦出来的独立服务。
"""

import logging
import re
from typing import TYPE_CHECKING, Any

from apps.core.interfaces import ServiceLocator
from apps.core.llm.exceptions import LLMError

if TYPE_CHECKING:
    from apps.core.interfaces import ICaseNumberService, ICaseService, IDocumentProcessingService

logger = logging.getLogger("apps.automation")


class CaseNumberExtractorService:
    """
    案号提取服务

    职责：
    1. 从文书中提取案号（LLM 辅助 + 正则兜底）
    2. 验证和规范化案号
    3. 同步案号到案件

    支持依赖注入，遵循项目架构规范。
    """

    # 口语日期形态（如「12月30号」「2025年12月30号」）会被简化正则误捕获为案号；
    # 合法案号不含「月」，校验与降级提取阶段都直接丢弃
    DATE_LIKE_MONTH_MARK = "月"
    # 简化格式（无年份）案号必含的案件类型特征字（民初/刑初/执/民终/刑终/破/辖/监等）
    SIMPLE_CASE_TYPE_PATTERN = re.compile(r"[初终执破辖监]")

    def __init__(
        self,
        document_processing_service: "IDocumentProcessingService | None" = None,
        case_service: "ICaseService | None" = None,
        case_number_service: "ICaseNumberService | None" = None,
        extraction_provider: Any | None = None,
        llm_service: Any | None = None,
    ):
        """
        初始化服务，支持依赖注入

        Args:
            document_processing_service: 文档处理服务（可选）
            case_service: 案件服务（可选）
            case_number_service: 案号服务（可选）
            extraction_provider: 案号提取提供者（可选），需实现 extract(content: str) -> str
        """
        self._document_processing_service = document_processing_service
        self._case_service = case_service
        self._case_number_service = case_number_service
        self._extraction_provider = extraction_provider
        self._llm_service = llm_service

    @property
    def document_processing_service(self) -> "IDocumentProcessingService":
        """延迟加载文档处理服务"""
        if self._document_processing_service is None:
            from apps.core.dependencies.automation_sms_wiring import build_sms_document_processing_service

            self._document_processing_service = build_sms_document_processing_service()
        return self._document_processing_service

    @property
    def case_service(self) -> "ICaseService":
        """延迟加载案件服务"""
        if self._case_service is None:
            from apps.core.dependencies.automation_sms_wiring import build_sms_case_service

            self._case_service = build_sms_case_service()
        return self._case_service

    @property
    def case_number_service(self) -> "ICaseNumberService":
        """延迟加载案号服务"""
        if self._case_number_service is None:
            from apps.core.dependencies.automation_sms_wiring import build_sms_case_number_service

            self._case_number_service = build_sms_case_number_service()
        return self._case_number_service

    @property
    def llm_service(self) -> Any:
        if self._llm_service is None:
            self._llm_service = ServiceLocator.get_llm_service()
        return self._llm_service

    def extract_from_document(self, document_path: str) -> list[str]:
        """
        从文书中提取案号（LLM 辅助）

        Args:
            document_path: 文书文件路径

        Returns:
            案号列表（已规范化、去重）
        """
        if not document_path:
            logger.warning("文书路径为空，无法提取案号")
            return []

        try:
            # 读取 PDF 内容
            logger.info("开始从文书提取内容: %s", document_path)
            result = self.document_processing_service.extract_document_content_by_path_internal(  # type: ignore
                document_path,
                limit=3000,  # 限制字符数以提高处理效率
            )

            if not result or not result.get("text"):
                logger.warning("无法从文书中提取文本内容: %s", document_path)
                return []

            content = result["text"].strip()
            if not content:
                logger.warning("文书内容为空: %s", document_path)
                return []

            # 删除空格（PDF 提取的内容可能包含多余空格，影响 LLM 识别）
            original_len = len(content)
            content = content.replace(" ", "").replace("\u3000", "")  # 删除半角和全角空格
            logger.info("从文书中提取到 %s 字符的内容，删除空格后为 %s 字符", original_len, len(content))

            # 使用 LLM 提取案号
            extracted_numbers = self.extract_from_content(content)

            if extracted_numbers:
                logger.info("从文书成功提取案号: %s, 案号: %s", document_path, extracted_numbers)
            else:
                logger.warning("从文书未提取到案号: %s", document_path)
                # 记录文书内容的前500字符用于调试
                logger.debug("文书内容预览（前500字符）: %s", content[:500])

            return extracted_numbers

        except (ConnectionError, LLMError) as e:
            logger.error("LLM 服务不可用，无法从文书提取案号: %s, 错误: %s", document_path, e)
            return []
        except FileNotFoundError as e:
            logger.error("文书文件不存在: %s, 错误: %s", document_path, e)
            return []
        except Exception as e:
            logger.error("从文书提取案号失败: %s, 错误: %s", document_path, e)
            return []

    def extract_from_content(self, content: str) -> list[str]:  # pragma: no cover
        """
        从文本内容中提取案号（使用 extraction_provider 或 LLM）
        """
        if not content or not content.strip():
            logger.warning("文书内容为空，无法提取案号")
            return []

        # 优先使用注入的 extraction_provider
        if self._extraction_provider is not None:
            try:
                response_text = self._extraction_provider.extract(content=content)
                return self._parse_llm_response(response_text)
            except Exception as e:
                logger.error("extraction_provider 提取案号失败: %s", e)
                return []

        try:
            prompt = self._build_extract_prompt(content)
            logger.info("开始调用 LLM 提取案号")
            llm_response = self.llm_service.chat(
                messages=[{"role": "user", "content": prompt}],
                fallback=True,
            )
            content_text = (llm_response.content or "").strip()
            if not content_text:
                logger.warning("LLM 返回空响应")
                return []

            logger.info("LLM 案号提取响应: %s", content_text)

            return self._parse_llm_response(content_text)

        except LLMError as e:
            logger.warning("LLM 服务不可用，使用正则降级方案: %s", e)
            return self._extract_fallback(content)
        except Exception as e:
            logger.warning("使用 LLM 提取案号失败，使用正则降级方案: %s", e)
            return self._extract_fallback(content)

    def _build_extract_prompt(self, content: str) -> str:
        """构建案号提取提示词"""
        return f"""
请从以下法律文书内容中提取所有案号。

案号格式规则：
1. 标准格式：(年份)法院代码案件类型序号，如：(2024)粤0604民初12345号
2. 简化格式：法院代码案件类型序号，如：粤0604民初12345号
3. 可能包含全角字符，需要识别
4. 案号通常出现在文书开头或标题中

返回 JSON 格式：{{"case_numbers": ["案号1", "案号2"]}}
如果没有找到案号，返回：{{"case_numbers": []}}

文书内容：
{content}
"""

    def _parse_llm_response(self, content_text: str) -> list[str]:
        """解析 LLM 响应，提取案号列表"""
        import json

        try:
            start_idx = content_text.find("{")
            end_idx = content_text.rfind("}") + 1

            if start_idx >= 0 and end_idx > start_idx:
                result = json.loads(content_text[start_idx:end_idx])
                if isinstance(result, dict) and isinstance(result.get("case_numbers"), list):
                    validated = self.validate_and_normalize(result["case_numbers"])
                    logger.info("LLM %s案号: %s", "成功提取" if validated else "未提取到有效", validated)
                    return validated

            logger.warning("LLM 返回格式不正确，尝试降级方案: %s...", content_text[:100])
            return self._extract_fallback(content_text)

        except json.JSONDecodeError as e:
            logger.warning("解析 LLM JSON 响应失败，尝试降级方案: %s", e)
            return self._extract_fallback(content_text)

    def validate_and_normalize(self, case_numbers: list[str]) -> list[str]:
        """验证案号格式有效性并规范化"""
        if not case_numbers:
            logger.debug("案号列表为空，无需验证")
            return []

        try:
            case_number_svc = self.case_number_service
            logger.info("开始验证 %s 个案号", len(case_numbers))
            valid_numbers: list[str] = []
            seen: set[str] = set()

            for i, case_number in enumerate(case_numbers):
                normalized = self._normalize_single(case_number, i, case_number_svc)
                if not normalized:
                    continue
                if normalized in seen:
                    logger.debug("案号重复，跳过: %s", normalized)
                    continue
                # 简式案号若已有对应的带年份完整案号，则视为重复，保留完整版
                if self._is_yearless_subset(normalized, seen):
                    logger.debug("简式案号已有完整年份版本，跳过: %s", normalized)
                    continue
                valid_numbers.append(normalized)
                seen.add(normalized)

            logger.info("案号验证完成: 输入 %s 个，有效 %s 个", len(case_numbers), len(valid_numbers))
            return valid_numbers

        except Exception as e:
            logger.error("案号验证和规范化失败: %s", e)
            return []

    def _is_yearless_subset(self, candidate: str, existing: set[str]) -> bool:
        """判断候选简式案号是否已存在其带年份的完整版本。"""
        if "（" in candidate or "(" in candidate:
            return False
        # 完整版去掉年份前缀后应包含该简式（简式可能缺省省市前缀字符）
        for num in existing:
            m = re.match(r"^[（(]\d{4}[）)](.+)$", num)
            if m and m.group(1).endswith(candidate):
                return True
        return False

    def _normalize_single(self, case_number: str, idx: int, case_number_svc: Any) -> str | None:
        """规范化单个案号，返回规范化结果或 None"""
        standard_pattern = r"^\（\d{4}\）[^）]*?\w+\d+[^0-9]*?\d+号$"
        simple_pattern = r"^[^（）]*?\w+\d+[^0-9]*?\d+号$"

        try:
            if not case_number or not isinstance(case_number, str):
                logger.warning("案号 %s 无效（空值或非字符串）: %s", idx + 1, case_number)
                return None

            original = case_number.strip()
            if not original:
                return None

            # 极大文本不可能是案号，直接截断拒绝（防正则贪婪匹配误吞整段）
            if len(original) > 60:
                logger.warning("案号过长，跳过: 长度=%s，开头=%s...", len(original), original[:40])
                return None

            try:
                normalized = case_number_svc.normalize_case_number(original)
            except Exception as e:
                logger.warning("案号规范化失败: %s, 错误: %s", original, e)
                return None

            if not normalized:
                logger.warning("案号规范化后为空，跳过: %s", original)
                return None

            # 规范化后再检查长度（换行会被压缩，仍需保护）
            if len(normalized) > 60:
                logger.warning("案号过长，跳过: 长度=%s，开头=%s...", len(normalized), normalized[:40])
                return None

            # 排除「X月Y号」口语日期形态（如 12月30号、2025年12月30号）：
            # 此类候选能通过 simple_pattern 与数字组校验，但合法案号不含「月」
            if self.DATE_LIKE_MONTH_MARK in normalized:
                logger.warning("候选为日期形态（含「月」），跳过: %s -> %s", original, normalized)
                return None

            try:
                is_valid = (re.match(standard_pattern, normalized) or re.match(simple_pattern, normalized)) and (
                    len(re.findall(r"\d+", normalized)) >= 2
                )
            except re.error as e:
                logger.warning("案号格式验证失败: %s, 正则错误: %s", normalized, e)
                return None

            if is_valid:
                logger.debug("案号验证通过: %s -> %s", original, normalized)
                return normalized  # type: ignore
            else:
                logger.warning("案号格式不正确，跳过: %s -> %s", original, normalized)
                return None

        except Exception as e:
            logger.warning("处理案号 %s 时发生错误: %s, 错误: %s", idx + 1, case_number, e)
            return None

    def sync_to_case(self, case_id: int, case_numbers: list[str], sms_id: int) -> int:
        """同步案号到案件，检查案件中是否已存在该案号，不存在则写入。"""
        if not case_id:
            logger.warning("案件 ID 为空，无法同步案号")
            return 0

        if not case_numbers:
            logger.info("没有案号需要同步: Case ID=%s", case_id)
            return 0

        try:
            case_number_svc = self.case_number_service
            case_numbers_to_sync = self._deduplicate(case_numbers)
            if not case_numbers_to_sync:
                logger.info("去重后没有案号需要同步: Case ID=%s", case_id)
                return 0

            existing_numbers = self._get_existing_numbers(case_id, case_number_svc)
            if existing_numbers is None:
                return 0

            success_count = self._write_new_numbers(
                case_id, case_numbers_to_sync, existing_numbers, sms_id, case_number_svc
            )

            logger.info(
                "案号同步完成: SMS ID=%s, %s",
                sms_id,
                "成功写入"
                if success_count
                else "无新案号需要写入" + (f" {success_count} 个案号" if success_count else ""),
            )
            return success_count

        except Exception as e:
            logger.error("同步案号失败: Case ID=%s, SMS ID=%s, 错误: %s", case_id, sms_id, e)
            return 0

    def _get_existing_numbers(self, case_id: int, case_number_svc: Any) -> set[str] | None:
        """获取案件现有的规范化案号集合"""
        try:
            existing_case_numbers = self.case_service.get_case_numbers_by_case_internal(case_id)
            result: set[str] = set()
            for cn in existing_case_numbers:
                normalized = case_number_svc.normalize_case_number(cn)
                if normalized:
                    result.add(normalized)
            logger.info("案件现有案号数量: %s, Case ID=%s", len(result), case_id)
            return result
        except Exception as e:
            logger.error("获取案件现有案号失败: Case ID=%s, 错误: %s", case_id, e)
            return None

    def _write_new_numbers(
        self,
        case_id: int,
        case_numbers: list[str],
        existing: set[str],
        sms_id: int,
        case_number_svc: Any,
    ) -> int:
        """将不存在的案号写入案件，返回成功数量"""
        success_count = 0

        # 生产注入的 CaseNumberServiceAdapter 只有 create_number_internal，无 create_number
        create_number = getattr(case_number_svc, "create_number", None) or getattr(
            case_number_svc, "create_number_internal", None
        )
        if create_number is None:
            logger.warning("案号服务缺少 create_number/create_number_internal，跳过写入: Case ID=%s", case_id)
            return 0

        for case_number in case_numbers:
            normalized = case_number_svc.normalize_case_number(case_number)
            if not normalized:
                logger.warning("案号格式不正确，跳过: %s", case_number)
                continue

            if normalized in existing:
                logger.info("案号已存在，跳过: Case ID=%s, 案号=%s", case_id, normalized)
                continue

            try:
                create_number(
                    case_id=case_id,
                    number=normalized,
                    remarks=f"从法院短信自动提取 (SMS ID: {sms_id})",
                )
                logger.info("案号写入成功: Case ID=%s, 案号=%s", case_id, normalized)
                existing.add(normalized)
                success_count += 1
            except Exception as e:
                logger.error("案号写入失败: Case ID=%s, 案号=%s, 错误: %s", case_id, normalized, e)

        return success_count

    def _extract_fallback(self, response_text: str) -> list[str]:
        """
        降级方案：使用正则从响应中提取案号
        """
        if not response_text or not response_text.strip():
            logger.warning("降级方案：响应文本为空")
            return []

        try:
            logger.info("使用降级方案从响应中提取案号")
            found_numbers = self._regex_extract_numbers(response_text)

            if found_numbers:
                logger.info("降级方案原始提取结果: %s", found_numbers)
            else:
                logger.warning("降级方案未匹配到任何案号模式")

            validated = self.validate_and_normalize(found_numbers)
            logger.info("降级方案%s案号: %s", "成功提取" if validated else "未能提取到有效", validated)
            return validated

        except Exception as e:
            logger.error("降级方案提取案号失败: %s", e)
            return []

    def _regex_extract_numbers(self, text: str) -> list[str]:
        """使用正则从文本中提取候选案号"""
        patterns = [
            # 标准格式：(2026)粤0606民初88888号  —— 精确锚定数字+号，避免贪吃后续文字
            r"[（(](\d{4})[）)][^（()\n]{2,40}?\d{1,7}号",
            # 简化格式（无年份）：粤0606民初88888号 —— 法院代码数字组+案由字+序号数字组，紧凑捕获
            r"\d{2,5}[^0-9（）()\s]{1,15}\d{1,7}号",
        ]
        found: list[str] = []
        for i, pattern in enumerate(patterns):
            try:
                for match in re.finditer(pattern, text):
                    case_number = match.group(0).strip()
                    if not case_number:
                        continue
                    # 简化格式必须含案件类型特征字（初/终/执/破/辖/监），
                    # 否则「12月30号」这类口语日期会被当成案号
                    if i == 1 and not self.SIMPLE_CASE_TYPE_PATTERN.search(case_number):
                        logger.debug("简化格式候选缺少案件类型特征字，丢弃: %s", case_number)
                        continue
                    found.append(case_number)
                logger.debug("正则模式 %s 匹配到 %s 个结果", i + 1, len(found))
            except re.error as e:
                logger.warning("正则模式 %s 执行失败: %s", i + 1, e)
        return found

    def _deduplicate(self, case_numbers: list[str]) -> list[str]:
        """去重处理案号列表"""
        if not case_numbers:
            return []

        try:
            case_number_svc = self.case_number_service
            seen: set[str] = set()
            unique_numbers: list[str] = []

            for case_number in case_numbers:
                if not case_number or not isinstance(case_number, str):
                    continue
                normalized = case_number_svc.normalize_case_number(case_number.strip())
                if normalized and normalized not in seen:
                    unique_numbers.append(normalized)
                    seen.add(normalized)

            logger.debug("案号去重完成: 输入 %s 个，去重后 %s 个", len(case_numbers), len(unique_numbers))
            return unique_numbers

        except Exception as e:
            logger.error("案号去重失败: %s", e)
            return case_numbers
