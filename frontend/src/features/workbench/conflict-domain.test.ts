import { describe, expect, it } from 'vitest'

import {
  conflictAdvice,
  conflictBadgeText,
  conflictFallbackAdvice,
  conflictTier,
  humanizeConflictReason,
} from './conflict-domain'

/**
 * 利冲展示档位的防漂移测试。
 *
 * 这套映射是**手写**的（后端只回五个字符串，颜色/文案全在前端），写错一个的代价不是
 * 样式难看：把「没查成」显示成绿色，律师看到的就是一句「查过了，干净」，而这正是利冲
 * 提示最不该出错的地方。所以五档的色标与短标签逐项钉死，条数与兜底建议单独覆盖。
 */
describe('conflictTier（五档 → 颜色 + 短标签）', () => {
  it('五档映射逐项固定', () => {
    expect([
      conflictTier('block'),
      conflictTier('approve'),
      conflictTier('review'),
      conflictTier('none'),
      conflictTier('unknown'),
    ]).toEqual([
      { tone: 'red', label: '冲突' },
      { tone: 'orange', label: '需审批' },
      { tone: 'yellow', label: '要核' },
      { tone: 'green', label: '无冲突' },
      { tone: 'muted', label: '未查成' },
    ])
  })

  it('unknown 是灰不是绿（没查成 ≠ 没冲突）', () => {
    expect(conflictTier('unknown').tone).toBe('muted')
    expect(conflictTier('unknown').tone).not.toBe('green')
    expect(conflictTier('unknown').label).toBe('未查成')
  })
})

describe('conflictBadgeText（有命中才带条数）', () => {
  it('block / approve / review 带命中条数', () => {
    expect(conflictBadgeText('block', 2)).toBe('冲突 2')
    expect(conflictBadgeText('approve', 3)).toBe('需审批 3')
    expect(conflictBadgeText('review', 1)).toBe('要核 1')
  })

  it('none / unknown 不带数——哪怕 total 传了非 0', () => {
    expect(conflictBadgeText('none', 0)).toBe('无冲突')
    expect(conflictBadgeText('none', 3)).toBe('无冲突')
    expect(conflictBadgeText('unknown', 0)).toBe('未查成')
    expect(conflictBadgeText('unknown', 3)).toBe('未查成')
  })

  it('命中数为 0 时不写成「冲突 0」（否则像一条可以忽略的告警）', () => {
    expect(conflictBadgeText('block', 0)).toBe('冲突')
  })
})

describe('兜底建议（advice 缺失时用）', () => {
  it('五档都有话可说，unknown 明说「没查成不等于没有冲突」', () => {
    for (const verdict of ['block', 'approve', 'review', 'none', 'unknown'] as const) {
      expect(conflictFallbackAdvice(verdict).length).toBeGreaterThan(0)
    }
    expect(conflictFallbackAdvice('unknown')).toContain('没查成')
    expect(conflictFallbackAdvice('unknown')).toContain('没有冲突')
  })

  it('后端 advice 优先；空串 / 纯空白 / null / 缺省都退回该档兜底', () => {
    expect(conflictAdvice('block', '先报利冲审批')).toBe('先报利冲审批')
    expect(conflictAdvice('block', '  先报利冲审批  ')).toBe('先报利冲审批')
    expect(conflictAdvice('block', '')).toBe(conflictFallbackAdvice('block'))
    expect(conflictAdvice('block', '   ')).toBe(conflictFallbackAdvice('block'))
    expect(conflictAdvice('block', null)).toBe(conflictFallbackAdvice('block'))
    expect(conflictAdvice('block')).toBe(conflictFallbackAdvice('block'))
  })
})

describe('降级原因翻成人话（humanizeConflictReason）', () => {
  it('剥掉后端异常码前缀', () => {
    expect(humanizeConflictReason('JTN_OA_COOKIE_MISSING: OA 登录态已失效，请重新扫码登录后再查利冲')).toBe(
      'OA 登录态已失效，请重新扫码登录后再查利冲',
    )
  })

  it('网络类错误不把异常类名甩给律师', () => {
    expect(humanizeConflictReason('利冲接口调用失败：ConnectError')).toContain('连不上 OA')
    expect(humanizeConflictReason('利冲接口调用失败：ConnectError')).not.toContain('ConnectError')
  })

  it('超时单独一句', () => {
    expect(humanizeConflictReason('TimeoutException')).toContain('超时')
  })

  it('认不出的原因原样返回（不吞掉排障线索），空值给空串', () => {
    expect(humanizeConflictReason('OA 返回了看不懂的东西')).toBe('OA 返回了看不懂的东西')
    expect(humanizeConflictReason(null)).toBe('')
    expect(humanizeConflictReason('  ')).toBe('')
  })
})
