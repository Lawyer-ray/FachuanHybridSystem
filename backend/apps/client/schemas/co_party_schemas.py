"""当事人对手方（co-party）Schema。"""

from __future__ import annotations

from datetime import date

from ninja import Schema


class CoPartyOut(Schema):
    """对手方行（``GET /client/clients/{id}/co-parties``）。

    ``id`` 是**对方当事人**（Client）的 id，不是合同 id。
    ``shared_contract_count`` 是双方共同出现的合同数；``last_contract_*`` 与 ``last_at``
    取其中最近的一份合同（``last_at`` = 合同 ``specified_date``，缺失回退 ``created_at`` 的本地日期）。
    """

    id: int
    name: str
    client_type: str
    client_type_label: str
    is_our_client: bool
    shared_contract_count: int
    last_contract_id: int
    last_contract_name: str
    last_at: date


class CoPartyListOut(Schema):
    """对手方列表信封（``GET /client/clients/{id}/co-parties``）。

    不分页：当事人 360 一屏展示全部对手方，故不设 ``total``（等于 ``len(items)``）。
    """

    items: list[CoPartyOut]
