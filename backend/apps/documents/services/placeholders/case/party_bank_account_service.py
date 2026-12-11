"""我方当事人银行账户占位符服务。

数据源是**财产线索**（`PropertyClue`，`clue_type=bank`），不是客户表字段：
账户信息本来就挂在客户名下、在 `ClientAdmin` 的 `PropertyClueInline` 里录入，
再给 `Client` 加三个列只会多一份要同步的真值。

`PropertyClue.content` 是自由文本，线上实测至少三种写法（都要吃得下）：

    "开户银行（网点）： 中国农业银行佛山某支行\n账号： 6222 0000 0000 0000\n户名： 某某"
    "中国邮政储蓄银行某营业所\n6222100000000000"
    "1.被申请人的银行账户\n(1)户名：某某\n(2)银行名称：招商银行某分行\n(3)银行账号：6222 3000 0000 0000"

解析不出来就返回空串：调用方（`FillingService`）会把空值计入 `fallback_count`，
不会假装填成功。
"""

from __future__ import annotations

import logging
import re
from typing import Any, ClassVar

from apps.documents.services.placeholders.base import BasePlaceholderService
from apps.documents.services.placeholders.registry import PlaceholderRegistry

logger = logging.getLogger(__name__)

KEY_BANK_NAME = "案件我方当事人开户行"
KEY_ACCOUNT_NO = "案件我方当事人银行账号"
KEY_ACCOUNT_NAME = "案件我方当事人银行户名"

#: 行首编号：`1.` `2、` `(1)` `（1）` `①`
_LINE_NUMBER_PREFIX = re.compile(r"^\s*(?:\(?\d+\)?[.、．)）]|[①-⑳])\s*")

#: 字段标签（按优先级：先户名，再开户行，最后账号——「账户名」不能被「账户」抢走）
_LABEL_ACCOUNT_NAME = re.compile(r"^(?:户名|账户名|账户名称|收款人|收款单位|开户名称)")
_LABEL_BANK_NAME = re.compile(r"^(?:开户行|开户银行|银行名称|开户网点|支行名称|开户机构)")
_LABEL_ACCOUNT_NO = re.compile(r"^(?:银行账号|账号|帐号|卡号|账户号码|账户)")

#: 无标签时认「具体网点」而不是「银行」二字：`1.某人的银行账户` 这种小标题含「银行」，
#: 却没有任何网点信息，把它当开户行会写进法院表。
_BANK_BRANCH_WORDS = ("支行", "营业所", "分行", "分理处", "信用社", "储蓄所")
_DIGITS = re.compile(r"[\d\s\-]{8,}")


def _strip_label(line: str) -> tuple[str, str]:
    """拆出 `标签` 与 `值`；没有标签时返回 ("", 整行)。"""
    for sep in ("：", ":"):
        if sep in line:
            head, _, tail = line.partition(sep)
            return head.strip(), tail.strip()
    return "", line.strip()


def _digits_only(value: str) -> str:
    """账号去掉分隔空格（`6222 0000 …` 是银行常见写法，落进文书里要连写）。"""
    compact = re.sub(r"\s+", "", value)
    return compact if compact.isdigit() else value


def parse_bank_clue(content: str) -> dict[str, str]:
    """从一条财产线索正文里解析出 `{bank_name, account_no, account_name}`。

    解析不到某项就留空 —— 宁可让下游看见「没有」，也不猜一个像账户的东西写进法院表。
    """
    result: dict[str, str] = {"bank_name": "", "account_no": "", "account_name": ""}
    if not content:
        return result

    for raw_line in str(content).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line: str = _LINE_NUMBER_PREFIX.sub("", raw_line).strip()
        if not line:
            continue
        label, value = _strip_label(line)

        if label:
            if _LABEL_ACCOUNT_NAME.match(label):
                result["account_name"] = result["account_name"] or value
            elif _LABEL_BANK_NAME.match(label):
                result["bank_name"] = result["bank_name"] or value
            elif _LABEL_ACCOUNT_NO.match(label):
                result["account_no"] = result["account_no"] or _digits_only(value)
            continue

        # 无标签：按形状猜（纯账号 / 含银行字样）
        if line.isdigit() and len(line) >= 8:
            result["account_no"] = result["account_no"] or line
        elif _DIGITS.fullmatch(line) and len(re.sub(r"\D", "", line)) >= 8:
            result["account_no"] = result["account_no"] or _digits_only(line)
        elif any(word in line for word in _BANK_BRANCH_WORDS) and not result["bank_name"]:
            result["bank_name"] = line

    return result


@PlaceholderRegistry.register
class OurPartyBankAccountPlaceholderService(BasePlaceholderService):
    """我方当事人银行账户（开户行 / 账号 / 户名）"""

    name: str = "our_party_bank_account_placeholder_service"
    display_name: str = "案件我方当事人银行账户"
    description: str = "从财产线索（clue_type=bank）解析我方当事人的开户行、账号、户名"
    category: str = "case"
    placeholder_keys: ClassVar = [KEY_BANK_NAME, KEY_ACCOUNT_NO, KEY_ACCOUNT_NAME]
    placeholder_metadata: ClassVar = {
        KEY_BANK_NAME: {
            "display_name": "开户行",
            "description": "财产线索中我方当事人的开户银行（网点）",
            "example_value": "中国农业银行某支行",
        },
        KEY_ACCOUNT_NO: {
            "display_name": "银行账号",
            "description": "财产线索中我方当事人的银行账号（去空格连写）",
            "example_value": "6222********0000",
        },
        KEY_ACCOUNT_NAME: {
            "display_name": "银行户名",
            "description": "财产线索中我方当事人的账户户名",
            "example_value": "某建材有限公司",
        },
    }

    def generate(self, context_data: dict[str, Any]) -> dict[str, Any]:
        case = context_data.get("case")
        case_id: int | None = context_data.get("case_id") or getattr(case, "id", None)
        if case_id is None and case is None:
            return dict.fromkeys(self.placeholder_keys, "")

        for client_id in self._our_client_ids(case, case_id):
            parsed = self._first_parsable_clue(client_id)
            if parsed is not None:
                return {
                    KEY_BANK_NAME: parsed["bank_name"],
                    KEY_ACCOUNT_NO: parsed["account_no"],
                    KEY_ACCOUNT_NAME: parsed["account_name"],
                }
        return dict.fromkeys(self.placeholder_keys, "")

    def _our_client_ids(self, case: Any, case_id: int | None) -> list[int]:
        """本案我方当事人（原告/申请人一侧）的客户 id，按当事人顺序。"""
        parties: list[Any]
        if case is not None and hasattr(case, "parties"):
            parties = list(case.parties.select_related("client").order_by("id"))
        else:
            if case_id is None:
                return []
            from apps.cases.models import CaseParty

            parties = list(CaseParty.objects.filter(case_id=case_id).select_related("client").order_by("id"))

        client_ids: list[int] = []
        for party in parties:
            client = getattr(party, "client", None)
            if client is None or not getattr(client, "is_our_client", False):
                continue
            cid = getattr(client, "id", None)
            if cid and cid not in client_ids:
                client_ids.append(cid)
        return client_ids

    def _first_parsable_clue(self, client_id: int) -> dict[str, str] | None:
        """取该客户第一条能解析出东西的银行线索。

        一张法院表只填一个账户，多个账户时不猜：按线索 id 升序取第一条，
        其余的交给人工 —— 写错账号比写不上更糟。
        """
        from apps.client.models import PropertyClue

        clues = list(PropertyClue.objects.filter(client_id=client_id, clue_type=PropertyClue.BANK).order_by("id"))
        for clue in clues:
            parsed = parse_bank_clue(clue.content or "")
            if parsed["account_no"] or parsed["bank_name"] or parsed["account_name"]:
                if len(clues) > 1:
                    logger.info(
                        "我方当事人有多条银行线索，取第一条: client_id=%d, clue_id=%d, total=%d",
                        client_id,
                        clue.id,
                        len(clues),
                    )
                return parsed
        return None
