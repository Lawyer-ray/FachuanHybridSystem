import type { CourtSmsCollectCapability } from '../../../api'

/**
 * 「短信 + 手机号后四位」的两句人话（从组件里拆出来：组件文件只导出组件，
 * 否则 react-refresh 的 only-export-components 会拦）。
 */

/** 能力探测结果 → 这台机器会怎么取文书（null = 还在探） */
export function capabilityHint(capability: CourtSmsCollectCapability | null): string {
  if (!capability) return '正在检查这台机器怎么取文书…'
  if (capability.mode === 'api') return '本机有插件：直连法院接口核验后四位，点一下就收'
  return '这台机器没有私有插件，必须填手机号后四位（会用浏览器打开送达页核验）'
}

/** 这台机型是否必须填后四位（无插件 = 只能浏览器核验，没后四位寸步难行） */
export function digitsRequired(capability: CourtSmsCollectCapability | null): boolean {
  return capability?.mode === 'browser'
}

/** 后端阶段 → 正在干什么 */
export function collectStageText(status: string): string {
  switch (status) {
    case 'queued':
      return '已排队，正在等后台开始…'
    case 'verifying':
      return '正在核验手机号后四位…'
    case 'downloading':
      return '正在下载送达文书…'
    default:
      return ''
  }
}

/** 后四位只收 4 位（数字或字母：证件号码后四位也走同一个输入框） */
export function normalizeTailDigits(raw: string): string {
  return raw.replace(/[^0-9A-Za-z]/g, '').slice(0, 4)
}

/** 能不能直接提交代收：短信里有内容 + 后四位正好 4 位 */
export function canCollect(text: string, digits: string): boolean {
  return text.trim().length > 0 && normalizeTailDigits(digits).length === 4
}
