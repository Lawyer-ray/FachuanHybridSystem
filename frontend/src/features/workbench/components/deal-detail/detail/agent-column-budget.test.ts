/**
 * 案件独立页右侧 Agent 栏的宽度预算状态机（纯逻辑单测）。
 *
 * 口径：
 * - `< 640` 隐藏（宽度 0）；
 * - `640..1099` 默认 32px 竖轨，只有用户手动打开且 `≥ 900` 才 docked；
 * - `≥ 1100` 恒 docked，宽度 `30%` 夹在 336–480。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  AGENT_COLUMN_HIDDEN_WIDTH,
  AGENT_COLUMN_HYSTERESIS,
  AGENT_COLUMN_MAX_WIDTH,
  AGENT_COLUMN_MIN_DOCKED_WIDTH,
  AGENT_COLUMN_MIN_WIDTH,
  AGENT_COLUMN_OPEN_STORAGE_KEY,
  AGENT_COLUMN_RAIL_WIDTH,
  decideAgentColumn,
  loadAgentColumnOpen,
  nextAgentColumnMode,
  saveAgentColumnOpen,
} from './agent-column-budget'

const closed = { hasUnread: false, userOpen: false, typing: false }
const userOpen = { hasUnread: false, userOpen: true, typing: false }

describe('decideAgentColumn 边界', () => {
  it('非正数 / 非有限宽按未测到处理：回退 docked 360（不闪隐藏）', () => {
    expect(decideAgentColumn(0, closed)).toEqual({ mode: 'docked', width: 360 })
    expect(decideAgentColumn(-10, closed)).toEqual({ mode: 'docked', width: 360 })
    expect(decideAgentColumn(Number.NaN, closed)).toEqual({ mode: 'docked', width: 360 })
    expect(decideAgentColumn(Number.POSITIVE_INFINITY, closed)).toEqual({ mode: 'docked', width: 360 })
  })

  it('639 隐藏（宽度 0）', () => {
    expect(decideAgentColumn(639, closed)).toEqual({ mode: 'hidden', width: 0 })
    expect(decideAgentColumn(AGENT_COLUMN_HIDDEN_WIDTH - 1, userOpen)).toEqual({ mode: 'hidden', width: 0 })
  })

  it('640 起默认 32px 竖轨；未手动打开时 899/900/1099 都还是 rail', () => {
    expect(decideAgentColumn(640, closed)).toEqual({ mode: 'rail', width: AGENT_COLUMN_RAIL_WIDTH })
    expect(decideAgentColumn(899, closed)).toEqual({ mode: 'rail', width: AGENT_COLUMN_RAIL_WIDTH })
    expect(decideAgentColumn(900, closed)).toEqual({ mode: 'rail', width: AGENT_COLUMN_RAIL_WIDTH })
    expect(decideAgentColumn(1099, closed)).toEqual({ mode: 'rail', width: AGENT_COLUMN_RAIL_WIDTH })
  })

  it('用户手动打开：899 仍不够（<900）保持 rail，900 与 1099 转 docked 且宽度夹到下限 336', () => {
    expect(decideAgentColumn(899, userOpen)).toEqual({ mode: 'rail', width: AGENT_COLUMN_RAIL_WIDTH })
    expect(decideAgentColumn(900, userOpen)).toEqual({ mode: 'docked', width: AGENT_COLUMN_MIN_WIDTH })
    expect(decideAgentColumn(1099, userOpen)).toEqual({ mode: 'docked', width: AGENT_COLUMN_MIN_WIDTH })
  })

  it('1100 起恒 docked（不用手动打开），宽度 30% 夹在 336–480', () => {
    expect(decideAgentColumn(AGENT_COLUMN_MIN_DOCKED_WIDTH, closed)).toEqual({
      mode: 'docked',
      width: AGENT_COLUMN_MIN_WIDTH,
    })
    expect(decideAgentColumn(1200, closed)).toEqual({ mode: 'docked', width: 360 })
    expect(decideAgentColumn(1600, closed)).toEqual({ mode: 'docked', width: AGENT_COLUMN_MAX_WIDTH })
  })

  it('超宽屏不再继续放大：2400 仍封顶 480', () => {
    expect(decideAgentColumn(2400, closed)).toEqual({ mode: 'docked', width: AGENT_COLUMN_MAX_WIDTH })
    expect(AGENT_COLUMN_MIN_WIDTH).toBe(336)
    expect(AGENT_COLUMN_MAX_WIDTH).toBe(480)
  })
})

describe('nextAgentColumnMode', () => {
  it('typing 时不自动收：docked 在窄到 rail 的宽度下仍保持 docked', () => {
    expect(nextAgentColumnMode('docked', 900, { hasUnread: false, userOpen: false, typing: true })).toBe('docked')
    expect(nextAgentColumnMode('rail', 900, { hasUnread: false, userOpen: false, typing: true })).toBe('rail')
    // 当前本来就是 hidden 时 typing 不拦截（该隐藏仍隐藏）
    expect(nextAgentColumnMode('hidden', 500, { hasUnread: false, userOpen: false, typing: true })).toBe('hidden')
  })

  it('滞回：docked 在 1060..1099 仍保持 docked，1059 退 rail', () => {
    const threshold = AGENT_COLUMN_MIN_DOCKED_WIDTH - AGENT_COLUMN_HYSTERESIS
    expect(threshold).toBe(1060)
    expect(nextAgentColumnMode('docked', 1099, closed)).toBe('docked')
    expect(nextAgentColumnMode('docked', 1060, closed)).toBe('docked')
    expect(nextAgentColumnMode('docked', 1059, closed)).toBe('rail')
    expect(nextAgentColumnMode('docked', 640, closed)).toBe('rail')
  })

  it('rail 不会因滞回被吸回 docked：1060 仍 rail，到 1100 才 docked', () => {
    expect(nextAgentColumnMode('rail', 1060, closed)).toBe('rail')
    expect(nextAgentColumnMode('rail', 1099, closed)).toBe('rail')
    expect(nextAgentColumnMode('rail', 1100, closed)).toBe('docked')
  })

  it('hasUnread 不自动展开：rail 仍是 rail（红点只点亮，不抢宽度）', () => {
    const unread = { hasUnread: true, userOpen: false, typing: false }
    expect(decideAgentColumn(900, unread).mode).toBe('rail')
    expect(nextAgentColumnMode('rail', 900, unread)).toBe('rail')
    expect(nextAgentColumnMode('rail', 1099, unread)).toBe('rail')
  })

  it('窄于 640 一律隐藏（含 docked 当前态）', () => {
    expect(nextAgentColumnMode('docked', 639, closed)).toBe('hidden')
    expect(nextAgentColumnMode('rail', 639, closed)).toBe('hidden')
  })
})

function memoryStorage(): Storage {
  const map = new Map<string, string>()
  return {
    get length() {
      return map.size
    },
    clear: () => map.clear(),
    getItem: (k) => map.get(k) ?? null,
    key: (i) => Array.from(map.keys())[i] ?? null,
    removeItem: (k) => {
      map.delete(k)
    },
    setItem: (k, v) => {
      map.set(k, v)
    },
  }
}

describe('loadAgentColumnOpen / saveAgentColumnOpen', () => {
  let store: Storage
  beforeEach(() => {
    store = memoryStorage()
    vi.stubGlobal('localStorage', store)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('默认关闭（键不存在读 false）；存 true 读 true；存 false 读 false', () => {
    expect(loadAgentColumnOpen()).toBe(false)
    saveAgentColumnOpen(true)
    expect(store.getItem(AGENT_COLUMN_OPEN_STORAGE_KEY)).toBe('1')
    expect(loadAgentColumnOpen()).toBe(true)
    saveAgentColumnOpen(false)
    expect(store.getItem(AGENT_COLUMN_OPEN_STORAGE_KEY)).toBe('0')
    expect(loadAgentColumnOpen()).toBe(false)
  })

  it('幂等：反复存同一个值结果不变', () => {
    saveAgentColumnOpen(true)
    saveAgentColumnOpen(true)
    expect(loadAgentColumnOpen()).toBe(true)
    expect(store.getItem(AGENT_COLUMN_OPEN_STORAGE_KEY)).toBe('1')
    saveAgentColumnOpen(false)
    saveAgentColumnOpen(false)
    expect(loadAgentColumnOpen()).toBe(false)
    expect(store.length).toBe(1)
  })

  it('localStorage 抛错（隐私模式 / 配额）时读回落 false、写不抛出', () => {
    const broken: Storage = {
      ...memoryStorage(),
      getItem: () => {
        throw new Error('denied')
      },
      setItem: () => {
        throw new Error('quota')
      },
    }
    vi.stubGlobal('localStorage', broken)
    expect(loadAgentColumnOpen()).toBe(false)
    expect(() => saveAgentColumnOpen(true)).not.toThrow()
  })
})
