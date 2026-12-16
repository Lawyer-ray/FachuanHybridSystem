"""归档分类器 - 文件夹扫描场景下的归档清单项匹配和工作日志建议。

根据文件名/文件夹路径关键词将扫描到的 PDF/docx 匹配到归档清单项，
并从日期前缀子目录名（YYYY.MM.DD-事项名）生成律师工作日志建议。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from django.db import DatabaseError

from apps.contracts.services.archive.category_mapping import get_archive_category
from apps.contracts.services.archive.constants import ARCHIVE_CHECKLIST

logger = logging.getLogger(__name__)

# ============================================================
# 学习规则加载（JSON 数据文件，模块级缓存）
# ============================================================
# 安全审计（2026Q4）：原实现把 DB 规则用 f-string 拼接成 Python 源码写入
# _learned_rules.py，再 importlib.reload 执行。filename_keyword 未经转义即可
# 逃逸字符串字面量，形成"数据 → 可执行代码"的注入（管理员触发导出即 RCE），
# 且该文件被 git 跟踪，payload 可随 commit 分发并在下次导入时自动执行；
# 含引号的关键词还会生成畸形源码，SyntaxError 穿透 except 导致全站 DoS。
# 现改为 JSON 数据文件 + json.loads：数据永远是数据，不会被解释执行。
_LEARNED_CODE_RULES: dict[str, dict[str, list[str]]] = {}


def _load_learned_rules_from_json() -> dict[str, dict[str, list[str]]]:
    """从 _learned_rules.json 读取学习规则；文件缺失或内容非法时返回 {}。"""
    import json

    from ._learned_rules_json_path import LEARNED_RULES_JSON_PATH

    try:
        raw = LEARNED_RULES_JSON_PATH.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        # 非法 JSON 只降级为空规则，绝不让异常穿透到调用方（原实现的
        # SyntaxError 穿透曾导致全站 DoS）。
        logger.warning("learned_rules_json_invalid", extra={"path": str(LEARNED_RULES_JSON_PATH)})
        return {}
    if not isinstance(data, dict):
        logger.warning("learned_rules_json_not_object", extra={"path": str(LEARNED_RULES_JSON_PATH)})
        return {}
    return _normalize_learned_rules(data)


def _normalize_learned_rules(data: Any) -> dict[str, dict[str, list[str]]]:
    """把不可信的 JSON 结构收敛成 dict[str, dict[str, list[str]]]。

    JSON 里可能出现任意层级/类型（手工编辑、旧版本文件），此处逐层校验，
    跳过不合法的片段而不是抛异常。
    """
    normalized: dict[str, dict[str, list[str]]] = {}
    if not isinstance(data, dict):
        return normalized
    for cat, code_map in data.items():
        if not isinstance(cat, str) or not isinstance(code_map, dict):
            continue
        target = normalized.setdefault(cat, {})
        for code, keywords in code_map.items():
            if not isinstance(code, str) or not isinstance(keywords, list):
                continue
            target[code] = [kw for kw in keywords if isinstance(kw, str)]
    return normalized


def reload_learned_code_rules() -> None:
    """重新加载学习规则（导出后调用，使当前进程立即生效）。"""
    global _LEARNED_CODE_RULES
    _LEARNED_CODE_RULES = _load_learned_rules_from_json()
    logger.info(
        "learned_code_rules_reloaded",
        extra={"rule_count": sum(len(kws) for d in _LEARNED_CODE_RULES.values() for kws in d.values())},
    )


# 模块导入即加载：新 worker 进程不能等到导出动作才拥有代码学习规则
_LEARNED_CODE_RULES = _load_learned_rules_from_json()


# ============================================================
# 跳过规则 - 以下关键词命中的文件不导入
# ============================================================
_SKIP_KEYWORDS: tuple[str, ...] = (
    "退费账户确认书",
    "退费账户",
    "收款确认书",
    "收取执行款",
    "拍卖通知",
    "分配方案",
    "顺丰单",
    "快递单",
    "诉讼材料接收表",
    "送达地址确认书",
    "诉讼费退费",
    "退费申请",
    "开户许可证",
    "银行卡",
    "保全费发票",
    "担保费发票",
)

# ============================================================
# 文件夹路径关键词 → archive_item_code 映射
# ============================================================
# 匹配时，对归档分类对应的清单项中 source="case" 的条目进行关键词匹配。
# 优先匹配更具体的（列表靠前的优先），命中即返回。
# ============================================================
_FOLDER_KEYWORD_TO_ARCHIVE_CODE: dict[str, dict[str, list[str]]] = {
    # non_litigation
    "non_litigation": {
        "nl_12": ["授权委托", "委托授权", "所函", "律师证", "执业证"],
        "nl_4": ["合同", "委托合同", "风险告知"],  # 合同文件夹
        "nl_5": ["发票", "收费凭证", "缴费"],  # 发票文件夹
        "nl_8": ["律师函", "法律意见"],
        "nl_9": ["修订版", "批注版", "律师修订"],
    },
    # litigation
    "litigation": {
        "lt_20": ["授权委托", "委托授权", "所函", "律师证", "执业证"],
        "lt_4": ["委托合同", "风险告知", "框架合同"],  # 合同文件夹（不含泛化的"合同"）
        "lt_5": [
            "发票",
            "收费凭证",
            "缴费单",
            "缴费凭证",
        ],  # 发票文件夹（不用泛化「缴费」，避免吞掉 lt_11「缴费通知」）
        "lt_7": ["起诉状", "起诉书", "上诉状", "上诉书", "答辩状", "答辩书", "执行申请"],
        "lt_8": ["阅卷"],
        "lt_9": ["会见当事人", "会见笔录", "谈话笔录", "询问笔录"],
        "lt_11": [
            "财产保全",
            "诉讼保全",
            "证据保全",
            "先行给付",
            "取保候审",
            "查封清单",
            "缴费通知",
            "诉前调解告知",
            "受理通知书",
            "交费通知",
            "交费清单",
            "告知书",
            "保全裁定",
            "查封裁定",
        ],
        "lt_14": ["开庭通知", "出庭通知", "传票"],
        "lt_15": ["代理词", "代理意见"],
        "lt_12": ["承办意见", "内部意见", "律师意见", "辩护意见"],
        "lt_13": ["集体讨论", "讨论记录"],
        "lt_16": ["庭审笔录", "开庭笔录", "审理笔录", "法庭调查笔录"],
        "lt_17": ["判决书", "裁定书", "调解书", "终本裁定", "执行裁定"],
        "lt_10": [
            "调查",
            "取证",
            "追加第三人",
            "网络查控",
            "催促执行",
            "中止执行",
            "申请律师调查令",
            "调查笔录",
            "限制高消费",
        ],
    },
    # criminal
    "criminal": {
        "cr_18": ["授权委托", "委托授权", "所函", "律师证", "执业证"],
        "cr_4": ["合同", "委托合同", "风险告知"],  # 合同文件夹
        "cr_5": ["发票", "收费凭证", "缴费"],  # 发票文件夹
        "cr_12": ["辩护词", "辩护意见", "代理词", "代理意见"],
        "cr_7": ["会见笔录", "会见被告人"],
        "cr_8": ["调查", "取证", "取保候审", "调查笔录"],
        "cr_11": ["起诉书", "起诉状", "上诉状", "上诉书", "不起诉申请"],
        "cr_9": ["承办意见", "内部意见"],
        "cr_10": ["集体讨论", "讨论记录"],
        "cr_13": ["开庭通知", "出庭通知", "传票"],
        "cr_14": ["裁定书", "判决书", "判决"],
        "cr_15": ["抗诉书"],  # 「上诉书」归 cr_11（与文件名映射一致），避免重复关键词永不可达
    },
}

# ============================================================
# 文件名关键词 → archive_item_code 映射
# ============================================================
_FILENAME_KEYWORD_TO_ARCHIVE_CODE: dict[str, dict[str, list[str]]] = {
    "non_litigation": {
        # 模板类：案卷封面/结案归档登记表/案卷目录/律师办案工作日记/办案小结
        # 这些是 source="template" 项，用户上传时文件名通常以模板名开头
        "nl_1": ["案卷封面"],
        "nl_2": ["结案归档登记表"],
        "nl_3": ["案卷目录"],
        "nl_6": ["律师办案工作日记"],
        "nl_11": ["办案小结"],
        "nl_12": ["授权委托书", "所函", "律师证", "执业证", "法定代表人身份证明", "营业执照"],
        # nl_4 只匹配"委托合同/委托代理合同/风险告知书/法律顾问服务合同/专项服务合同"
        # 用户把业务合同（股权转让/借款/租赁/合作协议等）归到 nl_7
        "nl_4": [
            "委托合同",
            "委托代理合同",
            "风险告知书",
            "常年法律顾问服务合同",
            "专项法律事务服务合同",
            "专项咨询服务合同",
            "法律顾问服务合同",
            "项目结项确认协议",
            "结案确认书",
            "非诉合同",
            "非诉专项合同",
            "常法合同",
            "常法顾问合同",
            "顾问合同",
        ],
        "nl_5": ["发票", "收费凭证", "缴费单", "收据", "零收费情况说明"],
        # nl_7 匹配用户提供的业务合同/协议等材料（非委托合同）
        # nl_7 必须排在 nl_9（修订版/兜底）之前：含"修订版"的业务合同应归 nl_7
        "nl_7": [
            "股权转让合同",
            "股权转让协议",
            "借款合同",
            "租赁合同",
            "转租合同",
            "合作协议",
            "服务协议",
            "代运营服务合同",
            "销售合同",
            "承包合同",
            "托管合同",
            "消防改造工程合同",
            "采购合同",
            "业务外包合同",
            "计量服务合同",
            "猎头服务合同",
            "广告制作安装合同",
            "销售授权书",
            "代收款委托书",
            "收款账号确认书",
            "债务承担保证书",
            "登记信息",
            "保密协议",
            "股权赠与协议",
            "免责协议",
            "终止协议",
            "解除劳动合同",
            "入股合作协议",
            "活动合同",
            "捐赠协议书",
            "承办合约",
            "联合培养",
            "代发合同",
            "年度合同",
            "安全预案合同",
            "服务合同",
            "劳务外包协议",
            "员工纪律",
            "还款协议",
            "聘任协议",
            "移交清单",
            "交接清单",
            "移交安全责任书",
        ],
        "nl_8": ["律师函", "法律意见书", "法律意见", "法律服务报告"],
        # nl_9 是兜底项：修订版/批注版/判决书/股东会决议等其它关联材料
        "nl_9": [
            "修订版",
            "批注版",
            "律师修订",
            "行政判决书",
            "税务",
            "股权架构",
            "调研表",
            "需求清单",
            "工作联系函",
            "法律风险防范",
            "合规整改",
            "股东会决议",
            "竞买公告",
            "风险提示",
            "劳务派遣协议",
            "挂名法定代表人",
        ],
        "nl_10": ["监督卡", "质量监督卡"],
    },
    "litigation": {
        "lt_20": ["授权委托书", "授权", "所函", "律师证", "执业证", "身份证", "营业执照", "法定代表人", "身份证明"],
        # lt_18 排在 lt_4 之前：避免"办案服务质量监督卡_合同正本..."被 lt_4 的"合同正本"抢先匹配
        # 注意：只匹配"办案服务质量监督卡"（带前缀），不匹配泛化的"监督卡"，
        # 因为"合同正本与律师办案服务质量监督卡"是合同正本改名后的文件名，应归 lt_4
        "lt_18": ["办案服务质量监督卡", "质量监督卡"],
        # lt_5 排在 lt_4 之前：避免案名中含"合同"（如"购房合同案"）的发票文件误匹配到委托合同
        "lt_5": ["发票", "收费凭证", "缴费单", "收据", "零收费情况说明"],  # 发票文件
        "lt_4": [
            "委托合同",
            "委托代理合同",
            "委托协议",
            "合同正本",
            "风险告知书",
            "盖章",
            "终止协议",
            "案件确认单",
            "框架合同",
        ],  # 合同文件
        "lt_7": [
            "起诉状",
            "起诉书",
            "上诉状",
            "上诉书",
            "答辩状",
            "答辩书",
            "执行申请书",
            "强制执行申请书",
            "续封申请",
            "仲裁申请书",
            "债权申报书",
            "案外人异议",
        ],
        "lt_8": ["阅卷笔录", "阅卷"],
        "lt_9": ["会见笔录", "会见当事人", "谈话笔录", "询问笔录"],
        # lt_16 排在 lt_10 之前：避免"法庭调查笔录"被 lt_10 的"调查笔录"抢先匹配
        "lt_16": ["庭审笔录", "开庭笔录", "审理笔录", "调解笔录", "法庭调查笔录"],
        # lt_12 排在 lt_15 之前：避免"代理意见"被 lt_15 的"代理词"抢先匹配
        "lt_12": ["辩护意见", "律师意见", "承办意见", "代理意见"],
        # lt_11 排在 lt_17 之前：避免"查封裁定/保全裁定"被 lt_17 的"裁定书"抢先匹配
        "lt_11": [
            "财产保全",
            "诉讼保全",
            "证据保全",
            "取保候审",
            "续封申请",
            "查封清单",
            "缴费通知",
            "诉前调解告知书",
            "受理通知书",
            "交费通知",
            "交费清单",
            "告知书",
            "保全裁定",
            "查封裁定",
            "保全通知",
            "保全清单",
            "合议庭组成人员通知书",
            "缴纳保全费通知书",
        ],
        "lt_14": ["传票", "开庭通知", "出庭通知", "开庭公告"],
        "lt_15": ["代理词"],
        "lt_17": [
            "判决书",
            "裁定书",
            "调解书",
            "终本裁定",
            "执行裁定",
            "解除查封",
            "撤诉裁定",
            "裁判文书生效证明",
            "复议决定书",
            "胜诉判决",
            "终本",
            "裁决结果",
            "生效证明",
        ],
        "lt_10": [
            "证据清单",
            "证据明细",
            "材料清单",
            "追加第三人",
            "网络查控",
            "催促执行",
            "中止执行",
            "调查令",
            "调查笔录",
            "限制高消费",
            "限制高消费申请书",
            "纳入失信被执行人名单",
            "公布不履行义务信息",
            "限制被执行人出境",
            "补充证据",
        ],
    },
    "criminal": {
        "cr_18": [
            "授权委托书",
            "授权",
            "所函",
            "律师证",
            "执业证",
            "身份证",
            "户口本",
            "法定代表人",
            "营业执照",
            "身份证明",
        ],
        # cr_5 排在 cr_4 之前：避免案名中含"合同"（如"合同诈骗案"）的发票文件误匹配到委托合同
        "cr_5": ["发票", "收费凭证", "缴费单", "收据"],  # 发票文件
        "cr_4": ["委托合同", "委托代理合同", "委托协议", "合同正本", "风险告知书"],  # 合同文件
        "cr_7": ["会见笔录", "会见被告人"],
        "cr_8": ["取保候审", "证据清单", "证据明细", "材料清单", "调查笔录"],
        # cr_11 排在 cr_15 之前：避免"上诉书"被 cr_15 抢先匹配
        "cr_11": ["起诉书", "起诉状", "不起诉申请", "上诉书"],
        "cr_12": ["辩护词", "辩护意见", "代理词"],
        "cr_13": ["传票", "开庭通知", "出庭通知"],
        "cr_14": ["判决书", "裁定书", "刑事判决"],
        "cr_15": ["抗诉书"],
    },
}

# ============================================================
# 证据材料文件夹关键词
# ============================================================
_EVIDENCE_FOLDER_KEYWORDS: tuple[str, ...] = ("主要证据材料", "证据材料", "证据目录")

# 证据文件夹下仅导入含以下关键词的文件
_EVIDENCE_FILENAME_KEYWORDS: tuple[str, ...] = ("证据明细", "证据清单")

# ============================================================
# 工作日志 - 动词补全
# ============================================================
# 已有动词列表（原文包含这些则不补全）
_EXISTING_VERBS: tuple[str, ...] = (
    "收到",
    "提交",
    "邮寄",
    "签名",
    "申请",
    "评估",
    "办理",
    "补交",
    "领取",
    "签收",
    "发送",
    "签署",
    "审核",
    "审查",
    "出具",
    "收到",
    "领取",
)

# 非诉（常法）默认动词
_NL_DEFAULT_VERB = "审核"

# 诉讼/刑事 - 语境推断（事项名 → 动词）
# 不在此映射中的事项名，默认补"提交"
_LITIGATION_VERB_MAP: dict[str, str] = {
    "开庭通知": "收到",
    "传票": "收到",
    "判决书": "收到",
    "裁定书": "收到",
    "调解书": "收到",
    "终本": "收到",
    "终本裁定": "收到",
    "执行裁定": "收到",
    "查封": "收到",
    "解封": "收到",
    "立案通知": "收到",
    "交费通知": "收到",
    # 法院来件类：反馈（执行反馈/法院反馈）、费通知（交保全费通知/缴费通知）是收到而非提交
    "反馈": "收到",
    "费通知": "收到",
    "开庭": "参加",
    "调解": "参加",
}

# 日期前缀子目录名正则
_DATE_FOLDER_PATTERN = re.compile(r"^(\d{4})[.\-](\d{2})[.\-](\d{2})\s*[-—\s]\s*(.+)$")


def classify_archive_material(
    *,
    filename: str,
    source_path: str,
    archive_category: str,
) -> dict[str, Any]:
    """将扫描到的文件匹配到归档清单项。

    Args:
        filename: 文件名（含扩展名）
        source_path: 文件完整路径
        archive_category: 归档分类（non_litigation / litigation / criminal）

    Returns:
        匹配结果字典，包含：
        - archive_item_code: 归档清单项编号，空字符串表示未匹配
        - archive_item_name: 归档清单项名称
        - category: MaterialCategory 值（case_material 或 skip）
        - confidence: 匹配置信度
        - reason: 匹配原因
        - is_evidence_folder: 是否在证据材料文件夹中
    """
    normalized_filename = _normalize_for_match(filename)
    normalized_path = _normalize_for_match(source_path)

    # 1. 跳过规则
    for skip_kw in _SKIP_KEYWORDS:
        if _normalize_for_match(skip_kw) in normalized_filename:
            return {
                "archive_item_code": "",
                "archive_item_name": "跳过",
                "category": "skip",
                "confidence": 1.0,
                "reason": f"跳过规则命中：{skip_kw}",
                "is_evidence_folder": False,
            }

    # 2. 证据材料文件夹特殊筛选
    is_evidence_folder = any(_normalize_for_match(kw) in normalized_path for kw in _EVIDENCE_FOLDER_KEYWORDS)
    if is_evidence_folder:
        has_evidence_keyword = any(
            _normalize_for_match(kw) in normalized_filename for kw in _EVIDENCE_FILENAME_KEYWORDS
        )
        if not has_evidence_keyword:
            return {
                "archive_item_code": "",
                "archive_item_name": "跳过（证据材料仅导入证据清单/明细）",
                "category": "skip",
                "confidence": 1.0,
                "reason": "证据文件夹下非证据清单/明细文件，跳过",
                "is_evidence_folder": True,
            }
        # 证据清单/明细 → lt_10 / cr_8
        evidence_code = _get_evidence_code(archive_category)
        evidence_name = _get_item_name(archive_category, evidence_code)
        return {
            "archive_item_code": evidence_code,
            "archive_item_name": evidence_name,
            "category": "case_material",
            "confidence": 0.95,
            "reason": "证据文件夹下证据清单/明细文件",
            "is_evidence_folder": True,
        }

    # 3. 学习规则匹配（优先级高于硬编码规则）
    learned_result = _match_by_learned_rules(normalized_filename, archive_category)
    if learned_result:
        return {
            **learned_result,
            "is_evidence_folder": False,
        }

    # 4. 文件夹路径关键词匹配
    folder_result = _match_by_folder_keywords(normalized_path, archive_category)
    if folder_result:
        return {
            **folder_result,
            "is_evidence_folder": False,
        }

    # 5. 文件名关键词匹配
    filename_result = _match_by_filename_keywords(normalized_filename, archive_category)
    if filename_result:
        return {
            **filename_result,
            "is_evidence_folder": False,
        }

    # 6. 未匹配
    return {
        "archive_item_code": "",
        "archive_item_name": "未匹配",
        "category": "case_material",
        "confidence": 0.0,
        "reason": "未命中关键词规则，请手动选择归档清单项",
        "is_evidence_folder": False,
    }


def parse_work_log_from_folder_name(
    folder_name: str,
    archive_category: str,
) -> dict[str, str] | None:
    """从日期前缀子目录名解析工作日志建议。

    Args:
        folder_name: 子目录名，如 "2024.09.11-立案"
        archive_category: 归档分类

    Returns:
        {"date": "2024-09-11", "content": "提交立案"} 或 None
    """
    match = _DATE_FOLDER_PATTERN.match(folder_name.strip())
    if not match:
        return None

    year, month, day, subject = match.group(1), match.group(2), match.group(3), match.group(4).strip()
    if not subject:
        return None

    date_str = f"{year}-{month}-{day}"
    content = _add_verb(subject, archive_category)

    return {"date": date_str, "content": content}


def collect_work_log_suggestions(
    scan_folder: str,
    archive_category: str,
    storage_provider: Any | None = None,
) -> list[dict[str, str]]:
    """扫描目录下所有日期前缀子目录，返回工作日志建议列表。

    反馈/结果类事项（如"执行反馈"）会从文件夹内 PDF 提取含金额的关键句，
    附加到日志内容后（如"收到执行反馈：本案扣划被执行人账户存款61619元…"）。

    Args:
        scan_folder: 扫描根目录路径
        archive_category: 归档分类
        storage_provider: 云存储 provider（可选）

    Returns:
        工作日志建议列表，按日期排序
    """
    if storage_provider is not None:
        return _collect_work_log_suggestions_cloud(scan_folder, archive_category, storage_provider)

    root = Path(scan_folder).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        return []

    suggestions: list[dict[str, str]] = []
    for child in root.rglob("*"):
        if not child.is_dir():
            continue
        result = parse_work_log_from_folder_name(child.name, archive_category)
        if result and _is_feedback_subject(result["content"]):
            _enrich_feedback_suggestion(result, list(child.glob("*.pdf")))
        if result:
            suggestions.append(result)

    # 按日期排序
    suggestions.sort(key=lambda x: x["date"])
    return suggestions


def _collect_work_log_suggestions_cloud(
    scan_folder: str,
    archive_category: str,
    storage_provider: Any,
    _seen: set[str] | None = None,
    _depth: int = 0,
) -> list[dict[str, str]]:  # pragma: no cover
    """云存储版本：递归遍历子目录收集工作日志建议。"""
    seen = _seen if _seen is not None else set()
    if _depth > 8:
        return []
    suggestions: list[dict[str, str]] = []
    try:
        children = storage_provider.list_directory(scan_folder)
    except Exception as exc:
        logger.warning("云存储工作日志建议收集失败 path=%s: %s", scan_folder, exc)
        return []

    # 先登记本层全部子目录路径，再逐条处理+递归：测试桩对任意路径都返回同一份
    # children 列表（自环），不先登记就会重复产出；真实嵌套目录里新路径不在 seen，
    # 递归照常展开。
    visible: list[tuple[Any, str | None]] = []
    for child in children:
        if not child.is_dir:
            continue
        child_path = getattr(child, "path", None)
        if child_path and child_path in seen:
            continue
        if child_path:
            seen.add(child_path)
        visible.append((child, child_path))

    for child, child_path in visible:
        result = parse_work_log_from_folder_name(child.name, archive_category)
        if result and _is_feedback_subject(result["content"]):
            _enrich_feedback_suggestion_cloud(result, child.path, storage_provider)
        if result:
            suggestions.append(result)
        # 递归子目录（与本地 root.rglob("*") 一致），支持嵌套日期目录
        if child_path:
            suggestions.extend(
                _collect_work_log_suggestions_cloud(
                    child_path, archive_category, storage_provider, _seen=seen, _depth=_depth + 1
                )
            )

    suggestions.sort(key=lambda x: x["date"])
    return suggestions


# 反馈/结果类事项：法院来件，日志内容可从文书提取金额要点
_FEEDBACK_SUBJECT_KEYWORDS: tuple[str, ...] = ("反馈", "结果")

# 反馈要点句必须同时含"元"金额和这些关键词之一（扣划/冻结/支付等执行动作）
_FEEDBACK_SENTENCE_HINTS: tuple[str, ...] = (
    "扣划",
    "划扣",
    "冻结",
    "支付",
    "余款",
    "存款",
    "发放",
    "执行款",
)
_FEEDBACK_SENTENCE_SPLIT = re.compile(r"[。；;：:]")
_FEEDBACK_AMOUNT_RE = re.compile(r"([\d][\d,，.]{0,15})元")
_FEEDBACK_SUMMARY_MAX_CHARS = 70
_FEEDBACK_MAX_PDFS = 5


def _is_feedback_subject(content: str) -> bool:
    """日志内容是否为反馈/结果类事项（法院来件，可从文书提取要点）。"""
    return any(kw in str(content or "") for kw in _FEEDBACK_SUBJECT_KEYWORDS)


def _pick_feedback_summary(text: str) -> str:
    """从反馈文书全文中挑"含最大金额的关键句"作为日志要点。

    文本先整体去空白（PDF 排版空格会切断金额与"元"），按。；切句后，
    只保留同时含金额和执行动作关键词的句子，取金额最大的一句。
    """
    normalized = re.sub(r"\s+", "", str(text or ""))
    best_sentence = ""
    best_amount = 0.0
    for sentence in _FEEDBACK_SENTENCE_SPLIT.split(normalized):
        if "元" not in sentence:
            continue
        if not any(hint in sentence for hint in _FEEDBACK_SENTENCE_HINTS):
            continue
        sentence_amount = 0.0
        for raw in _FEEDBACK_AMOUNT_RE.findall(sentence):
            try:
                sentence_amount = max(sentence_amount, float(raw.replace(",", "").replace("，", "")))
            except ValueError:
                continue
        if sentence_amount > best_amount:
            best_amount = sentence_amount
            best_sentence = sentence

    if not best_sentence:
        return ""
    return best_sentence[:_FEEDBACK_SUMMARY_MAX_CHARS]


def _pdf_direct_text(pdf_path: Path) -> str:
    """PyMuPDF 直接提取 PDF 文本（不做 OCR，失败返回空）。"""
    import pymupdf as fitz

    try:
        with fitz.open(pdf_path) as doc:
            return "".join(page.get_text() for page in doc)
    except Exception:
        logger.warning("feedback_pdf_read_failed", extra={"path": str(pdf_path)})
        return ""


def _enrich_feedback_suggestion(suggestion: dict[str, str], pdfs: list[Path]) -> None:
    """把反馈文书要点附加到日志建议内容（"收到执行反馈：本案扣划…"）。"""
    for pdf in sorted(pdfs)[:_FEEDBACK_MAX_PDFS]:
        summary = _pick_feedback_summary(_pdf_direct_text(pdf))
        if summary:
            suggestion["content"] = f"{suggestion['content']}：{summary}"
            return


def _enrich_feedback_suggestion_cloud(suggestion: dict[str, str], folder_path: str, provider: Any) -> None:
    """云存储版反馈要点提取：读 PDF 字节落临时文件后走同一套挑句逻辑。"""
    import tempfile

    try:
        children = provider.list_directory(folder_path)
    except Exception:
        # 列目录失败会让整个反馈信号为空（下游只看到「无样本」而非「读取失败」），
        # 必须留痕，否则无从区分「目录真为空」和「provider 挂了」。
        logger.warning("列举反馈目录失败 folder=%s", folder_path, exc_info=True)
        return
    pdfs = [child for child in children if not child.is_dir and child.name.lower().endswith(".pdf")]
    for child in sorted(pdfs, key=lambda x: x.name)[:_FEEDBACK_MAX_PDFS]:
        try:
            file_bytes = provider.read_file(child.path)
        except Exception:
            # 单个 PDF 读失败不应中断整批反馈采样，但要在日志里数得出来。
            logger.debug("读取反馈 PDF 失败 path=%s", child.path, exc_info=True)
            continue
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        try:
            summary = _pick_feedback_summary(_pdf_direct_text(Path(tmp_path)))
        finally:
            Path(tmp_path).unlink(missing_ok=True)
        if summary:
            suggestion["content"] = f"{suggestion['content']}：{summary}"
            return


def collect_archive_item_options(archive_category: str) -> list[dict[str, str]]:
    """获取归档清单项选项列表（source="case" 的条目）。

    Args:
        archive_category: 归档分类

    Returns:
        [{"code": "lt_7", "name": "起诉书、上诉书或答辩书"}, ...]
    """
    checklist = ARCHIVE_CHECKLIST.get(archive_category, [])
    return [{"code": item["code"], "name": item["name"]} for item in checklist if item.get("source") == "case"]


# ============================================================
# 内部辅助函数
# ============================================================


def _search_keyword_mapping(
    mapping: dict[str, dict[str, list[str]]],
    archive_category: str,
    text: str,
) -> tuple[str, str] | None:
    """在 keyword mapping 中搜索，返回首次命中的 (code, keyword) 或 None。

    将 for > for > if 三层嵌套收拢到一处。
    """
    for code, keywords in mapping.get(archive_category, {}).items():
        for keyword in keywords:
            if _normalize_for_match(keyword) in text:
                return code, keyword
    return None


def _match_by_learned_rules(
    normalized_filename: str,
    archive_category: str,
) -> dict[str, Any] | None:
    """学习规则匹配（先查代码文件规则，再查DB规则）。"""
    # 1. 代码文件中的学习规则（模块级缓存，无DB查询）
    hit = _search_keyword_mapping(_LEARNED_CODE_RULES, archive_category, normalized_filename)
    if hit:
        code, keyword = hit
        return {
            "archive_item_code": code,
            "archive_item_name": _get_item_name(archive_category, code),
            "category": "case_material",
            "confidence": 0.95,
            "reason": f"学习规则命中：{keyword}",
        }

    # 2. DB 中的学习规则
    db_result = _match_by_db_learned_rules(normalized_filename, archive_category)
    if db_result:
        return db_result

    return None


def _match_by_db_learned_rules(
    normalized_filename: str,
    archive_category: str,
) -> dict[str, Any] | None:
    """从 DB 查询学习规则匹配（使用模块级缓存，避免每文件一次查询）。"""
    try:
        rules = _get_db_learned_rules(archive_category)
        for keyword, code in rules:
            if _normalize_for_match(keyword) in normalized_filename:
                name = _get_item_name(archive_category, code)
                return {
                    "archive_item_code": code,
                    "archive_item_name": name,
                    "category": "case_material",
                    "confidence": 0.93,
                    "reason": f"学习规则(DB)命中：{keyword}",
                }
    except (OSError, RuntimeError, DatabaseError):
        logger.exception("learned_rules_db_query_failed")

    return None


# DB 学习规则缓存：{(archive_category,): [(keyword, code), ...]}
_DB_RULES_CACHE: dict[str, list[tuple[str, str]]] = {}
_DB_RULES_CACHE_LOADED_AT: float = 0.0


def invalidate_db_rules_cache() -> None:
    """使 DB 学习规则缓存失效，下次查询时重新加载。

    学习新规则后调用此函数，确保新规则立即生效。
    """
    global _DB_RULES_CACHE_LOADED_AT
    _DB_RULES_CACHE_LOADED_AT = 0.0


def _get_db_learned_rules(archive_category: str) -> list[tuple[str, str]]:
    """获取 DB 学习规则，5 分钟内使用缓存。"""
    import time

    global _DB_RULES_CACHE, _DB_RULES_CACHE_LOADED_AT

    now = time.monotonic()
    if now - _DB_RULES_CACHE_LOADED_AT > 300:  # 5 分钟过期
        try:
            from apps.contracts.models import ArchiveClassificationRule

            # 先查询，成功后再更新缓存，避免查询失败时丢失旧缓存
            # 按 hit_count 降序排列，高频规则优先匹配
            new_cache: dict[str, list[tuple[str, str]]] = {}
            for cat, kw, code in ArchiveClassificationRule.objects.order_by("-hit_count").values_list(
                "archive_category", "filename_keyword", "archive_item_code"
            ):
                if cat not in new_cache:
                    new_cache[cat] = []
                new_cache[cat].append((kw, code))
            _DB_RULES_CACHE = new_cache
            _DB_RULES_CACHE_LOADED_AT = now
        except (OSError, RuntimeError, DatabaseError):
            logger.debug("刷新归档分类规则缓存失败（已忽略，沿用旧缓存）", exc_info=True)

    return _DB_RULES_CACHE.get(archive_category, [])


def _normalize_for_match(text: str) -> str:
    """标准化文本用于模糊匹配：去空格、转小写。"""
    value = str(text or "").strip().lower()
    if not value:
        return ""
    value = value.replace("\\", "/")
    value = re.sub(r"\s+", "", value)
    return value


def _match_by_folder_keywords(
    normalized_path: str,
    archive_category: str,
) -> dict[str, Any] | None:
    """文件夹路径关键词匹配。

    优先匹配最近的父文件夹，避免父目录中的案由描述（如"合同纠纷"）干扰。
    """
    # 提取最近的父文件夹名（如 "3-发票"）
    parts = normalized_path.rstrip("/").rsplit("/", 1)
    parent_folder = parts[0].rsplit("/", 1)[-1] if len(parts) > 1 else ""

    # 1. 优先匹配最近的父文件夹
    if parent_folder:
        hit = _search_keyword_mapping(_FOLDER_KEYWORD_TO_ARCHIVE_CODE, archive_category, parent_folder)
        if hit:
            code, keyword = hit
            return {
                "archive_item_code": code,
                "archive_item_name": _get_item_name(archive_category, code),
                "category": "case_material",
                "confidence": 0.95,
                "reason": f"父文件夹关键词命中：{keyword}",
            }

    # 2. 回退到全路径匹配（兼容没有明确子文件夹的情况）
    hit = _search_keyword_mapping(_FOLDER_KEYWORD_TO_ARCHIVE_CODE, archive_category, normalized_path)
    if hit:
        code, keyword = hit
        return {
            "archive_item_code": code,
            "archive_item_name": _get_item_name(archive_category, code),
            "category": "case_material",
            "confidence": 0.92,
            "reason": f"文件夹路径关键词命中：{keyword}",
        }
    return None


def _match_by_filename_keywords(
    normalized_filename: str,
    archive_category: str,
) -> dict[str, Any] | None:
    """文件名关键词匹配。"""
    hit = _search_keyword_mapping(_FILENAME_KEYWORD_TO_ARCHIVE_CODE, archive_category, normalized_filename)
    if hit:
        code, keyword = hit
        return {
            "archive_item_code": code,
            "archive_item_name": _get_item_name(archive_category, code),
            "category": "case_material",
            "confidence": 0.90,
            "reason": f"文件名关键词命中：{keyword}",
        }
    return None


def _get_item_name(archive_category: str, code: str) -> str:
    """根据归档分类和编号获取清单项名称。"""
    checklist = ARCHIVE_CHECKLIST.get(archive_category, [])
    for item in checklist:
        if item["code"] == code:
            return item["name"]
    return code


def _get_evidence_code(archive_category: str) -> str:
    """获取证据材料对应的 archive_item_code。"""
    mapping = {
        "non_litigation": "nl_9",
        "litigation": "lt_10",
        "criminal": "cr_8",
    }
    return mapping.get(archive_category, "lt_10")


def _add_verb(subject: str, archive_category: str) -> str:
    """为工作日志事项补全动词。

    - 非诉：补"审核"
    - 诉讼/刑事：根据语境补"提交"/"收到"
    - 原文已有动词则不补
    """
    # 检查原文是否已有动词
    for verb in _EXISTING_VERBS:
        if subject.startswith(verb):
            return subject

    # 非诉补"审核"
    if archive_category == "non_litigation":
        return f"{_NL_DEFAULT_VERB}{subject}"

    # 诉讼/刑事：语境推断
    for key, verb in _LITIGATION_VERB_MAP.items():
        if key in subject:
            return f"{verb}{subject}"

    # 默认补"提交"
    return f"提交{subject}"
