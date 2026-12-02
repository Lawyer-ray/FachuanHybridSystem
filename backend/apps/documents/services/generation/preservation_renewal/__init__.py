"""续封申请书生成域。

分层（依赖方向单向，下层不知道上层存在）：

    schema.py       数据契约（纯 pydantic，零依赖）
    term_rules.py   期限/到期日算术（纯函数）
    party_format.py 当事人段落格式化（纯函数，返回行列表）
    render.py       契约 → docx bytes（逐段写，版式精确到行）
    llm_select.py   选哪个 LLMProvider（「律所」开头优先）
    facts.py        「事实和理由」正文：LLM 措辞 + 数字白名单校验 + 模板兜底
    extractor.py    上传文件 → 文本 → LLM 结构化抽取 → 契约对象

API 层（``apps/documents/api/preservation_renewal_api.py``）是唯一的组合根：
它按 ``extractor → facts → render`` 顺序调用，所以 ``extractor`` 不 import ``facts``，
两者可以各改各的。

对外只暴露契约与顶层服务，不要 ``from .term_rules import *`` 这类通配导出。
"""

from __future__ import annotations

from .schema import CourtContact, Measure, Person, RenewalDraft

__all__ = ["CourtContact", "Measure", "Person", "RenewalDraft"]
