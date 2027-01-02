import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  MAX_OVERVIEW_BLOCKS,
  OVERVIEW_BLOCK_IDS,
  OVERVIEW_ORDER_STORAGE_KEY,
  PINNED_FIRST,
  defaultOrder,
  loadOrder,
  moveBlock,
  normalizeOrder,
  saveOrder,
  serializeOrder,
  type OverviewBlockId,
} from './overview-block-order'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('defaultOrder', () => {
  it('返回默认 6 块（不含利冲），首块是钉住块，且每次是新数组', () => {
    const a = defaultOrder()
    const b = defaultOrder()
    expect(a).toEqual([...OVERVIEW_BLOCK_IDS])
    expect(a).toEqual(['readiness-material', 'basic', 'numbers', 'parties', 'lawyers', 'ledger'])
    expect(a[0]).toBe(PINNED_FIRST)
    expect(a).not.toBe(b)
    a.pop()
    expect(b).toHaveLength(OVERVIEW_BLOCK_IDS.length)
  })
})

describe('normalizeOrder', () => {
  it('null / 字符串 / 空对象 / 数字 → 默认序', () => {
    expect(normalizeOrder(null)).toEqual(defaultOrder())
    expect(normalizeOrder('x')).toEqual(defaultOrder())
    expect(normalizeOrder({})).toEqual(defaultOrder())
    expect(normalizeOrder(42)).toEqual(defaultOrder())
    expect(normalizeOrder(undefined)).toEqual(defaultOrder())
  })

  it('接受 { schemaVersion: 1, order: [...] } 与裸 string[] 两种形状', () => {
    const swapped: OverviewBlockId[] = ['readiness-material', 'numbers', 'basic', 'parties', 'lawyers', 'ledger']
    expect(normalizeOrder({ schemaVersion: 1, order: swapped })).toEqual(swapped)
    expect(normalizeOrder([...swapped])).toEqual(swapped)
  })

  it('旧存储里残留的 conflict 与未知 id 一律自动丢弃、去重、缺失按默认序补尾', () => {
    const raw = {
      schemaVersion: 1,
      order: ['__unknown__', 'conflict', 'numbers', 'numbers', 'basic', 123, null, 'readiness-material'],
    }
    expect(normalizeOrder(raw)).toEqual([
      'readiness-material',
      'numbers',
      'basic',
      'parties',
      'lawyers',
      'ledger',
    ])
  })

  it('首块被挪到别处 / 缺失时，强制回到首位', () => {
    const raw = ['basic', 'numbers', 'readiness-material', 'parties', 'lawyers', 'ledger']
    expect(normalizeOrder(raw)).toEqual([
      'readiness-material',
      'basic',
      'numbers',
      'parties',
      'lawyers',
      'ledger',
    ])
    expect(normalizeOrder(['basic', 'numbers'])).toEqual([
      'readiness-material',
      'basic',
      'numbers',
      'parties',
      'lawyers',
      'ledger',
    ])
  })

  it('超 MAX_OVERVIEW_BLOCKS 截断', () => {
    const many = Array.from({ length: MAX_OVERVIEW_BLOCKS + 20 }, () => 'basic')
    const res = normalizeOrder(many)
    expect(res.length).toBeLessThanOrEqual(MAX_OVERVIEW_BLOCKS)
    expect(res).toEqual(defaultOrder())
  })

  it('支持自定义 knownIds：仅保留已知、缺失去重后按 knownIds 序补尾', () => {
    const known = ['b', 'a', 'c']
    expect(normalizeOrder(['a', 'x', 'a'], known)).toEqual(['a', 'b', 'c'])
    expect(normalizeOrder(['b', 'readiness-material'], ['readiness-material', 'b'])).toEqual([
      'readiness-material',
      'b',
    ])
  })
})

describe('moveBlock', () => {
  it('正常交换：下移 / 上移返回新数组', () => {
    const base = defaultOrder()
    const down = moveBlock(base, 'basic', 1)
    expect(down).toEqual(['readiness-material', 'numbers', 'basic', 'parties', 'lawyers', 'ledger'])
    expect(base).toEqual(defaultOrder())
    expect(down).not.toBe(base)

    const up = moveBlock(down, 'basic', -1)
    expect(up).toEqual(defaultOrder())
  })

  it('首块不可移：上移 / 下移都原样返回', () => {
    const base = defaultOrder()
    expect(moveBlock(base, PINNED_FIRST, 1)).toBe(base)
    expect(moveBlock(base, PINNED_FIRST, -1)).toBe(base)
  })

  it('越界不动：第二位块上移撞到钉住首块、末位块下移均原样返回', () => {
    const base = defaultOrder()
    expect(moveBlock(base, 'basic', -1)).toBe(base)
    expect(moveBlock(base, 'ledger', 1)).toBe(base)
  })

  it('未知 id 原样返回', () => {
    const base = defaultOrder()
    expect(moveBlock(base, 'nope' as OverviewBlockId, 1)).toBe(base)
  })
})

describe('serializeOrder', () => {
  it('包成 schemaVersion=1 且不共享数组引用', () => {
    const base = defaultOrder()
    const out = serializeOrder(base)
    expect(out).toEqual({ schemaVersion: 1, order: base })
    expect(out.order).not.toBe(base)
  })
})

describe('loadOrder / saveOrder', () => {
  it('无 window 时 loadOrder 回落 defaultOrder，saveOrder 不抛错', () => {
    vi.stubGlobal('window', undefined)
    expect(loadOrder()).toEqual(defaultOrder())
    expect(() => saveOrder(defaultOrder())).not.toThrow()
  })

  it('saveOrder 写 localStorage，loadOrder 读回并归一化', () => {
    const store = new Map<string, string>()
    const fakeWindow = {
      localStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => {
          store.set(k, v)
        },
      },
    }
    vi.stubGlobal('window', fakeWindow)

    saveOrder(['readiness-material', 'numbers', 'basic', 'parties', 'lawyers', 'ledger'])
    const raw = store.get(OVERVIEW_ORDER_STORAGE_KEY)
    expect(raw).toBeTruthy()
    expect(JSON.parse(raw!)).toEqual({
      schemaVersion: 1,
      order: ['readiness-material', 'numbers', 'basic', 'parties', 'lawyers', 'ledger'],
    })
    expect(loadOrder()).toEqual(['readiness-material', 'numbers', 'basic', 'parties', 'lawyers', 'ledger'])
  })

  it('localStorage 里是坏 JSON / 脏结构 → 回落默认序 / 归一化', () => {
    const store = new Map<string, string>([[OVERVIEW_ORDER_STORAGE_KEY, '{not-json']])
    const fakeWindow = {
      localStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => {
          store.set(k, v)
        },
      },
    }
    vi.stubGlobal('window', fakeWindow)
    expect(loadOrder()).toEqual(defaultOrder())

    store.set(OVERVIEW_ORDER_STORAGE_KEY, JSON.stringify({ schemaVersion: 1, order: ['numbers', 'conflict', 'bogus'] }))
    expect(loadOrder()).toEqual([
      'readiness-material',
      'numbers',
      'basic',
      'parties',
      'lawyers',
      'ledger',
    ])
  })

  it('localStorage 抛异常（隐私模式/配额）时静默兜底', () => {
    const throwingWindow = {
      localStorage: {
        getItem: () => {
          throw new Error('denied')
        },
        setItem: () => {
          throw new Error('quota')
        },
      },
    }
    vi.stubGlobal('window', throwingWindow)
    expect(loadOrder()).toEqual(defaultOrder())
    expect(() => saveOrder(defaultOrder())).not.toThrow()
  })
})
