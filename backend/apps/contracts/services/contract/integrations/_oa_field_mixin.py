"""OA 字段回填与凭据（``ContractOASyncService`` 的 手工字段保存 / 字段回填 / OA 凭据解析 / SSO 链接提取）。

从 ``contract_oa_sync_service.py`` 按子域拆出的 mixin，**方法体仍定义在宿主模块的语义下**：
本模块不持有任何业务名引用，一律经 ``self._host`` 回查 ``contract_oa_sync_service`` 的模块 globals。

.. important::
   在本文件里**禁止**直接写 ``Contract`` / ``ContractOASyncSession`` / ``timezone`` 等裸名——
   它们在本模块 globals 里不存在，会 ``NameError``；且测试 patch 的是**宿主模块的绑定位置**
   （``contract_oa_sync_service.Contract`` 等 7 处），只有经 ``self._host`` 回查才能命中。
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import transaction
from django.db.models import Q

from ._oa_service_contract import _OAServiceContract

if TYPE_CHECKING:
    from apps.oa_filing.services.oa_data_models import OAListCaseCandidate
from apps.contracts.models import Contract
from apps.organization.models import AccountCredential

logger = logging.getLogger(__name__)


class _OAFieldMixin(_OAServiceContract):
    """子域 mixin：具体方法见 ``contract_oa_sync_service.ContractOASyncService``。"""

    def save_manual_contract_oa_fields(self, *, updates: list[dict[str, Any]]) -> dict[str, Any]:  # pragma: no cover
        """手动保存合同 OA 字段。"""
        updated_count = 0
        errors: list[dict[str, str]] = []
        validate_url = URLValidator()

        # 收集所有需要更新的对象，最后用 bulk_update 批量写入
        contracts_to_update: list[dict[str, Any]] = []

        for row in updates:
            contract_id_raw = row.get("id", row.get("contract_id"))
            try:
                contract_id = int(str(contract_id_raw)) if contract_id_raw is not None else 0
            except (TypeError, ValueError):
                errors.append({"contract_id": str(contract_id_raw or ""), "message": "合同ID无效"})
                continue

            case_number = str(row.get("law_firm_oa_case_number") or "").strip()
            oa_url = str(row.get("law_firm_oa_url") or "").strip()

            if oa_url:
                try:
                    validate_url(oa_url)
                except ValidationError:
                    errors.append({"contract_id": str(contract_id), "message": "律所OA链接格式无效"})
                    continue

            # 缺键≠清空：只把 payload 里显式出现的 key 收进待写字段，否则只带一个字段的行会清掉另一列
            fields: dict[str, Any] = {}
            if "law_firm_oa_case_number" in row:
                fields["law_firm_oa_case_number"] = case_number or None
            if "law_firm_oa_url" in row:
                fields["law_firm_oa_url"] = oa_url
            if not fields:
                errors.append({"contract_id": str(contract_id), "message": "未提交需要保存的OA字段"})
                continue

            # 暂存待更新的字段值，在 bulk 查询后再赋值
            contracts_to_update.append({"_id": contract_id, "fields": fields})

        if contracts_to_update:
            # 批量查询所有涉及的合同
            id_set = {item["_id"] for item in contracts_to_update}
            contract_map = {c.id: c for c in self._host.Contract.objects.filter(id__in=id_set)}
            found_ids: set[int] = set()

            for item in contracts_to_update:
                cid = item["_id"]
                contract_obj = contract_map.get(cid)
                if contract_obj is None:
                    errors.append({"contract_id": str(cid), "message": "合同不存在"})
                    continue
                for field_name, value in item["fields"].items():
                    setattr(contract_obj, field_name, value)
                found_ids.add(cid)
                updated_count += 1

            # 按「该行实际提交的列」分组写入，绝不写这一行没提交的列
            if found_ids:
                grouped: dict[tuple[str, ...], list[Any]] = {}
                for item in contracts_to_update:
                    if item["_id"] in found_ids:
                        grouped.setdefault(tuple(sorted(item["fields"])), []).append(contract_map[item["_id"]])
                with transaction.atomic():
                    for field_names, objs in grouped.items():
                        self._host.Contract.objects.bulk_update(objs, list(field_names))

        return {
            "updated_count": updated_count,
            "error_count": len(errors),
            "errors": errors,
            "remaining_contracts": self.list_missing_oa_contracts(),
        }

    def backfill_contract_oa_fields(self, *, contract_id: int, case_no: str, oa_url: str, guid: str) -> bool:
        """把 OA 侧查到的 案号 / 详情链接 / 律所ID 写回合同，**只填空**。

        机器人的唯一落库入口：守卫条件（案号为 NULL / 空串 / "None"）与 UPDATE
        同处一条 SQL，已有案号的合同整行不匹配 → 返回 False，三个字段一个都不动。
        这样并发两次回填（或人工刚填完机器人后到）不会互相覆盖。
        """
        normalized_case_no = str(case_no or "").strip() or None
        if not normalized_case_no:
            # 没有案号就没有可回填的东西：写 url/guid 会把合同留在「半填」状态，
            # 下次仍被 `_build_missing_contract_queryset` 捞出来重扫，白白多打一轮 OA。
            return False
        normalized_url = str(oa_url or "").strip()
        normalized_guid = str(guid or "").strip().lower() or None
        with transaction.atomic():
            # 「空」三种存法都要算空：NULL / 空串 / 历史脏数据写入的字符串 "None"。
            updated = (
                self._host.Contract.objects.filter(id=contract_id)
                .filter(
                    Q(law_firm_oa_case_number__isnull=True)
                    | Q(law_firm_oa_case_number="")
                    | Q(law_firm_oa_case_number="None")
                )
                .update(
                    law_firm_oa_case_number=normalized_case_no,
                    law_firm_oa_url=normalized_url,
                    law_firm_oa_guid=normalized_guid,
                )
            )
        return bool(updated)

    def _fill_contract_oa_fields(
        self, *, contract: Contract, candidate: OAListCaseCandidate
    ) -> bool:  # pragma: no cover
        """把唯一命中的候选案卷写回合同（同步流程用），守卫与归一全部复用公开入口。"""
        return self.backfill_contract_oa_fields(
            contract_id=int(contract.id),
            case_no=str(candidate.case_no or ""),
            oa_url=str(candidate.detail_url or ""),
            guid=str(candidate.keyid or ""),
        )

    def _resolve_oa_credential(self, *, lawyer_id: int | None) -> AccountCredential:
        from apps.oa_filing.services.oa_firm_registry import SUPPORTED_SITES
        from apps.organization.models import AccountCredential

        if lawyer_id is None:
            raise RuntimeError("当前用户无效，无法获取OA凭证")

        credential = (
            AccountCredential.objects.filter(
                site_name__in=SUPPORTED_SITES,
                lawyer_id=lawyer_id,
            )
            .order_by("-last_login_success_at", "-id")
            .first()
        )
        if credential is None:
            raise RuntimeError("未找到 OA 账号，请先在账号密码中配置")
        return credential

    def _extract_sso_login_url(self, text: str) -> str:
        message = str(text or "")
        if "access.jtn.com" not in message:
            return ""
        url_match = re.search(r"https://access\.jtn\.com/[^\s\"'<>]+", message)
        if url_match:
            return str(url_match.group(0)).strip()
        return "https://access.jtn.com/login"
