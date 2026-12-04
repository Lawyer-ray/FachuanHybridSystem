"""演示主案 / 主合同 / 演示律师的**按语义取法**。

## 为什么要单独一个模块

`make match-demo-seed RESET=1` 会先删后建，于是所有自增 pk 全变（2026-12-04 实测：
案件 7 → 新的，合同 8 → 新的，法院短信 2 → 21）。而 `seed_demo_match_*` 那批「补终态」
命令当年是照着当时那套 pk 写的，写完就再没人跑过 RESET —— 一旦真要「彻底复原」，
它们会一个接一个 `CommandError`，而错误信息还写着「基线数据缺失」，看着像数据没铺好。

身份是**名字**（案件名 / 合同名 / 律师账号），pk 只是当时的巧合。这里只写一次，
各命令共用，别再各抄一份 `Contract.objects.filter(pk=8)`。
"""

from __future__ import annotations

from typing import Any


def resolve_demo_case() -> Any:
    """演示主案（按案件名）。找不到返回 None，由调用方决定报错文案。"""
    from apps.cases.models import Case

    from .seed_demo_litigation import CASE_NAME

    return Case.objects.filter(name=CASE_NAME).first()


def resolve_demo_contract() -> Any:
    """演示主合同（按合同名）。"""
    from apps.contracts.models import Contract

    from .seed_demo_litigation import CONTRACT_NAME

    return Contract.objects.filter(name=CONTRACT_NAME).first()


def resolve_demo_lawyer() -> Any:
    """演示律师（按账号）。"""
    from apps.organization.models import Lawyer

    from .seed_demo_litigation import LAWYER_USERNAME

    return Lawyer.objects.filter(username=LAWYER_USERNAME).first()


__all__ = ["resolve_demo_case", "resolve_demo_contract", "resolve_demo_lawyer"]
