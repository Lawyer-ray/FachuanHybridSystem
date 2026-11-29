import { beforeEach, describe, expect, it } from 'vitest'

import { STAGE_DEFAULT_VIEW } from './desk-toolbar-types'
import { rememberViewMode, resetViewModePreference, resolveViewMode } from './view-mode-pref'

/**
 * 「列表 / 卡片」形态偏好（node 环境，模块级状态）。
 *
 * 它解决的是一个具体缺陷：`viewMode` 以前只活在组件 state 里，刷新页面或
 * 去项目页转一圈回来就回到缺省——用户主动切到列表后，每次回来都得重切一次。
 *
 * 锁四件事：缺省按阶段取、记得住、按阶段分开记、能清空（测试隔离 / 换账号）。
 */
beforeEach(resetViewModePreference)

describe('resolveViewMode', () => {
  it('没选过时落该阶段的缺省值', () => {
    for (const stage of ['inbox', 'todo', 'done', 'filed'] as const) {
      expect(resolveViewMode(stage)).toBe(STAGE_DEFAULT_VIEW[stage])
    }
  })

  it('收件箱的缺省是卡片：宽屏一屏能读的条数是列表的近 2 倍', () => {
    // 这条断言是产品决策的落点。改回 'list' 会红，逼改动者看一眼注释里的取舍
    // （窄容器下卡片比行更占竖向空间，见 desk-toolbar-types.ts 的说明）。
    expect(STAGE_DEFAULT_VIEW.inbox).toBe('grid')
    expect(resolveViewMode('inbox')).toBe('grid')
  })
})

describe('rememberViewMode', () => {
  it('记住之后 resolve 就返回用户选的那个', () => {
    rememberViewMode('inbox', 'list')
    expect(resolveViewMode('inbox')).toBe('list')
    // 缺省并没有被改掉，只是被"用户选择"覆盖
    expect(STAGE_DEFAULT_VIEW.inbox).toBe('grid')
  })

  it('按阶段分开记：改收件箱不影响材料包', () => {
    rememberViewMode('inbox', 'list')
    rememberViewMode('todo', 'list')
    expect(resolveViewMode('inbox')).toBe('list')
    expect(resolveViewMode('todo')).toBe('list')
    // 没碰过的阶段仍是缺省
    expect(resolveViewMode('done')).toBe(STAGE_DEFAULT_VIEW.done)
  })

  it('可以反复改，最后一次生效', () => {
    rememberViewMode('inbox', 'list')
    rememberViewMode('inbox', 'grid')
    expect(resolveViewMode('inbox')).toBe('grid')
  })
})

describe('resetViewModePreference', () => {
  it('清空后回到缺省（登出 / 换账号 / 测试隔离用）', () => {
    rememberViewMode('inbox', 'list')
    resetViewModePreference()
    expect(resolveViewMode('inbox')).toBe(STAGE_DEFAULT_VIEW.inbox)
  })
})
