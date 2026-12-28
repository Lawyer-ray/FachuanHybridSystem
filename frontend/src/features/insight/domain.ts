/**
 * 前端焦点探针纯领域函数（零网络 IO、无 React 依赖）。
 */

export interface FrontendRouteContext {
  targetType: string
  targetId: number | null
  caseId: number | null
  contractId: number | null
  action: string
}

function toPositiveInt(raw: string | undefined): number | null {
  if (!raw || !/^\d+$/.test(raw)) return null
  const num = Number(raw)
  return Number.isSafeInteger(num) && num > 0 ? num : null
}

/**
 * 将前端 pathname 归一为业务坐标（不猜字段，仅按已知路由模板解析）。
 */
export function parseFrontendRouteContext(pathname: string): FrontendRouteContext {
  const clean = pathname.split('?')[0] || '/'

  const reviewMatch = /^\/projects\/(\d+)\/review\/([^/]+)/.exec(clean)
  if (reviewMatch) {
    const contractId = toPositiveInt(reviewMatch[1])
    return {
      targetType: 'contract_review',
      targetId: contractId,
      caseId: null,
      contractId,
      action: 'ui:project_review',
    }
  }

  const projectEditMatch = /^\/projects\/(\d+)\/edit\/?$/.exec(clean)
  if (projectEditMatch) {
    const contractId = toPositiveInt(projectEditMatch[1])
    return {
      targetType: 'contract',
      targetId: contractId,
      caseId: null,
      contractId,
      action: 'ui:project_edit',
    }
  }

  const projectMatch = /^\/projects\/(\d+)\/?$/.exec(clean)
  if (projectMatch) {
    const contractId = toPositiveInt(projectMatch[1])
    return {
      targetType: 'contract',
      targetId: contractId,
      caseId: null,
      contractId,
      action: 'ui:project_detail',
    }
  }

  const prepMatch = /^\/material-prep\/(\d+)\/?$/.exec(clean)
  if (prepMatch) {
    const packId = toPositiveInt(prepMatch[1])
    return {
      targetType: 'material_pack',
      targetId: packId,
      caseId: null,
      contractId: null,
      action: 'ui:material_prep_detail',
    }
  }

  const clientMatch = /^\/clients\/(\d+)\/?$/.exec(clean)
  if (clientMatch) {
    const clientId = toPositiveInt(clientMatch[1])
    return {
      targetType: 'client',
      targetId: clientId,
      caseId: null,
      contractId: null,
      action: 'ui:client_detail',
    }
  }

  if (clean.startsWith('/bot')) {
    return { targetType: 'bot', targetId: null, caseId: null, contractId: null, action: 'ui:bot' }
  }
  if (clean === '/material-prep') {
    return { targetType: 'material_pack', targetId: null, caseId: null, contractId: null, action: 'ui:material_prep' }
  }
  if (clean === '/projects' || clean === '/projects/litigation' || clean === '/projects/nonlitigation') {
    return { targetType: 'contract', targetId: null, caseId: null, contractId: null, action: 'ui:project_list' }
  }
  if (clean === '/clients') {
    return { targetType: 'client', targetId: null, caseId: null, contractId: null, action: 'ui:client_list' }
  }
  if (clean === '/settings') {
    return { targetType: 'settings', targetId: null, caseId: null, contractId: null, action: 'ui:settings' }
  }
  if (clean === '/') {
    return { targetType: 'home', targetId: null, caseId: null, contractId: null, action: 'ui:home' }
  }

  return {
    targetType: 'page',
    targetId: null,
    caseId: null,
    contractId: null,
    action: `ui:nav:${clean.slice(0, 64)}`,
  }
}

/**
 * 判断事件源是否处于可输入元素中（仅用于标记 is_typing 避让打扰，绝不读取输入内容）。
 */
export function isEditableTarget(target: EventTarget | null): boolean {
  if (!target || typeof HTMLElement === 'undefined' || !(target instanceof HTMLElement)) {
    return false
  }
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
    return true
  }
  return target.isContentEditable
}
