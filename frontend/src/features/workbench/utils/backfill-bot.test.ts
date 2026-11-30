import { describe, expect, it } from 'vitest'

import type { OaBackfillBotSummary } from '../api/oa-backfill-bot'
import {
  DEFAULT_INTERVAL_MINUTES,
  INTERVAL_PRESETS,
  intervalOptionsFor,
  isScheduleDirty,
  progressPercent,
  summaryText,
  toDateInputValue,
} from './backfill-bot'

/**
 * 回填机器人卡片的纯口径单测。
 *
 * 这些函数决定卡片对律师说什么（上次运行时间、上次结果摘要、本轮进度），
 * 在组件里只能靠渲染断言间接覆盖，抽成纯函数后就该把口径直接钉住。
 */

/** 一份典型摘要；每个用例只覆盖自己关心的那几个键 */
function summary(over: Partial<OaBackfillBotSummary> = {}): OaBackfillBotSummary {
  return {
    filled_count: 3,
    matched_count: 4,
    multiple_count: 1,
    not_found_count: 2,
    error_count: 0,
    processed_count: 6,
    total_count: 6,
    ...over,
  }
}

describe('toDateInputValue', () => {
  it('date-only 原样保留（不走 UTC，东八区不会差一天）', () => {
    expect(toDateInputValue('2026-01-01')).toBe('2026-01-01')
  })

  it('naive datetime 取本地那一天', () => {
    expect(toDateInputValue('2026-01-01T23:30:00')).toBe('2026-01-01')
  })

  it('空值 / 解析失败一律空串（输入框留空，不显示 Invalid Date）', () => {
    expect(toDateInputValue('')).toBe('')
    expect(toDateInputValue(null)).toBe('')
    expect(toDateInputValue(undefined)).toBe('')
    expect(toDateInputValue('随便一段不是时间的字')).toBe('')
  })
})

describe('summaryText', () => {
  it('只露律师关心的四个数（顺序固定，其余计数不占卡片）', () => {
    expect(summaryText(summary())).toBe('已回填 3 · 待确认 1 · 未找到 2 · 失败 0')
  })

  it('后端没给摘要（刚创建 / 老记录）时全按 0 说，不出现 undefined', () => {
    expect(summaryText(undefined)).toBe('已回填 0 · 待确认 0 · 未找到 0 · 失败 0')
  })

  it('缺单个键时该键按 0，其余照旧', () => {
    const partial = { filled_count: 2 } as OaBackfillBotSummary
    expect(summaryText(partial)).toBe('已回填 2 · 待确认 0 · 未找到 0 · 失败 0')
  })
})

describe('intervalOptionsFor', () => {
  it('命中预设时原样返回四个预设，不多造一行', () => {
    expect(intervalOptionsFor(360)).toEqual(INTERVAL_PRESETS)
    expect(intervalOptionsFor(360)).toHaveLength(4)
  })

  it('后端给了预设外的分钟数：照原值补一行，不悄悄换成最近预设', () => {
    const options = intervalOptionsFor(90)
    expect(options).toHaveLength(5)
    expect(options.at(-1)).toEqual({ minutes: 90, label: '每 90 分钟' })
    expect(options.slice(0, 4)).toEqual(INTERVAL_PRESETS)
  })

  it('默认兜底项本身就在预设里（否则下拉会多出一条「每 1440 分钟」）', () => {
    expect(INTERVAL_PRESETS.some((p) => p.minutes === DEFAULT_INTERVAL_MINUTES)).toBe(true)
  })
})

describe('progressPercent', () => {
  it('没在跑（null）按 0', () => {
    expect(progressPercent(null)).toBe(0)
  })

  it('还没拿到总数（total_count 为 0）按 0：不猜分母', () => {
    expect(progressPercent({ processed_count: 5, total_count: 0 })).toBe(0)
  })

  it('正常进度四舍五入到整数', () => {
    expect(progressPercent({ processed_count: 3, total_count: 10 })).toBe(30)
    expect(progressPercent({ processed_count: 1, total_count: 3 })).toBe(33)
  })

  it('处理数超过总数时封顶 100（进度条不许溢出）', () => {
    expect(progressPercent({ processed_count: 12, total_count: 10 })).toBe(100)
  })
})

describe('isScheduleDirty', () => {
  const saved = { watchSince: '2026-01-01', intervalMinutes: 1440 }

  it('草稿与服务器状态一致：不可保存', () => {
    expect(isScheduleDirty({ watchSince: '2026-01-01', intervalMinutes: 1440 }, saved)).toBe(false)
  })

  it('时间起点草稿为空 = 沿用后端口径（从现在起算），不算改动', () => {
    expect(isScheduleDirty({ watchSince: '', intervalMinutes: 1440 }, saved)).toBe(false)
  })

  it('改了时间起点 / 改了频率：都可保存', () => {
    expect(isScheduleDirty({ watchSince: '2026-02-01', intervalMinutes: 1440 }, saved)).toBe(true)
    expect(isScheduleDirty({ watchSince: '2026-01-01', intervalMinutes: 360 }, saved)).toBe(true)
  })

  it('服务器给的是带时刻的时间串、草稿是日期框的值：同一天不算改动', () => {
    expect(
      isScheduleDirty(
        { watchSince: '2026-01-01', intervalMinutes: 1440 },
        { watchSince: '2026-01-01T08:30:00', intervalMinutes: 1440 },
      ),
    ).toBe(false)
  })
})
