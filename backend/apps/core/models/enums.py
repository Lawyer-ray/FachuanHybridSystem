"""
共享枚举定义模块

本模块包含跨多个 Django app 使用的枚举类型，
避免跨模块直接导入 Model 造成的循环依赖问题。

使用方式:
    from apps.core.models.enums import CaseType, CaseStatus, CaseStage, LegalStatus
"""

from django.db import models


class CaseType(models.TextChoices):
    """案件类型"""

    CIVIL = "civil", "民商事"
    CRIMINAL = "criminal", "刑事"
    ADMINISTRATIVE = "administrative", "行政"
    LABOR = "labor", "劳动仲裁"
    INTL = "intl", "商事仲裁"
    SPECIAL = "special", "专项服务"
    ADVISOR = "advisor", "常法顾问"


# 合同/案件类型分组（诉讼 / 非诉）的单一来源，与前端
# `frontend/src/lib/case-type.ts` 的 `LITIGATION_CASE_TYPES` 同口径：
# 诉讼组 = civil/criminal/administrative/labor/intl；非诉组 = special/advisor。
LITIGATION_CASE_TYPES: tuple[str, ...] = (
    CaseType.CIVIL.value,
    CaseType.CRIMINAL.value,
    CaseType.ADMINISTRATIVE.value,
    CaseType.LABOR.value,
    CaseType.INTL.value,
)
NON_LITIGATION_CASE_TYPES: tuple[str, ...] = (
    CaseType.SPECIAL.value,
    CaseType.ADVISOR.value,
)
CASE_TYPE_GROUPS: dict[str, tuple[str, ...]] = {
    "litigation": LITIGATION_CASE_TYPES,
    "nonlitigation": NON_LITIGATION_CASE_TYPES,
}


def case_types_for_group(group: str) -> tuple[str, ...]:
    """返回合同分组对应的 case_type 代码元组；未知分组抛 ValueError（API 层由 Literal 校验）。"""
    try:
        return CASE_TYPE_GROUPS[group]
    except KeyError:
        raise ValueError(f"未知的合同分组: {group!r}") from None


class LegalStatus(models.TextChoices):
    """诉讼地位"""

    PLAINTIFF = "plaintiff", "原告"
    DEFENDANT = "defendant", "被告"
    THIRD = "third", "第三人"
    APPLICANT = "applicant", "申请人"
    RESPONDENT = "respondent", "被申请人"
    CRIMINAL_DEFENDANT = "criminal_defendant", "被告人"
    VICTIM = "victim", "被害人"
    APPELLANT = "appellant", "上诉人"
    APPELLEE = "appellee", "被上诉人"
    ORIGINAL_PLAINTIFF = "orig_plaintiff", "原审原告"
    ORIGINAL_DEFENDANT = "orig_defendant", "原审被告"
    ORIGINAL_THIRD = "orig_third", "原审第三人"


class CaseStatus(models.TextChoices):
    """案件状态"""

    ACTIVE = "active", "在办"
    CLOSED = "closed", "已结案"


class CaseStage(models.TextChoices):
    """案件阶段"""

    FIRST_TRIAL = "first_trial", "一审"
    SECOND_TRIAL = "second_trial", "二审"
    ENFORCEMENT = "enforcement", "执行"
    LABOR_ARBITRATION = "labor_arbitration", "劳动仲裁"
    ADMIN_REVIEW = "administrative_review", "行政复议"
    PRIVATE_PROSECUTION = "private_prosecution", "自诉"
    INVESTIGATION = "investigation", "侦查"
    PROSECUTION_REVIEW = "prosecution_review", "审查起诉"
    RETRIAL_FIRST = "retrial_first", "重审一审"
    RETRIAL_SECOND = "retrial_second", "重审二审"
    APPLY_RETRIAL = "apply_retrial", "申请再审"
    REHEARING_FIRST = "rehearing_first", "再审一审"
    REHEARING_SECOND = "rehearing_second", "再审二审"
    REVIEW = "review", "提审"
    DEATH_PENALTY_REVIEW = "death_penalty_review", "死刑复核程序"
    PETITION = "petition", "申诉"
    APPLY_PROTEST = "apply_protest", "申请抗诉"
    PETITION_PROTEST = "petition_protest", "申诉抗诉"
    # 破产（2026-12-02 补）：被告被裁定受理破产后，我方作为债权人的程序。
    # 它既不在「审判 → 再审 → 执行」这条链上，也不与其中的某一段互斥——
    # 破产受理后原执行程序中止、债权改为向管理人申报，所以必须是一个独立阶段，
    # 塞进 ENFORCEMENT 会让「在执行」和「在申报债权」共用一个值。
    BANKRUPTCY_CLAIM = "bankruptcy_claim", "破产债权申报"


class AuthorityType(models.TextChoices):
    """主管机关性质"""

    INVESTIGATION = "investigation", "侦查机关"
    PROSECUTION = "prosecution", "审查起诉机关"
    TRIAL = "trial", "审理机构"
    DETENTION = "detention", "当前关押地点"


class ContactRole(models.TextChoices):
    """工作人员角色"""

    PRESIDING_JUDGE = "presiding_judge", "审判长"
    JUDGE = "judge", "审判员/法官"
    CLERK = "clerk", "书记员"
    JUDGE_ASSISTANT = "judge_assistant", "法官助理"
    #: 执行阶段的承办人。续封申请书要寄回的正是这位，此前只能记成「其他」
    EXECUTION_OFFICER = "execution_officer", "执行员"
    PROSECUTOR = "prosecutor", "检察官"
    POLICE = "police", "警官"
    ARBITRATOR = "arbitrator", "仲裁员"
    MEDIATOR = "mediator", "调解员"
    OTHER = "other", "其他"


class SimpleCaseType(models.TextChoices):
    """案件类型（简化版）"""

    CIVIL = "civil", "民事"
    ADMINISTRATIVE = "administrative", "行政"
    CRIMINAL = "criminal", "刑事"
    EXECUTION = "execution", "申请执行"
    BANKRUPTCY = "bankruptcy", "破产"


class CaseLogReminderType(models.TextChoices):
    """案件日志提醒类型"""

    HEARING = "hearing", "开庭"
    ASSET_PRESERVATION = "asset_preservation", "财产保全"
    EVIDENCE_DEADLINE = "evidence_deadline", "举证期限"
    STATUTE_LIMITATIONS = "statute_limitations", "时效"
    APPEAL_PERIOD = "appeal_period", "上诉期"
    OTHER = "other", "其他"


class ChatPlatform(models.TextChoices):
    """群聊平台枚举"""

    FEISHU = "feishu", "飞书"
    DINGTALK = "dingtalk", "钉钉"
    WECHAT_WORK = "wechat_work", "企业微信"
    TELEGRAM = "telegram", "Telegram"
    SLACK = "slack", "Slack"
    WECHAT_LOCAL = "wechat_local", "微信（本机）"
