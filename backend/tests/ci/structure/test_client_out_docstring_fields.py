"""`ClientOut` 的 docstring 只能提起真实存在的出参字段。

## 为什么需要这条结构测试

`ClientOut` 的 docstring 原样进 OpenAPI 的 description（`backend/openapi.json`），
再经 `openapi-typescript` 落进 `frontend/src/types/api-schema.d.ts`——它是前端与 MCP
实际读取的公开契约面，不是私有注释。出参键本身由 `Meta.fields` 与显式注解字段决定，
Ninja 只按这些键序列化，所以 docstring 里多写一个键，就是给消费方承诺一个**永远拿不到**
的字段，而 TS 与 OpenAPI 都不会报错（2026-12 当事人 360 扩字段时 `archived_at` 已随
`apps/client/migrations/0021_remove_client_archived_at.py` 删除，docstring 却仍把它
列在出参清单里）。

## 判据

docstring 里出现的 snake_case 标识符（字段命名形状）必须都在 `ClientOut.model_fields` 里。
"""

from __future__ import annotations

import re

from apps.client.schemas.client_schemas import ClientOut

#: 字段命名形状：至少一个下划线的小写下划线标识符（`archived_at` / `case_count` …）。
_SNAKE_CASE_IDENTIFIER_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")


def test_client_out_docstring_only_names_declared_fields() -> None:
    """docstring 承诺的每个字段键都必须能从 ``ClientOut.model_fields`` 取到。"""
    mentioned = set(_SNAKE_CASE_IDENTIFIER_RE.findall(ClientOut.__doc__ or ""))
    missing = sorted(mentioned - set(ClientOut.model_fields))
    assert not missing, f"ClientOut docstring 提起的字段不是出参键（会被消费方当成公开契约）：{missing}"
