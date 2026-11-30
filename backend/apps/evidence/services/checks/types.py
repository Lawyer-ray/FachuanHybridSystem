"""体检规则共享的数据形状与类型别名。

**为什么单独一个模块**：`evidence_audit_service` 要调 `rules_pages` / `rules_text`，而那两个
规则模块又需要 `AuditRow`（原始行）与 `PageEntry` 的形状。原来靠 `if TYPE_CHECKING:` 反向
import 回 service 来标注，静态分析（CodeQL `py/cyclic-import`）仍然把它看成环：被引用的名字
定义在文件后半段，一旦 `rules_*` 先被导入就可能在定义之前被引用。

把形状抽到这里之后，依赖方向变成 `rules_* → types ← service` 的单向汇合，环从根上消失；
而且这些形状本来就不该由"编排者"拥有。
"""

from __future__ import annotations

from typing import Any, NamedTuple

#: 规则产出的原始行：`(item.order, item_id, code, severity, title, detail)`。
#: 先记行、出口统一转 finding，是因为排序要看 `item.order`，而 finding 对外只暴露 `item_id`。
AuditRow = tuple[int, int | None, str, str, str, str]


class PageEntry(NamedTuple):
    """参与页码体检的一条：条目序号、主键、页数、库里存的起止页。"""

    order: int
    item_id: int | None
    page_count: int
    page_start: Any
    page_end: Any
