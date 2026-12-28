import { describe, expect, it } from 'vitest'

import { parseFrontendRouteContext } from './domain'

describe('parseFrontendRouteContext', () => {
  it('解析项目详情、编辑与合同复审路径', () => {
    expect(parseFrontendRouteContext('/projects/42')).toEqual({
      targetType: 'contract',
      targetId: 42,
      caseId: null,
      contractId: 42,
      action: 'ui:project_detail',
    })

    expect(parseFrontendRouteContext('/projects/42/edit')).toEqual({
      targetType: 'contract',
      targetId: 42,
      caseId: null,
      contractId: 42,
      action: 'ui:project_edit',
    })

    expect(parseFrontendRouteContext('/projects/42/review/task-99')).toEqual({
      targetType: 'contract_review',
      targetId: 42,
      caseId: null,
      contractId: 42,
      action: 'ui:project_review',
    })
  })

  it('解析材料预处理、当事人详情与 Bot 路径', () => {
    expect(parseFrontendRouteContext('/material-prep/15?stage=todo')).toEqual({
      targetType: 'material_pack',
      targetId: 15,
      caseId: null,
      contractId: null,
      action: 'ui:material_prep_detail',
    })

    expect(parseFrontendRouteContext('/clients/7')).toEqual({
      targetType: 'client',
      targetId: 7,
      caseId: null,
      contractId: null,
      action: 'ui:client_detail',
    })

    expect(parseFrontendRouteContext('/projects/litigation')).toEqual({
      targetType: 'contract',
      targetId: null,
      caseId: null,
      contractId: null,
      action: 'ui:project_list',
    })
    expect(parseFrontendRouteContext('/projects/nonlitigation')).toEqual({
      targetType: 'contract',
      targetId: null,
      caseId: null,
      contractId: null,
      action: 'ui:project_list',
    })

    expect(parseFrontendRouteContext('/bot/abc-123').action).toBe('ui:bot')
    expect(parseFrontendRouteContext('/').action).toBe('ui:home')
  })
})
