"""内置法律与商业数据库知识库预设（MCP 工具源类型）。

让律所/律师开箱即可把不同的权威法律/商业数据库当成「知识库」配置给同窗的不同 Agent，
例如：
- Agent 1 配「威科先行（类案与法规）」+ 私有合规文档库
- Agent 2 配「聚法案例」或「北大法宝（外部 MCP）」+ 诉讼抗辩库
- Agent 1 配「企查查」，Agent 2 配「天眼查」做工商风险交叉核验

所有预设均以 ``builtin_key`` 幂等同步到 ``AgentKnowledgeBase``，用户可随时复用，
也可以新建指向外部 ``AgentMcpServer``（如北大法宝 MCP）的自定义数据源知识库。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BuiltinKbPreset:
    builtin_key: str
    name: str
    description: str
    tool_patterns: tuple[str, ...]
    provider_hint: str
    source_instructions: str


BUILTIN_KB_PRESETS: tuple[BuiltinKbPreset, ...] = (
    BuiltinKbPreset(
        builtin_key="weike_legal",
        name="威科先行（类案与法规）",
        description="优先通过威科先行检索类案裁判文书、现行法律法规与法条引用核验。",
        tool_patterns=(
            "create_research_task",
            "capability_search",
            "get_research_task",
            "list_research_results",
            "weike_advanced_search",
            "check_law_references",
            "verify_citations",
        ),
        provider_hint="weike",
        source_instructions=(
            "【绑定数据源：威科先行】你必须优先调用威科先行相关检索工具（capability_search / "
            "weike_advanced_search / create_research_task）获取法规与类案依据，并在结论中注明法条条号与案号。"
        ),
    ),
    BuiltinKbPreset(
        builtin_key="jufa_cases",
        name="聚法案例（类案数据库）",
        description="通过聚法案例库检索同案由判例、裁判要旨与法院倾向。",
        tool_patterns=("*jufa*", "verify_citations", "check_law_references"),
        provider_hint="jufa",
        source_instructions=(
            "【绑定数据源：聚法案例】你必须优先调用聚法（jufa_*）工具检索类案与裁判观点，"
            "引用案例时标明案号、审理法院与裁判年份。"
        ),
    ),
    BuiltinKbPreset(
        builtin_key="qichacha_enterprise",
        name="企查查（企业工商与风控）",
        description="绑定企查查通道查询企业工商、股权穿透、司法风险、失信与招投标信息。",
        tool_patterns=(
            "list_enterprise_providers",
            "search_companies",
            "get_company_profile",
            "get_company_risks",
            "get_company_shareholders",
            "get_company_personnel",
            "get_person_profile",
            "search_bidding_info",
        ),
        provider_hint="qichacha",
        source_instructions=(
            "【绑定数据源：企查查】调用企业信息查询工具（search_companies / get_company_profile / "
            'get_company_risks / get_company_shareholders 等）时，必须显式传参数 provider="qichacha"，'
            "并在回答中标注信息来源为企查查。"
        ),
    ),
    BuiltinKbPreset(
        builtin_key="tianyancha_enterprise",
        name="天眼查（企业工商与风控）",
        description="绑定天眼查通道查询企业工商、股东穿透、司法涉诉与经营异常，便于与企查查交叉比对。",
        tool_patterns=(
            "list_enterprise_providers",
            "search_companies",
            "get_company_profile",
            "get_company_risks",
            "get_company_shareholders",
            "get_company_personnel",
            "get_person_profile",
            "search_bidding_info",
        ),
        provider_hint="tianyancha",
        source_instructions=(
            "【绑定数据源：天眼查】调用企业信息查询工具（search_companies / get_company_profile / "
            'get_company_risks / get_company_shareholders 等）时，必须显式传参数 provider="tianyancha"，'
            "并在回答中标注信息来源为天眼查。"
        ),
    ),
    BuiltinKbPreset(
        builtin_key="firm_cases",
        name="本所案件卷宗库",
        description="限定检索本所案件档案、当事人信息、证据清单与案件日志。",
        tool_patterns=("*case*", "*party*", "*parties*", "*evidence*"),
        provider_hint="cases",
        source_instructions=(
            "【绑定数据源：本所案件卷宗库】立足本案卷宗材料、证据与当事人记录作答，所有事实陈述需指明出处。"
        ),
    ),
    BuiltinKbPreset(
        builtin_key="firm_contracts",
        name="本所合同与条款库",
        description="限定检索本所委托合同、补充协议、合同审查记录与文书模板。",
        tool_patterns=("*contract*", "*template*", "*document*"),
        provider_hint="contracts",
        source_instructions=(
            "【绑定数据源：本所合同与条款库】围绕合同原文、修订条款与所内标准模板进行分析，定位到具体条款号。"
        ),
    ),
    BuiltinKbPreset(
        builtin_key="foreign_law",
        name="东盟与域外法规库",
        description="限定检索东盟及涉外域外法律法规数据库。",
        tool_patterns=("*foreign_law*", "verify_citations"),
        provider_hint="foreign_law",
        source_instructions=(
            "【绑定数据源：东盟与域外法规库】优先调用域外法规工具检索并标明国别、法律名称与条文编号。"
        ),
    ),
)
