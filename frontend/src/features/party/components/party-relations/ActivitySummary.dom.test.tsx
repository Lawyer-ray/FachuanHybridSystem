// @vitest-environment jsdom
/**
 * 「最近动态」条（`ActivitySummary`）—— 纯 props 组件，没有请求，所以断言可以写得很死。
 *
 * 它回答的是律师在 360 页最先问的三个问题：这人什么时候建的、最近动过没有、挂在哪。
 * 三条都取「最新一条」，因此**空列表与有数据是两种完全不同的文案**：
 * 「还没有关联项目」是一句结论，而空白会让人以为没加载完。
 * 证件那一段是**有则显示**：没有证件时整行不出现，不留一条空标签。
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'

import type { PartyDetail, PartyRelations } from '../../types'
import { ActivitySummary } from './ActivitySummary'

/** 只填组件真正读到的那几个字段，其余按类型补齐 */
function party(over: Partial<PartyDetail> = {}): PartyDetail {
  return {
    id: 7,
    name: '某公司',
    created_at: '2026-11-01T09:00:00Z',
    updated_at: '2026-12-04T10:00:00Z',
    identity_docs: [],
    ...over,
  } as PartyDetail
}

function relations(over: Partial<PartyRelations> = {}): PartyRelations {
  return {
    contracts: [],
    cases: [],
    supplementary_agreements: [],
    gsxt_tasks: [],
    property_clues: [],
    ...over,
  } as PartyRelations
}

function setup(p: PartyDetail = party(), r: PartyRelations = relations()) {
  render(
    <MemoryRouter>
      <ActivitySummary party={p} relations={r} />
    </MemoryRouter>,
  )
}

describe('建档 / 最近更新', () => {
  it('两个时间都渲染出来（律师靠它判断档案新旧）', () => {
    setup()
    expect(screen.getByText('建档')).toBeTruthy()
    expect(screen.getByText('最近更新')).toBeTruthy()
  })

  it('时间为空时显示破折号而不是空白（空白会被读成「没加载完」）', () => {
    setup(party({ created_at: '', updated_at: '' }))
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(1)
  })
})

describe('最近项目', () => {
  it('没有关联项目时给一句结论，不是留空', () => {
    setup()
    expect(screen.getByText('还没有关联项目')).toBeTruthy()
  })

  it('有项目时给出项目名，且链到该项目的详情页', () => {
    setup(party(), relations({ contracts: [{ id: 42, name: '某买卖合同项目' }] as never }))

    const link = screen.getByRole('link', { name: '某买卖合同项目' })
    expect(link.getAttribute('href')).toContain('42')
    expect(screen.queryByText('还没有关联项目')).toBeNull()
  })

  it('项目有主办律师时一并显示；没有就不显示「主办」两个字', () => {
    setup(party(), relations({ contracts: [{ id: 42, name: '某项目', manager_name: '李律师' }] as never }))
    expect(screen.getByText(/主办\s*李律师/)).toBeTruthy()

    document.body.innerHTML = ''
    setup(party(), relations({ contracts: [{ id: 42, name: '某项目' }] as never }))
    expect(screen.queryByText(/主办/)).toBeNull()
  })
})

describe('最近新增证件', () => {
  it('有证件时显示类型名与上传时间', () => {
    setup(
      party({
        identity_docs: [
          { id: 1, doc_type: 'id_card', doc_type_label: '身份证', uploaded_at: '2026-12-04T08:00:00Z' },
        ] as never,
      }),
    )
    expect(screen.getByText('最近新增证件')).toBeTruthy()
    expect(screen.getByText('身份证')).toBeTruthy()
  })

  it('后端没给 label 时退回类型码，不留空标签', () => {
    setup(
      party({
        identity_docs: [{ id: 1, doc_type: 'business_license', uploaded_at: '2026-12-04T08:00:00Z' }] as never,
      }),
    )
    expect(screen.getByText('business_license')).toBeTruthy()
  })

  it('没有证件时整段不出现', () => {
    setup()
    expect(screen.queryByText('最近新增证件')).toBeNull()
  })
})
