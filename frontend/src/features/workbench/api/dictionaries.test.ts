import { describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  courts: vi.fn(),
  causes: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  createApiClient: () => ({
    get: (path: string, opts: { searchParams: Record<string, string> }) => ({
      json: () => (path === 'courts-data' ? h.courts(opts.searchParams) : h.causes(opts.searchParams)),
    }),
  }),
}))

import { expandCourtQueries, fetchCauses, fetchCourts } from './dictionaries'

describe('expandCourtQueries', () => {
  it('展开常见简称：最高院 / 高院 / 中院 / 法院', () => {
    expect(expandCourtQueries('')).toEqual([])
    expect(expandCourtQueries('  ')).toEqual([])
    expect(expandCourtQueries('某市中级人民法院')).toEqual(['某市中级人民法院'])
    expect(expandCourtQueries('测试中院')).toEqual(['测试中院', '测试中级人民法院'])
    expect(expandCourtQueries('测试高院')).toEqual(['测试高院', '测试高级人民法院'])
    expect(expandCourtQueries('最高法院')).toEqual(['最高法院', '最高人民法院'])
    expect(expandCourtQueries('测试法院')).toEqual(['测试法院', '测试人民法院'])
    // 已经是全称就不再重复展开
    expect(expandCourtQueries('测试人民法院')).toEqual(['测试人民法院'])
  })
})

describe('fetchCourts', () => {
  it('关键词为空不发请求', async () => {
    h.courts.mockReset()
    expect(await fetchCourts('   ')).toEqual([])
    expect(h.courts).not.toHaveBeenCalled()
  })

  it('合并简称展开后的多次查询、去重、跳过空名，单次失败不拖垮其他批次', async () => {
    h.courts.mockReset()
    h.courts.mockImplementation(async (p: { search: string }) => {
      if (p.search === '测试中院') return [{ id: '1', name: '测试市中级人民法院' }]
      if (p.search === '测试中级人民法院') return [{ id: '1', name: '测试市中级人民法院' }, { id: '2', name: '  ' }]
      return []
    })
    const out = await fetchCourts('测试中院')
    expect(out).toEqual([{ value: '测试市中级人民法院', label: '测试市中级人民法院' }])
    expect(h.courts).toHaveBeenCalledTimes(2)
  })

  it('某一路接口报错时返回其余结果', async () => {
    h.courts.mockReset()
    h.courts.mockImplementation(async (p: { search: string }) => {
      if (p.search === '测试中院') throw new Error('boom')
      return [{ id: '2', name: '测试中级人民法院' }]
    })
    const out = await fetchCourts('测试中院')
    expect(out.map((o) => o.value)).toEqual(['测试中级人民法院'])
  })
})

describe('fetchCauses', () => {
  it('关键词为空不发请求', async () => {
    h.causes.mockReset()
    expect(await fetchCauses('')).toEqual([])
    expect(h.causes).not.toHaveBeenCalled()
  })

  it('清洗 raw_name 尾部 -id；重名条目带 code/id 区分；同键去重；空名跳过', async () => {
    h.causes.mockReset()
    h.causes.mockResolvedValue([
      { id: '1', name: '人格权纠纷-11', raw_name: '人格权纠纷', code: 'A' },
      { id: '2', name: '人格权纠纷-12', raw_name: null, code: 'B' },
      { id: '3', name: '人格权纠纷-12', raw_name: null, code: 'B' },
      { id: '4', name: '----', raw_name: '  ' },
      { id: '5', name: '买卖合同纠纷-99', raw_name: '买卖合同纠纷' },
    ])
    const out = await fetchCauses('纠纷')
    expect(out).toEqual([
      { value: '人格权纠纷', label: '人格权纠纷', hint: 'A' },
      { value: '人格权纠纷', label: '人格权纠纷', hint: 'B' },
      { value: '买卖合同纠纷', label: '买卖合同纠纷', hint: undefined },
    ])
  })

  it('重名但没有 code 时用 id 做 hint', async () => {
    h.causes.mockReset()
    h.causes.mockResolvedValue([
      { id: '7', name: '重复案由-1', raw_name: '重复案由', code: null },
      { id: '8', name: '重复案由-2', raw_name: '重复案由', code: '' },
    ])
    const out = await fetchCauses('重复')
    expect(out.map((o) => o.hint)).toEqual(['7', '8'])
  })
})
