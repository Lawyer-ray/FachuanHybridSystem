import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

import { TEXT_SIZE_TOKENS } from './utils'

/**
 * 字号标尺的**单一来源检查**：`index.css` 的 `--text-*` 与 `cn()` 的注册清单必须一致。
 *
 * 为什么需要它：这两处是同一个标尺的两个副本，而它们失配的代价是**静默**的 ——
 * 2026-12-06 的事故就是 `index.css` 有 `--text-meta`、`cn()` 没注册，`tailwind-merge`
 * 把字号当颜色类丢掉，整页回退 16px，构建/lint/类型检查全绿。
 *
 * 这个用例只读文件、不跑浏览器，几毫秒就能拦住「加了新档忘了注册」和
 * 「改了值只改一处」两种漂移。
 */
function readThemeTextTokens(): Record<string, number> {
  const css = readFileSync(resolve(__dirname, '../index.css'), 'utf8')
  const out: Record<string, number> = {}
  for (const m of css.matchAll(/--text-([a-z][a-z0-9-]*)\s*:\s*([0-9.]+)px/g)) {
    const name = m[1]
    const value = m[2]
    if (!name || !value) continue
    out[name] = Number(value)
  }
  return out
}

describe('设计标尺：index.css 与 cn() 注册清单一致', () => {
  const css = readThemeTextTokens()

  it('index.css 里的字号令牌集合 === TEXT_SIZE_TOKENS', () => {
    expect(Object.keys(css).sort()).toEqual([...TEXT_SIZE_TOKENS].sort())
  })

  /** 取一档的值；缺失时让断言先失败，避免后续比较拿到 undefined。 */
  function px(name: string): number {
    const value = css[name]
    expect(value, `--text-${name} 缺失或不是 px 值`).toBeTypeOf('number')
    return value as number
  }

  it('每一档都有正数 px 值', () => {
    for (const name of TEXT_SIZE_TOKENS) {
      expect(px(name)).toBeGreaterThan(0)
    }
  })

  it('档位单调递增（标尺不能自己打架）', () => {
    const values = TEXT_SIZE_TOKENS.map((n) => px(n))
    for (let i = 1; i < values.length; i++) {
      const prev = values[i - 1] as number
      const cur = values[i] as number
      expect(cur, `${TEXT_SIZE_TOKENS[i]} 不应小于 ${TEXT_SIZE_TOKENS[i - 1]}`).toBeGreaterThan(prev)
    }
  })

  it('正文档落在 12–14px（中文正文的可读区间）', () => {
    expect(px('body')).toBeGreaterThanOrEqual(12)
    expect(px('body')).toBeLessThanOrEqual(14)
  })
})
