"""当事人对手方（co-party）查询端口。

封装对 contracts 模块 ``ContractParty`` 的依赖，供 client Service 层聚合
「这人跟谁打过官司」时调用——Service 层不跨模块导入 Model（见
``docs/harness/backend/four-layer.md``）。
"""

from __future__ import annotations

from typing import Any, Protocol


class CoPartyPort(Protocol):
    """与当事人同合同的对手方原始行查询端口。"""

    def list_co_party_rows(self, *, client_id: int, user: Any | None = None) -> list[dict[str, Any]]:
        """返回与 ``client_id`` 出现在同一合同、且身份为对方当事人（OPPOSING）的原始行。

        一行 = 一个 (合同, 对手方) 对：未按对手方合并、未排序。
        传入 ``user`` 时只保留该用户可见合同（``ContractAccessPolicy``）下的行；
        ``user=None`` 为内部上下文，不设防（与 ``RelatedItemsAdapter`` 同口径）。
        合并成「一人一行」、计数与取最近合同由 ``ClientCoPartyService`` 负责。
        """
        ...
