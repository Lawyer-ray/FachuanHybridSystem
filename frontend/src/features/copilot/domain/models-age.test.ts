/**
 * 清单年龄的措辞（纯函数，node 环境）。
 *
 * 从 `components/AgentModelPicker.dom.test.tsx` 搬来：`describeAge` 是纯函数，把它的
 * 用例留在 jsdom 文件里既慢（起 DOM 环境）又不对（`domain/index.ts` 的约定是「本目录
 * 全部纯函数，vitest 直接覆盖（node 环境，无 DOM）」）。jsdom 那个文件只留 DOM 断言
 * ——它自己的第 1 条不变量（过期提示要写「后台刷新中」）已经覆盖了措辞的**用法**。
 *
 * 四档边界各测一遍的理由：写错档位不会报错、只会显示一个假年龄。
 */
import { describe, expect, it } from 'vitest'

import { describeAge } from './models-age'

describe('describeAge：秒数 → 人话（四档边界）', () => {
  it('不到 1 分钟说「刚刚」', () => {
    expect(describeAge(0)).toBe('刚刚')
    expect(describeAge(59)).toBe('刚刚')
  })

  it('不到 1 小时按分钟取整', () => {
    expect(describeAge(60)).toBe('1 分钟前')
    expect(describeAge(3599)).toBe('59 分钟前')
  })

  it('不到 1 天按小时取整', () => {
    expect(describeAge(3600)).toBe('1 小时前')
    expect(describeAge(86399)).toBe('23 小时前')
  })

  it('1 天及以上按天取整', () => {
    expect(describeAge(86400)).toBe('1 天前')
    expect(describeAge(3 * 86400 + 5)).toBe('3 天前')
  })

  it('负数与非有限值按「刚刚」处理（时钟回拨 / 字段半截不能显示成怪话）', () => {
    expect(describeAge(-5)).toBe('刚刚')
    expect(describeAge(Number.NaN)).toBe('刚刚')
    expect(describeAge(Number.POSITIVE_INFINITY)).toBe('刚刚')
  })
})
