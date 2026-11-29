"""结构守卫：``GET /agent/backends`` 的等待预算必须跨层对齐（后端冷启动 < 前端超时）。

背景
----
这条请求背后是 ``qodercli --list-models``：起进程 + 联网，2026-11-28 实测 **10～20s**。
后端肯等 20s、前端 ky 默认只等 10s → 浏览器先判死：用户看到「AI 清单没拉到」，后端
还在等一个没人收的结果。同一事故里刷新同步跑在请求路径上，**每个**切换器请求都陪跑
一次超时（修法见 ``apps/agent/backends/qoder_models.py`` 的模块 docstring）。

修完之后，两个预算分别落在两门语言里：

- 后端 ``qoder_models.COLD_WAIT_SECONDS`` —— 冷启动（一个清单都没有）时请求愿意等多久；
- 前端 ``frontend/src/features/copilot/api.ts`` 的 ``BACKENDS_TIMEOUT_MS`` —— ky 给这条
  请求多久。

它们之间**没有任何编译期或运行期耦合**：谁改一个、另一个不动，事故就原样回来。所以
这里用结构断言把两个数字锁成一条账：

1. ``COLD_WAIT_SECONDS`` 必须**短于** ``BACKENDS_TIMEOUT_MS``——否则前端先放弃，后端
   等多久都白等；
2. 还要留余量：``COLD_WAIT_MS <= BACKENDS_TIMEOUT_MS * 60%``——JSON 序列化、网络往返、
   前端事件循环的总开销要落在剩下的 40% 里；
3. ``DEFAULT_TIMEOUT_SECONDS > COLD_WAIT_SECONDS``，方向**故意相反**：后者的主人是
   **后台刷新**（已经不在请求路径上，没人在等它），实测 CLI 慢值 12～20s，超时必须明显
   宽于它，否则每次刷新都在边缘撞线、清单永远刷不新——那正是事故现场；
4. 端点调用处必须**显式**声明 ``timeout``：ky 默认只有 10s，漏写这一行等于悄悄回到事故
   现场（后端配得再好也救不了）。

为什么不 import ``qoder_models``
--------------------------------
它的 import 链会拉起 ``qoder_backend`` 等 Django 侧模块，而结构测试要在「没装 SDK、
不连库」的机器上也能跑。所以这里只读源码：后端常量用 ``ast`` 取（模块级字面量赋值），
前端常量用正则读（允许 ``15_000`` 这种下划线数字写法）。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[3]
REPO_ROOT = BACKEND_DIR.parent
QODER_MODELS = BACKEND_DIR / "apps" / "agent" / "backends" / "qoder_models.py"
FRONTEND_API = REPO_ROOT / "frontend" / "src" / "features" / "copilot" / "api.ts"

#: 冷启动等待最多能吃掉前端预算的几成。剩下的余量给序列化 + 网络 + 前端事件循环。
COLD_WAIT_BUDGET_RATIO = 0.6

#: 前端那条请求超时的定义（``BACKENDS_TIMEOUT_MS = 15_000``）。
_FRONTEND_TIMEOUT_RE = re.compile(r"BACKENDS_TIMEOUT_MS\s*=\s*(\d[\d_]*)")

#: 端点调用 + 它的实参。``[^)]*`` 够用：实参只有一个 ``{ timeout: ... }`` 字面对象，
#: 里面没有嵌套括号；而它一旦被删空，这里就只剩 ``api.get('agent/backends')``，下面
#: 的 ``timeout`` 断言立刻红。
_BACKENDS_CALL_RE = re.compile(r"api\.get\(\s*['\"]agent/backends['\"][^)]*\)")


def _rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _qoder_models_budget(name: str) -> float:
    """读 ``qoder_models`` 的模块级数字常量（只看源码，不 import、不连库）。

    只认**字面量**赋值：常量一旦改成读环境变量/函数调用，它就不再是「结构上可核对的
    单一来源」——那种改动必须连同本测试一起评审，不能让这里静默读到别的值。
    """
    tree = ast.parse(QODER_MODELS.read_text(encoding="utf-8"), filename=str(QODER_MODELS))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        else:
            continue
        if not any(isinstance(target, ast.Name) and target.id == name for target in targets):
            continue
        if isinstance(value, ast.Constant) and isinstance(value.value, (int, float)):
            return float(value.value)
        raise AssertionError(
            f"{_rel(QODER_MODELS)} 里的 {name} 不是数字字面量：把它写回 `{name} = <秒数>`"
            "（本守卫按 ast 读它），不要把等待预算改成运行时才求值的形式。"
        )
    raise AssertionError(
        f"在 {_rel(QODER_MODELS)} 里找不到模块级常量 {name}：把这项等待预算写成"
        f" `{name} = <秒数>`（本守卫按 ast 读它），不要删掉常量或改名后不更新本守卫。"
    )


def _frontend_timeout_ms() -> int:
    """读前端 ``BACKENDS_TIMEOUT_MS``（毫秒）。必须是**唯一**一处定义。"""
    matches = _FRONTEND_TIMEOUT_RE.findall(FRONTEND_API.read_text(encoding="utf-8"))
    assert len(matches) == 1, (
        f"{_rel(FRONTEND_API)} 里应恰好有一处 `BACKENDS_TIMEOUT_MS = <毫秒>` 定义，实际 {len(matches)} 处："
        "把这个数字收敛成一处——它是后端冷启动预算的上界，出现第二份就会有一份先被改。"
    )
    return int(matches[0].replace("_", ""))


@pytest.mark.unit
class TestResponseBudgetSingleSource:
    """跨层等待预算的单一账本（纯静态扫描：不 import 后端、不跑前端）。"""

    def test_cold_wait_stays_under_the_frontend_timeout(self) -> None:
        """① 后端冷启动等待必须短于前端请求超时。

        反过来的那一天（后端 20s / 前端 10s）就是 2026-11-28：浏览器先判死，后端等到
        的清单没有任何人收。
        """
        cold_wait_ms = _qoder_models_budget("COLD_WAIT_SECONDS") * 1000
        frontend_timeout_ms = _frontend_timeout_ms()

        assert cold_wait_ms < frontend_timeout_ms, (
            f"后端 COLD_WAIT_SECONDS={cold_wait_ms:.0f}ms 已不小于前端 "
            f"BACKENDS_TIMEOUT_MS={frontend_timeout_ms}ms：把 COLD_WAIT_SECONDS 降到 "
            f"BACKENDS_TIMEOUT_MS 以下并留出余量，或同步调大前端 {_rel(FRONTEND_API)} 的 "
            "BACKENDS_TIMEOUT_MS。"
        )

    def test_cold_wait_keeps_headroom_under_the_frontend_budget(self) -> None:
        """② 冷启动等待最多只能吃掉前端预算的 :data:`COLD_WAIT_BUDGET_RATIO`。

        卡在「刚好小于」也是一次事故：剩下的几百毫秒装不下序列化 + 网络 + 前端事件
        循环，表现是随机超时——最难查的那种。
        """
        cold_wait_ms = _qoder_models_budget("COLD_WAIT_SECONDS") * 1000
        frontend_timeout_ms = _frontend_timeout_ms()

        assert cold_wait_ms <= frontend_timeout_ms * COLD_WAIT_BUDGET_RATIO, (
            f"后端 COLD_WAIT_SECONDS={cold_wait_ms:.0f}ms 超过前端 "
            f"BACKENDS_TIMEOUT_MS={frontend_timeout_ms}ms 的 {COLD_WAIT_BUDGET_RATIO:.0%}："
            "把 COLD_WAIT_SECONDS 降到 BACKENDS_TIMEOUT_MS 的 60% 以下（余量留给序列化 + "
            f"网络 + 前端事件循环），或同步改前端 {_rel(FRONTEND_API)}。"
        )

    def test_background_timeout_stays_above_the_cold_wait(self) -> None:
        """③ ``DEFAULT_TIMEOUT_SECONDS > COLD_WAIT_SECONDS``——方向与 ①② 相反，故意的。

        两个数字管的是**不同**的事：

        - ``COLD_WAIT_SECONDS`` 是**请求路径**愿意等的上限，所以必须挤进前端那 15s；
        - ``DEFAULT_TIMEOUT_SECONDS`` 是**后台刷新**跑一次 ``--list-models`` 的上限，
          已经不在关键路径上（没人在等它），所以越宽越好：实测慢值 12～20s，压回
          15～20s 就会每次都在边缘撞线，清单永远刷不新。

        多数人看到两个超时会想把它们调成一致，这条断言就是拦那只手。
        """
        cold_wait = _qoder_models_budget("COLD_WAIT_SECONDS")
        default_timeout = _qoder_models_budget("DEFAULT_TIMEOUT_SECONDS")

        assert default_timeout > cold_wait, (
            f"DEFAULT_TIMEOUT_SECONDS（{default_timeout}s）必须大于 COLD_WAIT_SECONDS"
            f"（{cold_wait}s）：前者是后台刷新的上限，允许比请求预算慢（方向故意相反）；"
            "要缩短请求等待就改 COLD_WAIT_SECONDS，不要把后台刷新超时压到它下面"
            "（否则每次刷新都在 10～20s 的边缘超时，清单永远刷不新）。"
        )

    def test_backends_call_site_declares_its_timeout(self) -> None:
        """④ 端点调用处必须显式声明 ``timeout``。

        ky 默认只有 10s（见 ``api.ts`` 里 ``BACKENDS_TIMEOUT_MS`` 的注释）。在这条守卫
        出现之前，删掉这个参数不会让任何测试变红，只会让「后端配好 8s、前端 10s 兜底」
        重新变成「浏览器先判死」。
        """
        calls = _BACKENDS_CALL_RE.findall(FRONTEND_API.read_text(encoding="utf-8"))

        assert calls, (
            f"在 {_rel(FRONTEND_API)} 里找不到 `api.get('agent/backends', ...)` 调用："
            "端点改名后请同步本守卫的正则，不要删掉这条断言——它守的是「这条请求有显式超时」。"
        )
        without_timeout = [call for call in calls if "timeout" not in call]
        assert without_timeout == [], (
            "给 agent/backends 的请求显式写上 timeout（ky 默认只有 10s，漏写就回到"
            "「浏览器先判死」的事故现场）：" + "；".join(without_timeout)
        )
