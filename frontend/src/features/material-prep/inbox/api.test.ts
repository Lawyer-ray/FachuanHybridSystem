/**
 * 收件箱 API 封装单测（node 环境）。
 *
 * 重点不是「能发出请求」，而是**参数怎么拼**：
 * - source 档位是后端 source_type 的多值串，'all' 必须**显式传**外来来源白名单
 *   （省略该参数会让后端返回全表，把材料包一起捞进来；传空串则会被后端
 *   当成一个来源过滤，结果集变空——这类 bug 在页面上表现为「切换分类后
 *   什么都没了」，很难一眼看出来）；
 * - unread_only 用 'true' 字符串；
 * - search 去空白后为空则不传。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const clients = vi.hoisted(() => {
  const made: { prefix: string; get: ReturnType<typeof vi.fn>; post: ReturnType<typeof vi.fn> }[] = []
  return { made }
})

vi.mock('@/lib/api', () => ({
  createApiClient: ({ prefix }: { prefix: string }) => {
    const api = {
      prefix,
      get: vi.fn(() => ({ json: async () => [] })),
      post: vi.fn(() => ({ json: async () => ({ ok: true, message_id: 1, is_read: true, read_at: null, pack_id: 5 }) })),
    }
    clients.made.push(api)
    return api
  },
}))

function client() {
  const c = clients.made.find((x) => x.prefix === '/api/v1/inbox')
  if (!c) throw new Error('inbox 客户端未创建')
  return c
}

/** 取第 n 次 get/post 的 searchParams（测试里断言参数拼装） */
function paramsOf(n = 0): Record<string, string> {
  return (client().get.mock.calls[n]?.[1] as { searchParams: Record<string, string> } | undefined)!.searchParams
}

beforeEach(() => {
  clients.made.length = 0
  vi.resetModules()
})

describe('listInbox', () => {
  it("source='all' 必须显式传「外来来源」白名单，不能省略", async () => {
    // 这是本模块最关键的一条：省略 source_type 会让后端返回全表，把材料包
    // （manual_upload / client_upload）也捞进收件箱——那些属于一级导航的另一支，
    // 同一份材料就会在「收件箱」和「待处理」各出现一次，两个角标互相矛盾。
    const { listInbox: fresh } = await import('./api')
    await fresh()
    const params = paramsOf()
    expect(params.source_type).toBe('court,imap,court_sms')
    expect(params.source_type).not.toContain('manual_upload')
    expect(params.source_type).not.toContain('client_upload')
    // 默认仍要带 limit（后端默认 500，前端显式传更小的一页）
    expect(params.limit).toBe('50')
  })

  it('cursor 原样透传（keyset 游标不在前端解析/重算）', async () => {
    const { listInbox: fresh } = await import('./api')
    await fresh({ cursor: '2026-12-22T10:00:00+08:00|123' })
    expect(paramsOf().cursor).toBe('2026-12-22T10:00:00+08:00|123')
    // 不传 cursor 时不发空字符串（后端会把空串当成非法游标或无效过滤）
    await fresh({})
    expect(paramsOf(1)).not.toHaveProperty('cursor')
  })

  it('inboxCursorOf：取最后一条的 received_at 原文 + id 拼游标', async () => {
    const { inboxCursorOf } = await import('./api')
    expect(inboxCursorOf([])).toBeUndefined()
    expect(inboxCursorOf([{ id: 1, received_at: 'a' } as never])).toBe('a|1')
    expect(inboxCursorOf([{ id: 1, received_at: 'a' } as never, { id: 2, received_at: 'b' } as never])).toBe('b|2')
  })

  it('单值档位原样透传', async () => {
    const { listInbox: fresh } = await import('./api')
    await fresh({ source: 'imap' })
    expect(paramsOf().source_type).toBe('imap')
  })

  it('单值档位透传', async () => {
    const { listInbox: fresh } = await import('./api')
    await fresh({ source: 'court' })
    expect(paramsOf().source_type).toBe('court')
  })

  it('unreadOnly 拼成字符串 true；false 时不传', async () => {
    const { listInbox: fresh } = await import('./api')
    await fresh({ unreadOnly: true })
    expect(paramsOf().unread_only).toBe('true')
    await fresh({ unreadOnly: false })
    expect(paramsOf(1)).not.toHaveProperty('unread_only')
  })

  it('search 去空白；纯空白不传', async () => {
    const { listInbox: fresh } = await import('./api')
    await fresh({ search: '  判决书  ' })
    expect(paramsOf().search).toBe('判决书')
    await fresh({ search: '   ' })
    expect(paramsOf(1)).not.toHaveProperty('search')
  })

  it('请求路径是 messages（前缀由客户端承担）', async () => {
    const { listInbox: fresh } = await import('./api')
    await fresh()
    expect(client().get.mock.calls[0]?.[0]).toBe('messages')
  })
})

describe('listInboxCounts', () => {
  it('GET messages/counts，带 source_type 与 search，不带 unread_only', async () => {
    const { listInboxCounts: fresh } = await import('./api')
    await fresh({ source: 'imap', search: '  判决书  ' })
    expect(client().get.mock.calls[0]?.[0]).toBe('messages/counts')
    const params = paramsOf()
    expect(params.source_type).toBe('imap')
    expect(params.search).toBe('判决书')
    expect(params).not.toHaveProperty('unread_only')
  })

  it('inboxCountsKey：默认值与显式默认归一，source/search 变化分开缓存', async () => {
    const { inboxCountsKey } = await import('./api')
    expect(inboxCountsKey({})).toEqual(inboxCountsKey({ source: 'all', search: '' }))
    expect(inboxCountsKey({ source: 'imap' })).not.toEqual(inboxCountsKey({ source: 'court' }))
    expect(inboxCountsKey({ search: 'a' })).not.toEqual(inboxCountsKey({ search: '' }))
  })
})

describe('setReadState', () => {
  it('POST messages/{id}/read，body 带 { read }', async () => {
    const { setReadState: fresh } = await import('./api')
    await fresh(9, false)
    expect(client().post.mock.calls[0]?.[0]).toBe('messages/9/read')
    expect(client().post.mock.calls[0]?.[1]).toEqual({ json: { read: false } })
  })
})

describe('convertToPack', () => {
  it('POST messages/{id}/convert', async () => {
    const { convertToPack: fresh } = await import('./api')
    await fresh(9)
    expect(client().post.mock.calls[0]?.[0]).toBe('messages/9/convert')
  })

  it('返回里的 pack_id 即材料包 id', async () => {
    const { convertToPack: fresh } = await import('./api')
    const res = await fresh(9)
    expect(res.pack_id).toBe(5)
  })
})

describe('attachmentUrl', () => {
  it('inline / download 用不同端点后缀', async () => {
    const { attachmentUrl } = await import('./api')
    expect(attachmentUrl(3, 1, true)).toBe('/api/v1/inbox/messages/3/attachments/1/preview')
    expect(attachmentUrl(3, 1, false)).toBe('/api/v1/inbox/messages/3/attachments/1/download')
  })
})

describe('inboxListKey：同一份请求只能有一种 key 写法', () => {
  it('缺省 params 与「显式默认值」归一到同一个 key（否则同一份列表会被重复请求）', async () => {
    const { inboxListKey } = await import('./api')
    expect(inboxListKey({})).toEqual(inboxListKey({ source: 'all', unreadOnly: false, search: '' }))
    // 首尾空白不该造出第二个 key（listInbox 发出的请求已 trim）
    expect(inboxListKey({ search: '  判决书  ' })).toEqual(inboxListKey({ search: '判决书' }))
  })

  it('真不同的筛选仍然分开缓存', async () => {
    const { inboxListKey } = await import('./api')
    expect(inboxListKey({ unreadOnly: true })).not.toEqual(inboxListKey({ unreadOnly: false }))
    expect(inboxListKey({ source: 'court_sms' })).not.toEqual(inboxListKey({ source: 'all' }))
    expect(inboxListKey({ search: '判决书' })).not.toEqual(inboxListKey({ search: '' }))
  })

  it('以 INBOX_LIST_KEY 为前缀（乐观更新与失效按前缀匹配）', async () => {
    const { inboxListKey, INBOX_LIST_KEY } = await import('./api')
    expect(inboxListKey({ source: 'court_sms' }).slice(0, 1)).toEqual([...INBOX_LIST_KEY])
  })
})
