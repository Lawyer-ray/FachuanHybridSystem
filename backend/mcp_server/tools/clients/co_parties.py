"""客户对手方 / 变更历史 MCP tools。

律师在当事人 360 上的两个高频问题——「这人跟谁打过官司」「这个人之前改过什么」——
后端都有专门端点（``co-parties`` / ``history``），此前没有暴露给 agent，
模型只能自己拼 list_contracts + get_contract 逐个翻当事人，既慢又容易漏。
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_server.client import client


def get_client_co_parties(client_id: Annotated[int, Field(description="客户 ID", ge=1)]) -> dict[str, Any]:
    """这人跟谁打过官司（同项目里的对方当事人，按合作次数降序）。

    回答「这个人都跟谁对过庭」「这个人和哪家公司反复打官司」用它，比逐个查合同
    的当事人准确得多：后端已按「同一合同里的 OPPOSING 当事人」聚合、同一人合并成
    一条，``shared_contract_count`` 是共同合同数，``last_contract_name``/``last_at``
    是最近的那一份合同，不会因为翻页或漏合同而少算。

    Args:
        client_id: 客户 ID。

    Returns:
        ``{"items": [{id, name, client_type, client_type_label, is_our_client,
        shared_contract_count, last_contract_id, last_contract_name, last_at}]}``
        （``id`` 是对方当事人的客户 ID，不是合同 ID）。
    """
    return client.get(f"/client/clients/{client_id}/co-parties")  # type: ignore[no-any-return]


def get_client_history(
    client_id: Annotated[int, Field(description="客户 ID", ge=1)],
    page: Annotated[int, Field(description="历史明细页码(默认第 1 页,每页 20 条)", ge=1)] = 1,
) -> dict[str, Any]:
    """这个人的字段级变更历史（谁在什么时候改了什么）。

    回答「这个客户的电话是谁改的」「上次改身份证号是什么时候」用它：每条形如
    ``{at, user, action, field, field_label, old_value, new_value}``，即一条字段级
    改动，而不是整条记录的快照。

    Args:
        client_id: 客户 ID。
        page: 历史明细页码，默认第 1 页；每页 20 条，``total`` 是明细总条数。

    Returns:
        ``{"items": [...], "total": int}``（``total`` 是明细总条数，不是页数）。
    """
    return client.get(  # type: ignore[no-any-return]
        f"/client/clients/{client_id}/history",
        params={"page": page},
    )
