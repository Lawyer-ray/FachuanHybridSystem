"""飞书、钉钉、企业微信、Telegram、微信（本机）配置数据"""

from typing import Any

__all__ = [
    "get_feishu_configs",
    "get_dingtalk_configs",
    "get_wechat_work_configs",
    "get_telegram_configs",
    "get_wechat_local_configs",
]


def get_feishu_configs() -> list[dict[str, Any]]:
    """获取飞书配置项"""
    return [
        # ============ 飞书配置 ============
        {
            "key": "FEISHU_APP_ID",
            "category": "feishu",
            "description": "飞书应用 App ID",
            "value": "cli_a7c6d011527bd01d",
            "is_secret": False,
        },
        {
            "key": "FEISHU_APP_SECRET",
            "category": "feishu",
            "description": "飞书应用 App Secret",
            "value": "",
            "is_secret": True,
        },
        {
            "key": "FEISHU_DEFAULT_OWNER_ID",
            "category": "feishu",
            "description": "飞书群聊默认群主 ID（open_id 格式：ou_xxxxxx）",
            "value": "",
            "is_secret": False,
        },
        # ============ 群聊名称模板配置 ============
        {
            "key": "CASE_CHAT_NAME_TEMPLATE",
            "category": "feishu",
            "description": (
                "案件群聊名称模板，支持占位符：{stage}（案件阶段）、{case_name}（案件名称）、{case_type}（案件类型）"
            ),
            "value": "[{stage}]{case_name}",
            "is_secret": False,
        },
    ]


def get_dingtalk_configs() -> list[dict[str, Any]]:
    """获取钉钉配置项

    TIMEOUT 由代码默认值兜底（30秒），无需用户手动配置。
    """
    return [
        {"key": "DINGTALK_APP_KEY", "category": "dingtalk", "description": "钉钉应用 App Key", "is_secret": False},
        {
            "key": "DINGTALK_APP_SECRET",
            "category": "dingtalk",
            "description": "钉钉应用 App Secret",
            "is_secret": True,
        },
        {"key": "DINGTALK_AGENT_ID", "category": "dingtalk", "description": "钉钉应用 Agent ID", "is_secret": False},
        {
            "key": "DINGTALK_DEFAULT_OWNER_ID",
            "category": "dingtalk",
            "description": "钉钉默认群主 userid（创建群聊必须指定群主，填写企业内任一成员的 userid）",
            "is_secret": False,
        },
    ]


def get_wechat_work_configs() -> list[dict[str, Any]]:
    """获取企业微信配置项

    根据 https://developer.work.weixin.qq.com/document/path/90664 要求，
    建群（appchat/create）必须指定 owner，获取 access_token 需要 corpid + secret。
    TIMEOUT 由代码默认值兜底（30秒），无需用户手动配置。
    """
    return [
        {
            "key": "WECHAT_WORK_CORP_ID",
            "category": "wechat_work",
            "description": "企业微信 Corp ID（企业 ID，在管理后台「我的企业」页面获取）",
            "is_secret": False,
        },
        {
            "key": "WECHAT_WORK_AGENT_ID",
            "category": "wechat_work",
            "description": "企业微信应用 Agent ID（在应用管理页面获取）",
            "is_secret": False,
        },
        {
            "key": "WECHAT_WORK_SECRET",
            "category": "wechat_work",
            "description": "企业微信应用 Secret（在应用管理页面获取，用于获取 access_token）",
            "is_secret": True,
        },
        {
            "key": "WECHAT_WORK_DEFAULT_OWNER_ID",
            "category": "wechat_work",
            "description": "企业微信默认群主帐号（创建群聊必须指定群主。在管理后台「通讯录」→ 点击成员 → 成员详情中的「帐号」字段即为 userid）",
            "is_secret": False,
        },
        {
            "key": "WECHAT_WORK_DEFAULT_MEMBER_IDS",
            "category": "wechat_work",
            "description": (
                "企业微信默认初始成员帐号列表（逗号分隔，建群时除群主外自动加入，"
                "企业微信要求建群至少 2 人）。在管理后台「通讯录」→ 成员详情中的「帐号」字段即为 userid"
            ),
            "is_secret": False,
        },
    ]


def get_wechat_local_configs() -> list[dict[str, Any]]:
    """获取微信（本机）配置项

    个人微信没有开放接口，投递靠本机 helper 可执行文件驱动微信窗口（键盘流水线）。
    这组配置只影响「法院短信 → 客户个人微信」这一条本地投递通道：
    管道本身由 ``apps/automation/services/chat/wechat_local_provider.py`` 读取，
    键名改动前请先确认该处已同步（改错只会让投递静默不可用）。
    数值型配置的建议默认值写在 description 里，改动时请一并改描述。
    """
    return [
        {
            "key": "WECHAT_LOCAL_ENABLED",
            "category": "wechat_local",
            "description": (
                "微信（本机）投递总开关，默认 false（关闭）。个人电脑版微信走 GUI 模拟存在封号风险，"
                "默认不启用；打开后仅限显式手动触发路径使用，法院短信自动通知默认不扇出到本机微信"
            ),
            "value": "false",
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_HELPER_PATH",
            "category": "wechat_local",
            "description": (
                "发送助手 wechatsend 的绝对路径，默认 /usr/local/bin/wechatsend。"
                "助手负责在本机微信窗口里完成投递，路径填错时通道判为不可用"
            ),
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_DEFAULT_CHAT",
            "category": "wechat_local",
            "description": (
                "未指定客户会话时的投递目标，默认「文件传输助手」（发给自己，不会误发给客户）。"
                "填客户昵称或备注名则默认发给该客户"
            ),
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_ALLOW_SWITCH_CHAT",
            "category": "wechat_local",
            "description": (
                "是否允许助手自动切换微信会话，默认 false（只投递当前打开的会话，最安静、不碰键盘）。"
                "改成 true 后助手会按会话名搜索切换，需要本机微信保持登录并允许窗口被操作"
            ),
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_IDLE_WAIT_SECONDS",
            "category": "wechat_local",
            "description": (
                "投递前等待本机键盘空闲的秒数，默认 2。设小了可能把文字打进用户正在输入的地方；设大了只是投递变慢"
            ),
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_SEND_TIMEOUT_SECONDS",
            "category": "wechat_local",
            "description": (
                "单次投递的总超时秒数，默认 180。必须大于助手自身的最坏耗时"
                "（等用户空闲 120 秒 + 三次截图 OCR 约 14 秒），否则会在助手可能已经按下回车之后被杀掉，"
                "表现为「客户收到了但系统记失败」"
            ),
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_MIN_INTERVAL_SECONDS",
            "category": "wechat_local",
            "description": "两次投递之间的最小间隔秒数，默认 3。连续任务排得太密时用它给微信窗口留出喘息时间",
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_DRY_RUN",
            "category": "wechat_local",
            "description": (
                "演练模式，默认 false。改成 true 后只校验会话标题、不真正发送，"
                "上线前用它确认配置（会话名、助手路径）正确"
            ),
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_BUSY_RETRY_TIMES",
            "category": "wechat_local",
            "description": (
                "「微信忙/锁被占用」时的重试次数，默认 3。一条法院短信会扇出「1 条文字 + N 份文书」"
                "多条投递，同一台机器只有一套键盘，并发投递会抢锁；抢不到时按此重试，才有机会送达"
            ),
            "is_secret": False,
        },
        {
            "key": "WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS",
            "category": "wechat_local",
            "description": "「微信忙/锁被占用」时每次重试的间隔秒数，默认 5",
            "is_secret": False,
        },
    ]


def get_telegram_configs() -> list[dict[str, Any]]:
    """获取 Telegram 配置项

    Telegram Bot API 使用 Bot Token 直接认证，无需额外获取 access_token。
    为实现"一案一群"，采用超级群组论坛(Topic)模式：
    管理员预先创建一个开启论坛功能的超级群组，每个案件在该群组中创建一个话题。
    """
    return [
        {
            "key": "TELEGRAM_BOT_TOKEN",
            "category": "telegram",
            "description": "Telegram Bot Token（从 @BotFather 获取）",
            "is_secret": True,
        },
        {
            "key": "TELEGRAM_SUPERGROUP_ID",
            "category": "telegram",
            "description": (
                "Telegram 超级群组 ID（需预先创建一个开启论坛功能的超级群组，"
                "将 Bot 添加为群管理员，并将群组 ID 填写于此。群组 ID 通常为负数，如 -1001234567890）"
            ),
            "is_secret": False,
        },
    ]
