/**
 * 设置域常量：query keys、分类领域归组、Django 后台关联入口。
 */

import type { ConfigDomainKey } from './types'

/** 设置页所有状态卡 query key 的公共前缀（「刷新」按它整组失效） */
export const SETTINGS_KEY = ['settings'] as const

export const settingsKeys = {
  /** 后端服务：一次探活请求的 RTT（ms） */
  backendProbe: [...SETTINGS_KEY, 'backend-probe'] as const,
  /** Django-Q 集群心跳与队列深度 */
  qCluster: [...SETTINGS_KEY, 'q-cluster'] as const,
  /** LLM 网关模型列表 */
  llmModels: [...SETTINGS_KEY, 'llm-models'] as const,
  /** AI 任务用量（近 1 天） */
  agentUsage: [...SETTINGS_KEY, 'agent-usage'] as const,
  /** 后端系统配置全量列表（含已禁用项，仅管理员） */
  systemConfigs: [...SETTINGS_KEY, 'system-configs'] as const,
}

/** 左侧导航栏对后端 SystemConfig 分类的二次归组（只影响展示组织，不改后端分类值） */
export const CONFIG_DOMAIN_GROUPS: ReadonlyArray<{
  key: ConfigDomainKey
  label: string
  categories: ReadonlyArray<string>
}> = [
  {
    key: 'messaging',
    label: '消息与群聊',
    categories: ['feishu', 'wechat_work', 'wechat_local', 'dingtalk', 'telegram', 'email', 'court_sms'],
  },
  {
    key: 'ai_docs',
    label: '文档与识别',
    categories: ['ocr', 'onlyoffice', 'document_parsing', 'ai', 'llm'],
  },
  {
    key: 'data_ops',
    label: '数据与运维',
    categories: ['enterprise_data', 'scraper', 'cloud_storage', 'general'],
  },
]

/** 分类简称（左侧栏窄宽展示，去掉冗余的「配置」尾缀） */
export const CATEGORY_SHORT_LABELS: Readonly<Record<string, string>> = {
  feishu: '飞书',
  dingtalk: '钉钉',
  wechat_work: '企业微信',
  telegram: 'Telegram',
  court_sms: '法院短信',
  ai: 'AI 服务',
  llm: 'LLM 大模型',
  enterprise_data: '企业数据',
  scraper: '爬虫与自动化',
  ocr: 'OCR 服务',
  document_parsing: '文档解析',
  email: '邮件 SMTP',
  cloud_storage: '云存储',
  onlyoffice: 'OnlyOffice',
  general: '通用与模板',
  wechat_local: '微信（本机）',
}

/** 分类一句话定位说明（分类页头展示） */
export const CATEGORY_HINTS: Readonly<Record<string, string>> = {
  feishu: '飞书应用凭证、案件群聊默认群主与群名模板。',
  dingtalk: '钉钉企业内部应用凭证与建群默认群主。',
  wechat_work: '企业微信应用凭证、默认群主与初始群成员。',
  wechat_local: '个人电脑版微信本机投递助手路径、开关与防误发节奏控制。',
  telegram: 'Telegram Bot 令牌与超级群组论坛模式配置。',
  court_sms: '法院送达文书解析与文件命名模板。',
  email: '系统发信 SMTP 服务器、加密端口与发件人标识。',
  ocr: 'OCR 引擎路由、PaddleOCR / DeepSeek 凭证、分段策略与多引擎分歧裁定总闸。',
  onlyoffice: 'Document Server 浏览器可达地址、内网回源地址与 JWT 签名密钥。',
  enterprise_data: '天眼查、企查查、元典与聚法多 Key 凭证池及 MCP 工具挂载开关。',
  scraper: '爬虫加密密钥、浏览器有头调试模式与验证码识别开关。',
  document_parsing: '文档解析服务补充参数（多平台并发请前往「解析平台」管理页）。',
  ai: '旧版单 Key OpenAI-compatible 兼容参数（多平台并发请前往「AI 平台」管理页）。',
  llm: '大语言模型运行时补充参数。',
  cloud_storage: '对象存储 / 远端文件存储配置。',
  general: '律所 OA 立案默认选项、文书命名模板与全局路径参数。',
}

/**
 * 与 SystemConfig 互补的 Django 后台独立管理面（表结构化模型，不存键值对）。
 * 使用相对路径 `/admin/...`：开发与生产反代均可直达。
 */
export const ADMIN_COMPANION_LINKS: ReadonlyArray<{
  label: string
  hint: string
  href: string
}> = [
  { label: 'AI 平台', hint: '多平台 / 多 Key / 模型路由', href: '/admin/core/llmprovider/' },
  { label: '解析平台', hint: 'MinerU / Textin 多凭证池', href: '/admin/core/documentparseprovider/' },
  { label: '社交登录', hint: '飞书 / 微信 / Google OAuth', href: '/admin/social_auth/socialauthprovider/' },
  { label: 'Django 原页', hint: '后台 SystemConfig 视图', href: '/admin/core/systemconfig/' },
]

/** 敏感值掩码占位符（与后端 `_SECRET_MASK` 同源，禁止原样回写） */
export const SECRET_MASK_LITERAL = '******'
