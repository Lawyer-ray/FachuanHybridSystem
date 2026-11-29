// @vitest-environment jsdom
/**
 * 绑定文件夹的候选源：**缓存口径**与**失败不入缓存**。
 *
 * 两条都是「省请求」与「别让人永远看不到变化」之间的取舍：
 * ① 候选集不随查询词变化，所以按 `origin:refId` 缓存，一次打开菜单只发一轮；
 * ② 读失败**不能**缓存——用户在详情页重新绑定目录后重试，必须能看到新结果。
 * 另外下钻是 `allSettled`：某个子目录不可读（换机器 / 权限变了）只跳过它。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    path: string
    opts?: Record<string, unknown>
  }
  const calls: Call[] = []
  const replies = new Map<string, unknown>()
  const failures = new Map<string, unknown>()
  return {
    calls,
    replies,
    failures,
    fake: {
      get: (path: string, opts?: Record<string, unknown>) => {
        calls.push({ path, opts })
        return {
          json: async () => {
            const subpath = (opts?.searchParams as { subpath?: string } | undefined)?.subpath ?? ''
            const key = `${path}|${subpath}`
            if (failures.has(key)) throw failures.get(key)
            return replies.get(key) ?? { browsable: true, folders: [], files: [] }
          },
        }
      },
    },
  }
})

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  api: h.fake,
}))

import {
  SCOPE_SUBDIR_SCAN,
  clearScopeFolderRowsCache,
  fetchCaseFolderEntries,
  fetchContractFolderEntries,
  fetchScopeFolderEntries,
  loadScopeFolderRows,
} from './folders'

const CASE_SCOPE = { origin: 'case', refId: 488 } as const
const CONTRACT_SCOPE = { origin: 'contract', refId: 448 } as const

beforeEach(() => {
  h.calls.length = 0
  h.replies.clear()
  h.failures.clear()
  clearScopeFolderRowsCache()
})

describe('端点选择', () => {
  it('合同 / 案件各走自己的前缀，subpath 为空时不传查询参数', async () => {
    await fetchContractFolderEntries(448)
    expect(h.calls[0]).toMatchObject({ path: 'contracts/448/folder-entries' })
    expect((h.calls[0]!.opts as { searchParams: unknown }).searchParams).toEqual({})

    await fetchCaseFolderEntries(488, '1-一审')
    expect(h.calls[1]).toMatchObject({ path: 'cases/488/folder-entries' })
    expect((h.calls[1]!.opts as { searchParams: unknown }).searchParams).toEqual({ subpath: '1-一审' })
  })

  it('abort signal 只在给了的时候带（没给不要塞 undefined）', async () => {
    await fetchContractFolderEntries(448, '', undefined)
    expect(h.calls[0]!.opts as Record<string, unknown>).not.toHaveProperty('signal')

    const ctl = new AbortController()
    await fetchContractFolderEntries(448, '', ctl.signal)
    expect((h.calls[1]!.opts as { signal: AbortSignal }).signal).toBe(ctl.signal)
  })

  it('按 origin 分派：case → 案件端点，contract → 合同端点', async () => {
    await fetchScopeFolderEntries(CASE_SCOPE)
    expect(h.calls.at(-1)!.path).toBe('cases/488/folder-entries')

    await fetchScopeFolderEntries(CONTRACT_SCOPE)
    expect(h.calls.at(-1)!.path).toBe('contracts/448/folder-entries')
  })
})

describe('loadScopeFolderRows：缓存 + 下钻', () => {
  it('根层 + 前 N 个子目录的文书合并，且按 origin:refId 缓存（第二次不再发请求）', async () => {
    h.replies.set('contracts/448/folder-entries|', {
      browsable: true,
      folders: [{ name: '1-一审', subpath: '1-一审' }],
      files: [{ name: '合同.pdf', subpath: '合同.pdf', size: 10 }],
    })
    h.replies.set('contracts/448/folder-entries|1-一审', {
      browsable: true,
      folders: [],
      files: [{ name: '起诉状.pdf', subpath: '1-一审/起诉状.pdf', size: 20 }],
    })

    const rows = await loadScopeFolderRows(CONTRACT_SCOPE)
    expect(rows).toMatchObject({ browsable: true, message: null })
    expect(rows.files.map((f) => f.name)).toEqual(['合同.pdf', '起诉状.pdf'])

    const callsAfterFirst = h.calls.length
    await loadScopeFolderRows(CONTRACT_SCOPE)
    expect(h.calls.length).toBe(callsAfterFirst)
  })

  it('不同范围各自一份缓存', async () => {
    await loadScopeFolderRows(CONTRACT_SCOPE)
    await loadScopeFolderRows(CASE_SCOPE)
    expect(h.calls.map((c) => c.path)).toEqual([
      'contracts/448/folder-entries',
      'cases/488/folder-entries',
    ])
  })

  it('根层不可浏览：直接回 browsable=false 与后端原因，不继续下钻', async () => {
    h.replies.set('cases/488/folder-entries|', { browsable: false, message: '尚未绑定文件夹' })
    await expect(loadScopeFolderRows(CASE_SCOPE)).resolves.toEqual({
      browsable: false,
      message: '尚未绑定文件夹',
      folders: [],
      files: [],
    })
    expect(h.calls).toHaveLength(1)
  })

  it('message 缺省时收成 null（下游类型是 string | null）', async () => {
    h.replies.set('cases/488/folder-entries|', { browsable: false })
    await expect(loadScopeFolderRows(CASE_SCOPE)).resolves.toMatchObject({ message: null })
  })

  it('单个子目录读失败只跳过它，不影响其余候选', async () => {
    h.replies.set('contracts/448/folder-entries|', {
      browsable: true,
      folders: [
        { name: 'A', subpath: 'A' },
        { name: 'B', subpath: 'B' },
      ],
      files: [],
    })
    h.failures.set('contracts/448/folder-entries|A', new Error('权限变了'))
    h.replies.set('contracts/448/folder-entries|B', {
      browsable: true,
      folders: [],
      files: [{ name: 'B-文书.pdf', subpath: 'B/B-文书.pdf', size: 1 }],
    })

    const rows = await loadScopeFolderRows(CONTRACT_SCOPE)
    expect(rows.files.map((f) => f.name)).toEqual(['B-文书.pdf'])
  })

  it('只下钻前 SCOPE_SUBDIR_SCAN 层（请求数有上界）', async () => {
    const many = Array.from({ length: SCOPE_SUBDIR_SCAN + 3 }, (_, i) => ({ name: `d${i}`, subpath: `d${i}` }))
    h.replies.set('contracts/448/folder-entries|', { browsable: true, folders: many, files: [] })
    await loadScopeFolderRows(CONTRACT_SCOPE)
    expect(h.calls).toHaveLength(1 + SCOPE_SUBDIR_SCAN)
  })

  it('根层读失败要抛，且**不进缓存**（重新绑定后重试能看到变化）', async () => {
    h.failures.set('contracts/448/folder-entries|', new Error('网络中断'))
    await expect(loadScopeFolderRows(CONTRACT_SCOPE)).rejects.toThrow('网络中断')

    h.failures.clear()
    h.replies.set('contracts/448/folder-entries|', {
      browsable: true,
      folders: [],
      files: [{ name: '新目录.pdf', subpath: '新目录.pdf', size: 1 }],
    })
    await expect(loadScopeFolderRows(CONTRACT_SCOPE)).resolves.toMatchObject({
      files: [expect.objectContaining({ name: '新目录.pdf' })],
    })
  })

  it('clearScopeFolderRowsCache 之后会重新拉（绑定文件夹变更时用）', async () => {
    await loadScopeFolderRows(CONTRACT_SCOPE)
    const before = h.calls.length
    clearScopeFolderRowsCache()
    await loadScopeFolderRows(CONTRACT_SCOPE)
    expect(h.calls.length).toBeGreaterThan(before)
  })
})
