/**
 * app/paths 单测（node）。
 *
 * 这些函数的存在理由就是「路由字面量只能有一份」：`/projects/:id/review/:taskId`
 * 曾在 Reader 与 ContractFileOverlays 里各手拼一遍，路由一改就静默断链。所以这里
 * 断言的是**实际拼出来的字符串**，而不是「函数被调用过」。
 */
import { describe, expect, it } from 'vitest'

import {
  bot,
  botSession,
  caseDetail,
  isCaseDetailPath,
  isBotPath,
  isProjectDetailPath,
  litigationProjectList,
  loginPath,
  materialPrep,
  materialPrepDetail,
  nonLitigationProjectList,
  projectDetail,
  projectEdit,
  projectList,
  projectReview,
  publicUpload,
  registerPath,
  ROUTES,
  settings,
  tools,
} from './paths'

describe('paths：项目类路径', () => {
  it('projectReview 拼出复审台路径（两处调用方共用同一条）', () => {
    expect(projectReview(393, 'task-1')).toBe('/projects/393/review/task-1')
  })

  it('projectDetail 拼出详情页路径', () => {
    expect(projectDetail(393)).toBe('/projects/393')
  })

  it('projectDetail 缺 id 时回落到项目列表，而不是拼出 /projects/undefined', () => {
    expect(projectDetail(undefined)).toBe('/projects')
    expect(projectDetail(null)).toBe('/projects')
  })

  it('projectEdit 拼出编辑页路径（:id 为委托合同 id）', () => {
    expect(ROUTES.projectEdit).toBe('/projects/:id/edit')
    expect(projectEdit(393)).toBe('/projects/393/edit')
  })

  it('projectEdit 缺 id 时回落到项目列表，而不是 /projects/undefined/edit', () => {
    expect(projectEdit(undefined)).toBe('/projects')
    expect(projectEdit(null)).toBe('/projects')
    expect(projectEdit('')).toBe('/projects')
  })

  it('projectList 就是项目列表路由', () => {
    expect(projectList()).toBe(ROUTES.projects)
  })

  it('诉讼 / 非诉两个一级入口函数与路由常量', () => {
    expect(litigationProjectList()).toBe('/projects/litigation')
    expect(nonLitigationProjectList()).toBe('/projects/nonlitigation')
    expect(ROUTES.litigationProjects).toBe('/projects/litigation')
    expect(ROUTES.nonLitigationProjects).toBe('/projects/nonlitigation')
  })

  it('isProjectDetailPath 排除 litigation/nonlitigation 静态段（一级入口不是详情页）', () => {
    expect(isProjectDetailPath('/projects/litigation')).toBe(false)
    expect(isProjectDetailPath('/projects/nonlitigation')).toBe(false)
    expect(isProjectDetailPath('/projects/litigation/extra')).toBe(false)
    expect(isProjectDetailPath('/projects/386')).toBe(true)
    expect(isProjectDetailPath('/projects/386/review/task-1')).toBe(true)
  })

  it('caseDetail 有项目 id 拼嵌套规范地址，无项目回落孤案地址，缺案件 id 回落项目列表', () => {
    expect(ROUTES.projectCaseDetail).toBe('/projects/:id/cases/:caseId')
    expect(caseDetail(505, 456)).toBe('/projects/456/cases/505')
    expect(caseDetail(296)).toBe('/cases/296')
    expect(caseDetail(296, null)).toBe('/cases/296')
    expect(caseDetail(505, '')).toBe('/cases/505')
    expect(caseDetail(undefined)).toBe('/projects')
    expect(caseDetail(null)).toBe('/projects')
    expect(caseDetail('')).toBe('/projects')
  })

  it('isCaseDetailPath 认两种形态：嵌套 /projects/<id>/cases/<caseId> 与孤案 /cases/<id>；不吞列表或邻居', () => {
    expect(isCaseDetailPath('/projects/456/cases/505')).toBe(true)
    expect(isCaseDetailPath('/cases/512')).toBe(true)
    expect(isCaseDetailPath('/cases/512/logs')).toBe(true)
    expect(isCaseDetailPath('/cases')).toBe(false)
    expect(isCaseDetailPath('/projects/456/cases')).toBe(false)
    expect(isCaseDetailPath('/cases-archive')).toBe(false)
    expect(isCaseDetailPath('/projects/456')).toBe(false)
  })
})

describe('paths：材料预处理与公开入口', () => {
  it('材料预处理列表与详情', () => {
    expect(materialPrep()).toBe('/material-prep')
    expect(materialPrepDetail(12)).toBe('/material-prep/12')
  })

  it('客户上传链接原样透传 token（后端签发，不做 URL 编码）', () => {
    expect(publicUpload('abc.def-123')).toBe('/u/abc.def-123')
  })

  it('登录页与设置页', () => {
    expect(loginPath()).toBe('/login')
    expect(settings()).toBe('/settings')
  })

  it('小工具页：ROUTES.tools 与 tools() 同源（/tools）', () => {
    expect(ROUTES.tools).toBe('/tools')
    expect(tools()).toBe('/tools')
  })

  it('注册页（登录页「立即注册」入口）', () => {
    expect(registerPath()).toBe('/register')
    expect(ROUTES.register).toBe('/register')
  })
})

describe('paths：Bot 独立页', () => {
  it('bot 就是独立页路由（侧边栏入口与路由表同源，不手拼）', () => {
    expect(bot()).toBe(ROUTES.bot)
    expect(ROUTES.bot).toBe('/bot')
  })

  it('botSession 拼出会话子路径（会话进 URL：可复制、可刷新、可贴给别人）', () => {
    expect(botSession('5b0f8b6e-1c2d-4e5f-8a9b-0c1d2e3f4a5b')).toBe(
      '/bot/5b0f8b6e-1c2d-4e5f-8a9b-0c1d2e3f4a5b',
    )
    expect(ROUTES.botSession).toBe('/bot/:sessionId')
  })

  it('botSession 对 id 做 URL 编码（它是唯一把会话 id 拼进路径的地方）', () => {
    expect(botSession('a/b c')).toBe('/bot/a%2Fb%20c')
  })

  it('isBotPath 认子路径：只看精确等号的话 /bot/<id> 会重新叠出壳层抽屉', () => {
    expect(isBotPath('/bot')).toBe(true)
    expect(isBotPath('/bot/s-1')).toBe(true)
    // 只是前缀相同的邻居路径不算（否则 /bot-xxx 会误吞抽屉）
    expect(isBotPath('/bot-archive')).toBe(false)
    expect(isBotPath('/bots/s-1')).toBe(false)
    expect(isBotPath('/projects/393')).toBe(false)
  })
})
