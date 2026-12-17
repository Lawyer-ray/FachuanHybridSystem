"""文件路径 → 合同反查服务。

根据本地文件路径，反查关联的合同和律所OA案件编号。
查询链路：文件路径 → CaseFolderBinding / ContractFolderBinding → Contract → law_firm_oa_case_number
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from apps.core.exceptions import ValidationException
from apps.oa_filing.services.exceptions import OA_CASE_NUMBER_MISSING_MESSAGE

logger = logging.getLogger("apps.oa_filing.stamp_lookup")

# 最多向上查找的父目录层级
_MAX_PARENT_DEPTH = 6


@dataclass
class StampLookupResult:
    """反查结果。"""

    contract_id: int
    oa_case_number: str
    contract_name: str
    file_path: str


class StampLookupError(ValidationException):
    """文件路径反查失败。

    继承 ValidationException（HTTP 400）：反查失败是用户可修正的业务问题（路径为空 /
    越出绑定目录 / 合同缺律所 OA 案号），直接抛到 API 时必须给出可读 400，不能落到
    全局兜底 handler 变成 500「系统错误,请稍后重试」。仍是 StampLookupError，
    /lookup 端点保持「无权与未命中同款 404」的旧口径。
    """

    def __init__(self, message: str = "文件路径反查失败", code: str = "STAMP_LOOKUP_FAILED") -> None:
        super().__init__(message=message, code=code)


class OACaseNumberMissingError(StampLookupError):
    """命中了合同但合同没有 law_firm_oa_case_number，无法定位 OA 归档目录。"""

    def __init__(self, message: str = OA_CASE_NUMBER_MISSING_MESSAGE) -> None:
        super().__init__(message=message, code="OA_CASE_NUMBER_MISSING")


# 模块级服务函数（四层架构棘轮：Service 层不得用静态方法装饰器）
def lookup_by_file_path(file_path: str) -> StampLookupResult:
    """根据文件路径反查合同，返回 OA 案件编号等信息。

    查询策略：
    1. 取文件所在目录
    2. 生成该目录的所有父路径（最多 6 级）
    3. 用 IN 查询 CaseFolderBinding（优先，更具体）
    4. 回退到 ContractFolderBinding
    5. 都没有可用案号时：命中过合同但合同缺案号 → OACaseNumberMissingError（可读 400），
       否则 → StampLookupError

    安全审计 B-18：拒绝含 ``..`` 的输入，且命中绑定后强制
    ``resolve()`` 收敛在绑定目录内——防止 pathlib 不归一化 ``..``
    导致 set_input_files 上传任意文件外带。
    """
    from django.db.models.functions import Length

    from apps.cases.models.material import CaseFolderBinding
    from apps.contracts.models.folder_binding import ContractFolderBinding

    raw = str(file_path or "").strip()
    if not raw:
        raise StampLookupError("文件路径为空")
    if ".." in Path(raw).parts:
        raise StampLookupError("文件路径不允许包含 ..")

    file_dir = str(Path(raw).parent)
    parents = [str(p) for p in Path(file_dir).parents[:_MAX_PARENT_DEPTH]]
    parents.append(file_dir)

    def _resolved_under(candidate_dir: str, path: str) -> bool:
        try:
            resolved = Path(path).resolve()
            base = Path(candidate_dir).resolve()
        except OSError:
            return False
        return resolved == base or base in resolved.parents

    # 1. CaseFolderBinding（case 级别，更具体）
    # 嵌套绑定同时命中时取最深（路径最长）的一条，避免 DB 默认排序随机命中父目录绑定
    case_binding = (
        CaseFolderBinding.objects.filter(folder_path__in=parents)
        .select_related("case__contract")
        .order_by(Length("folder_path").desc(), "-id")
        .first()
    )
    if case_binding and case_binding.case and case_binding.case.contract:
        if not _resolved_under(case_binding.folder_path, raw):
            raise StampLookupError("文件路径越出绑定目录范围")
        contract = case_binding.case.contract
        if contract.law_firm_oa_case_number:
            logger.info(
                "CaseFolderBinding 命中: contract=%d, oa_no=%s",
                contract.id,
                contract.law_firm_oa_case_number,
            )
            return StampLookupResult(
                contract_id=contract.id,
                oa_case_number=contract.law_firm_oa_case_number,
                contract_name=contract.name or "",
                file_path=file_path,
            )
        # 案件级绑定已命中却缺案号：不得再回退合同级绑定，否则可能拿到另一合同的 OA 案号
        logger.info("命中案件文件夹绑定但合同缺律所 OA 案号: contract=%d", contract.id)
        raise OACaseNumberMissingError()

    # 2. ContractFolderBinding（contract 级别）
    contract_binding = (
        ContractFolderBinding.objects.filter(folder_path__in=parents)
        .select_related("contract")
        .order_by(Length("folder_path").desc(), "-id")
        .first()
    )
    if contract_binding and contract_binding.contract:
        if not _resolved_under(contract_binding.folder_path, raw):
            raise StampLookupError("文件路径越出绑定目录范围")
        contract = contract_binding.contract
        if contract.law_firm_oa_case_number:
            logger.info(
                "ContractFolderBinding 命中: contract=%d, oa_no=%s",
                contract.id,
                contract.law_firm_oa_case_number,
            )
            return StampLookupResult(
                contract_id=contract.id,
                oa_case_number=contract.law_firm_oa_case_number,
                contract_name=contract.name or "",
                file_path=file_path,
            )
        logger.info("命中文件夹绑定但合同缺律所 OA 案号: contract=%d", contract.id)
        raise OACaseNumberMissingError()

    raise StampLookupError(f"无法根据文件路径找到关联合同: {file_path}")
