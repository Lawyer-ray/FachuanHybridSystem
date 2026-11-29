"""画布在场名单：谁开着、谁走了、谁掉线了。

## 每条断言对应的真实后果

| 断言 | 不守会怎样 |
|---|---|
| 两人登记 → 名单两人 | 名单只留最后一人 → 头像条永远显示「1 人正在编辑」，多人协作是假的 |
| A 注销后名单剩 B，且 `is_open` 仍 True | 布尔键按「最后一人离开才清」；A 一关就把 B 的画布判成「没开」，之后的 AI 修订不再往 B 的画布重放 |
| 最后一人离开 → 名单空、`is_open` False | 布尔键不清 → 「画布开着」永远为真，每次写盘都白做一次重放 |
| 掉线成员读时剔除 | 只能靠 key 的 TTL 兜底：**任何一人**心跳就会续期，掉线的那个会永久钉在名单里 |

读改写丢更新是已知取舍（cache 没有 compare-and-set），不在这里断言；理由写在
`apps/doc_workspace/services/presence.py` 的模块 docstring 里。
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from apps.doc_workspace.services import presence

#: 用例专用坐标：别和开发机上真开着的画布撞同一个 cache key
KIND = "contract"
OWNER_ID = 900001
SUBPATH = "_pytest/presence-members.docx"


@pytest.fixture(autouse=True)
def _clean_presence() -> Iterator[None]:
    """用例结束清掉这份登记（cache 是进程/Redis 级共享的，不清会串到下一条）。"""
    yield
    presence.mark_closed(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH)


def _ids(items: list[dict[str, object]]) -> list[object]:
    return [item["user_id"] for item in items]


def test_two_members_are_listed() -> None:
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=1, user_name="张伟")
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=2, user_name="Somchai")

    items = presence.list_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH)

    assert _ids(items) == [1, 2]
    assert [item["name"] for item in items] == ["张伟", "Somchai"]
    assert presence.is_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH) is True


def test_one_leaving_keeps_the_others_canvas_open() -> None:
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=1, user_name="张伟")
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=2, user_name="Somchai")

    presence.mark_closed(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=1)

    assert _ids(presence.list_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH)) == [2]
    # 还有人在看：布尔键必须留着，否则 AI 写完盘不再往这块画布重放
    assert presence.is_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH) is True


def test_last_one_leaving_clears_the_open_flag() -> None:
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=1, user_name="张伟")
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=2, user_name="Somchai")

    presence.mark_closed(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=1)
    presence.mark_closed(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=2)

    assert presence.list_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH) == []
    assert presence.is_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH) is False


def test_stale_member_is_dropped_on_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """B 一直心跳、A 掉线：key 被 B 续着期，A 只能靠读时的 `at` 判定过期。"""
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(presence, "_now", lambda: clock["now"])

    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=1, user_name="张伟")
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=2, user_name="Somchai")

    clock["now"] += presence.PRESENCE_TTL_SECONDS + 1
    # 只有 B 还在心跳：整份状态被重写，但 A 那条的 `at` 还是旧的
    presence.mark_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH, user_id=2, user_name="Somchai")

    assert _ids(presence.list_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH)) == [2]
    assert presence.is_open(kind=KIND, owner_id=OWNER_ID, subpath=SUBPATH) is True
