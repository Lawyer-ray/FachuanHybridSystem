import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  LEDGER_COLUMN_LEGACY_STORAGE_KEY,
  LEDGER_COLUMN_SPECS,
  LEDGER_COLUMN_STORAGE_KEY,
  LEDGER_MAX_COLUMN_WIDTH,
  LEDGER_MAX_COLUMNS,
  LEDGER_MAX_STATE_BYTES,
  defaultColumnState,
  loadColumnState,
  normalizeColumnState,
  resolveVisibleColumns,
  saveColumnState,
  setColumnWidth,
  setDensity,
  toggleColumn,
  type LedgerColumnState,
} from './ledger-columns'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function fakeStorage(seed: Record<string, string> = {}) {
  const store = new Map<string, string>(Object.entries(seed))
  return {
    store,
    window: {
      localStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => {
          store.set(k, v)
        },
      },
    },
  }
}

describe('LEDGER_COLUMN_SPECS 与 defaultColumnState', () => {
  it('10 列元数据：每列都有 id/label/defaultWidth/minWidth/defaultVisible，宽度不超过上限', () => {
    expect(LEDGER_COLUMN_SPECS).toHaveLength(10)
    const ids = new Set(LEDGER_COLUMN_SPECS.map((c) => c.id))
    expect(ids.size).toBe(10)
    for (const c of LEDGER_COLUMN_SPECS) {
      expect(c.label.length).toBeGreaterThan(0)
      expect(c.minWidth).toBeLessThanOrEqual(c.defaultWidth)
      expect(c.defaultWidth).toBeLessThanOrEqual(LEDGER_MAX_COLUMN_WIDTH)
      expect(typeof c.defaultVisible).toBe('boolean')
    }
    expect(LEDGER_COLUMN_SPECS.filter((c) => c.defaultVisible).length).toBe(8)
    expect(LEDGER_COLUMN_SPECS.find((c) => c.id === 'amount')?.align).toBe('right')
  })

  it('默认状态：按 spec 顺序带默认宽/可见性，density=comfortable，每次新数组', () => {
    const a = defaultColumnState()
    const b = defaultColumnState()
    expect(a.schemaVersion).toBe(2)
    expect(a.density).toBe('comfortable')
    expect(a.columns.map((c) => c.id)).toEqual(LEDGER_COLUMN_SPECS.map((c) => c.id))
    expect(a.columns.find((c) => c.id === 'name')).toEqual({ id: 'name', width: 220, visible: true })
    expect(a.columns.find((c) => c.id === 'deadline')).toEqual({ id: 'deadline', width: 128, visible: false })
    expect(a.columns).not.toBe(b.columns)
  })
})

describe('normalizeColumnState', () => {
  it('null / undefined / 字符串 / 数字 / 数组脏值 → 默认状态', () => {
    const def = defaultColumnState()
    expect(normalizeColumnState(null)).toEqual(def)
    expect(normalizeColumnState(undefined)).toEqual(def)
    expect(normalizeColumnState('bogus')).toEqual(def)
    expect(normalizeColumnState(42)).toEqual(def)
    expect(normalizeColumnState([1, 2, 3])).toEqual(def)
  })

  it('未知列丢弃、缺失列按 spec 补默认、重复 id 只认第一条', () => {
    const raw = {
      schemaVersion: 2,
      density: 'compact',
      columns: [
        { id: 'ghost', width: 200, visible: true },
        { id: 'name', width: 300, visible: true },
        { id: 'name', width: 999, visible: false },
        { id: 'amount', width: 111, visible: false },
      ],
    }
    const out = normalizeColumnState(raw)
    expect(out.columns.map((c) => c.id)).toEqual(LEDGER_COLUMN_SPECS.map((c) => c.id))
    expect(out.columns.find((c) => c.id === 'name')).toEqual({ id: 'name', width: 300, visible: true })
    expect(out.columns.find((c) => c.id === 'amount')).toEqual({ id: 'amount', width: 111, visible: false })
    // 缺失列补默认
    expect(out.columns.find((c) => c.id === 'parties')).toEqual({ id: 'parties', width: 220, visible: true })
    expect(out.density).toBe('compact')
  })

  it('列宽 clamp：低于 minWidth 抬到 minWidth、高于上限压到 480、非数字回落 defaultWidth', () => {
    const raw = {
      schemaVersion: 2,
      columns: [
        { id: 'name', width: 5, visible: true },
        { id: 'numbers', width: 99999, visible: true },
        { id: 'proc', width: '120', visible: true },
        { id: 'parties', width: null, visible: true },
        { id: 'lawyers', width: Number.NaN, visible: true },
      ],
    }
    const out = normalizeColumnState(raw)
    const w = (id: string) => out.columns.find((c) => c.id === id)?.width
    expect(w('name')).toBe(120) // minWidth 120
    expect(w('numbers')).toBe(LEDGER_MAX_COLUMN_WIDTH)
    expect(w('proc')).toBe(96) // 默认宽兜底
    expect(w('parties')).toBe(220)
    expect(w('lawyers')).toBe(130)
  })

  it('visible 非布尔回落 defaultVisible（cause/deadline 默认隐藏）', () => {
    const raw = {
      schemaVersion: 2,
      columns: [
        { id: 'name', width: 220, visible: 'yes' },
        { id: 'cause', width: 168, visible: 0 },
        { id: 'deadline', width: 128, visible: null },
      ],
    }
    const out = normalizeColumnState(raw)
    expect(out.columns.find((c) => c.id === 'name')?.visible).toBe(true)
    expect(out.columns.find((c) => c.id === 'cause')?.visible).toBe(false)
    expect(out.columns.find((c) => c.id === 'deadline')?.visible).toBe(false)
  })

  it('全隐藏保底：启用列全为 false 时至少把第一列（name）亮出来', () => {
    const allHidden = {
      schemaVersion: 2,
      columns: LEDGER_COLUMN_SPECS.map((c) => ({ id: c.id, width: c.defaultWidth, visible: false })),
    }
    const out = normalizeColumnState(allHidden)
    expect(out.columns.filter((c) => c.visible).map((c) => c.id)).toEqual(['name'])
  })

  it('density 兜底：非法值回落 comfortable', () => {
    expect(normalizeColumnState({ schemaVersion: 2, columns: [], density: 'dense' }).density).toBe('comfortable')
    expect(normalizeColumnState({ schemaVersion: 2, columns: [], density: 1 }).density).toBe('comfortable')
    expect(normalizeColumnState({ schemaVersion: 2, columns: [], density: 'compact' }).density).toBe('compact')
  })

  it('v1 迁移：{ widths, hidden, density } → v2（widths 生效、hidden 隐藏、缺的列取默认）', () => {
    const v1 = {
      widths: { name: 340, amount: 9999 },
      hidden: ['parties', 'proc'],
      density: 'compact',
    }
    const out = normalizeColumnState(v1)
    expect(out.schemaVersion).toBe(2)
    expect(out.density).toBe('compact')
    expect(out.columns.find((c) => c.id === 'name')).toEqual({ id: 'name', width: 340, visible: true })
    expect(out.columns.find((c) => c.id === 'amount')).toEqual({
      id: 'amount',
      width: LEDGER_MAX_COLUMN_WIDTH,
      visible: true,
    })
    expect(out.columns.find((c) => c.id === 'parties')?.visible).toBe(false)
    expect(out.columns.find((c) => c.id === 'proc')?.visible).toBe(false)
    expect(out.columns.find((c) => c.id === 'lawyers')).toEqual({ id: 'lawyers', width: 130, visible: true })
  })

  it('v1 迁移：裸可见列 id 数组 → v2（其余隐藏，再保底至少 1 列）', () => {
    const out = normalizeColumnState(['numbers', 'amount'])
    expect(out.density).toBe('comfortable')
    expect(out.columns.filter((c) => c.visible).map((c) => c.id)).toEqual(['numbers', 'amount'])
    const empty = normalizeColumnState([])
    expect(empty.columns.filter((c) => c.visible).map((c) => c.id)).toEqual(['name'])
  })

  it('列数超过 64 或序列化超过 4KB → 回落默认状态', () => {
    const tooMany = {
      schemaVersion: 2,
      columns: Array.from({ length: LEDGER_MAX_COLUMNS + 1 }, (_, i) => ({
        id: `c${i}`,
        width: 100,
        visible: true,
      })),
    }
    expect(normalizeColumnState(tooMany)).toEqual(defaultColumnState())

    const huge = {
      schemaVersion: 2,
      columns: [{ id: 'name', width: 220, visible: true, junk: 'x'.repeat(LEDGER_MAX_STATE_BYTES) }],
    }
    expect(normalizeColumnState(huge)).toEqual(defaultColumnState())
  })

  it('支持自定义 spec：未知 id 按传入 spec 过滤', () => {
    const spec = [
      { id: 'a', label: 'A', defaultWidth: 100, minWidth: 50, defaultVisible: true },
      { id: 'b', label: 'B', defaultWidth: 100, minWidth: 50, defaultVisible: false },
    ]
    const out = normalizeColumnState(
      { schemaVersion: 2, columns: [{ id: 'a', width: 30, visible: true }] },
      spec,
    )
    expect(out.columns).toEqual([
      { id: 'a', width: 50, visible: true },
      { id: 'b', width: 100, visible: false },
    ])
  })
})

describe('setColumnWidth / toggleColumn / setDensity', () => {
  it('setColumnWidth 改宽度并 clamp，原状态不变；未知列原样返回', () => {
    const base = defaultColumnState()
    const widened = setColumnWidth(base, 'name', 400)
    expect(widened.columns.find((c) => c.id === 'name')?.width).toBe(400)
    expect(base.columns.find((c) => c.id === 'name')?.width).toBe(220)
    expect(setColumnWidth(base, 'name', 1).columns.find((c) => c.id === 'name')?.width).toBe(120)
    expect(setColumnWidth(base, 'name', 10000).columns.find((c) => c.id === 'name')?.width).toBe(480)
    expect(setColumnWidth(base, 'nope', 200)).toBe(base)
    // 宽度没变时返回同一引用
    expect(setColumnWidth(base, 'name', 220)).toBe(base)
  })

  it('toggleColumn 翻转可见性；隐藏最后一列可见列时原样返回', () => {
    const base = defaultColumnState()
    const hidden = toggleColumn(base, 'proc')
    expect(hidden.columns.find((c) => c.id === 'proc')?.visible).toBe(false)
    expect(base.columns.find((c) => c.id === 'proc')?.visible).toBe(true)
    expect(toggleColumn(hidden, 'proc').columns.find((c) => c.id === 'proc')?.visible).toBe(true)
    expect(toggleColumn(base, 'ghost')).toBe(base)

    // 只剩一列可见时，再点隐藏被拒绝
    let onlyOne: LedgerColumnState = base
    for (const c of base.columns) {
      if (c.id !== 'name' && c.visible) onlyOne = toggleColumn(onlyOne, c.id)
    }
    expect(onlyOne.columns.filter((c) => c.visible).map((c) => c.id)).toEqual(['name'])
    expect(toggleColumn(onlyOne, 'name')).toBe(onlyOne)
  })

  it('setDensity 只接受 compact / comfortable；同值返回同一引用', () => {
    const base = defaultColumnState()
    const compact = setDensity(base, 'compact')
    expect(compact.density).toBe('compact')
    expect(compact).not.toBe(base)
    expect(compact.columns).toBe(base.columns) // 只换密度，列数组引用可复用
    expect(base.density).toBe('comfortable')
    expect(setDensity(base, 'comfortable')).toBe(base)
    expect(setDensity(base, 'dense' as never)).toBe(base)
  })
})

describe('resolveVisibleColumns', () => {
  it('按 spec 顺序返回可见列与生效宽度', () => {
    const state = setColumnWidth(toggleColumn(defaultColumnState(), 'name'), 'parties', 260)
    const visible = resolveVisibleColumns(state, LEDGER_COLUMN_SPECS)
    expect(visible.map((v) => v.column.id)).toEqual([
      'numbers',
      'proc',
      'parties',
      'lawyers',
      'filed',
      'amount',
      'status',
    ])
    expect(visible.find((v) => v.column.id === 'parties')?.width).toBe(260)
  })
})

describe('loadColumnState / saveColumnState', () => {
  it('无 window 时回落默认，save 不抛错', () => {
    vi.stubGlobal('window', undefined)
    expect(loadColumnState()).toEqual(defaultColumnState())
    expect(() => saveColumnState(defaultColumnState())).not.toThrow()
  })

  it('save 写 v2 键，load 读回；坏 JSON / 脏结构回落默认或归一化', () => {
    const fake = fakeStorage()
    vi.stubGlobal('window', fake.window)

    saveColumnState(setDensity(setColumnWidth(defaultColumnState(), 'numbers', 250), 'compact'))
    const raw = fake.store.get(LEDGER_COLUMN_STORAGE_KEY)
    expect(raw).toBeTruthy()
    expect(JSON.parse(raw!).density).toBe('compact')
    const loaded = loadColumnState()
    expect(loaded.density).toBe('compact')
    expect(loaded.columns.find((c) => c.id === 'numbers')?.width).toBe(250)

    fake.store.set(LEDGER_COLUMN_STORAGE_KEY, '{not-json')
    expect(loadColumnState()).toEqual(defaultColumnState())

    fake.store.set(
      LEDGER_COLUMN_STORAGE_KEY,
      JSON.stringify({ schemaVersion: 2, columns: [{ id: 'name', width: 10, visible: true }] }),
    )
    const fixed = loadColumnState()
    expect(fixed.columns.find((c) => c.id === 'name')?.width).toBe(120)
  })

  it('v2 键缺失时从旧 v1 键迁移（{widths, hidden} 与裸数组）', () => {
    const fake = fakeStorage({
      [LEDGER_COLUMN_LEGACY_STORAGE_KEY]: JSON.stringify({ widths: { name: 350 }, hidden: ['cause'] }),
    })
    vi.stubGlobal('window', fake.window)
    const out = loadColumnState()
    expect(out.columns.find((c) => c.id === 'name')?.width).toBe(350)
    expect(out.columns.find((c) => c.id === 'cause')?.visible).toBe(false)

    fake.store.set(LEDGER_COLUMN_LEGACY_STORAGE_KEY, JSON.stringify(['name', 'numbers']))
    expect(loadColumnState().columns.filter((c) => c.visible).map((c) => c.id)).toEqual(['name', 'numbers'])
  })

  it('localStorage 抛异常（隐私模式/配额）时静默兜底；超 4KB 不写入', () => {
    const throwing = {
      localStorage: {
        getItem: () => {
          throw new Error('denied')
        },
        setItem: () => {
          throw new Error('quota')
        },
      },
    }
    vi.stubGlobal('window', throwing)
    expect(loadColumnState()).toEqual(defaultColumnState())
    expect(() => saveColumnState(defaultColumnState())).not.toThrow()

    const fake = fakeStorage()
    vi.stubGlobal('window', fake.window)
    saveColumnState(defaultColumnState())
    const before = fake.store.get(LEDGER_COLUMN_STORAGE_KEY)
    const bloated = { ...defaultColumnState(), junk: 'x'.repeat(LEDGER_MAX_STATE_BYTES) } as unknown as LedgerColumnState
    saveColumnState(bloated)
    expect(fake.store.get(LEDGER_COLUMN_STORAGE_KEY)).toBe(before)
  })
})
