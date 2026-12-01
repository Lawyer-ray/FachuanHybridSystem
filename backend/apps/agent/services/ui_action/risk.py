"""UI 动作风险档的类型定义（叶子模块）。

为何单独一个文件：`manifest` 运行时要 import `policy`（用 `effective_risk` 派生
`CONFIRM_ACTION_NAMES`），而 `policy` 需要这个类型做注解 —— 两边互相 import 会被
CodeQL 判成 `py/unsafe-cyclic-import`。把纯类型别名下沉到不依赖任何兄弟模块的
叶子文件，两边都 import 它，环就断了（运行时行为不变）。
"""

from __future__ import annotations

from typing import Literal

UiActionRisk = Literal["safe", "confirm", "guarded"]
