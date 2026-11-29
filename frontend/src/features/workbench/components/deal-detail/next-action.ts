/**
 * 「办理」抽屉的**状态推导**：把一个项目/案件的事实，推成一条里程碑线 + 一个下一步。
 *
 * ═══ 为什么要这么推，而不是继续摆按钮 ═══
 * OA 立案、一张网立案、归档——这些**一个项目一辈子各做一次**。把一次性动作做成
 * 7 个常驻按钮，等于每次打开都让人重读一遍已经做完的事。正确的形态是里程碑：
 * 做完的收起来显示结果（卷号 / 案号 / 已归档），没做的成为「下一步」。
 *
 * ═══ 只推**真的有状态**的三件事 ═══
 * 状态必须来自后端事实，不能为了界面好看编：
 * | 里程碑 | 完成判据 | 数据来源 |
 * | --- | --- | --- |
 * | 建卷 | 合同上有律所 OA 卷号 | `deal.no`（`law_firm_oa_case_number`） |
 * | 立案 | 案件上有案号 | 案件行的 `numbers[]`（法院给的案号） |
 * | 归档 | 项目状态 = 已归档 | `deal.status === 'archived'` |
 *
 * 「申请担保 / 所函 / 用印 / 开票」**没有可读的完成状态**（OA 侧不回写、可以重复做），
 * 所以它们不进里程碑——硬塞进去就只能靠猜，猜错比不显示更糟。它们留在「按需」组里。
 *
 * ═══ 顺序是**建议**，不是闸门 ═══
 * 建卷 → 立案 → 归档 是常见顺序，但**现实里不由系统定**：律师常常先在 OA 把案立好
 * （行政在 OA 建卷），回本系统只是补数据；也可能先立案后补建卷。所以：
 * - 每一件的 state 只看**自己的前置条件**（凭证有没有），不看别人的完成度；
 * - 「建议下一步」= 第一个 current，只是**推荐**，界面必须在同一屏给出每一件的入口，
 *   让人自己选（见 MilestoneList 的 actions）。
 * 早先版本把第二个 current 降级成 todo，等于把「顺序」变成了闸门——那是错的。
 */

export type MilestoneState = 'done' | 'current' | 'blocked' | 'todo'
export type MilestoneKey = 'oa' | 'filing' | 'archive'
export type MilestoneScope = '项目级' | '本案级'

export interface Milestone {
  key: MilestoneKey
  scope: MilestoneScope
  title: string
  state: MilestoneState
  /** 一句话事实：done=结果；current/todo=现状；blocked=为什么现在做不了 */
  fact: string
}

export interface MilestoneInput {
  /** 诉讼类项目才有「到法院立案」这一步 */
  litigation: boolean
  /** 抽屉是否带着某个具体案件打开（从案件卡进 = true，从页头进 = false） */
  hasCase: boolean
  /** 律所 OA 卷号；空 = 未建卷 */
  oaCaseNumber: string | null | undefined
  /** 本案已有案号；非空 = 已立案 */
  caseNumbers: string[] | null | undefined
  /** 当前律师有没有该站点的 OA 凭证；`null` = 还没读回来（别急着说「缺」） */
  oaCredentialReady: boolean | null
  /** 当前律师有没有该法院的一张网账号；`null` = 还没读回来 */
  courtCredentialReady: boolean | null
  /** 归档清单进度；null = 还在读 */
  archive: { ready: boolean; done: number; total: number; missingRequired: number } | null
  /** 项目是否已归档 */
  archived: boolean
}

export function deriveMilestones(input: MilestoneInput): Milestone[] {
  const oaCaseNumber = (input.oaCaseNumber ?? '').trim()
  const oaDone = oaCaseNumber.length > 0
  const caseNumbers = input.caseNumbers ?? []
  const filed = caseNumbers.length > 0

  const list: Milestone[] = [
    {
      key: 'oa',
      scope: '项目级',
      title: '在律所 OA 建卷',
      state: oaDone ? 'done' : input.oaCredentialReady === false ? 'blocked' : 'current',
      fact: oaDone
        ? `卷号 ${oaCaseNumber}`
        : input.oaCredentialReady === false
          ? '缺 OA 登录凭证（后台「账号凭证」）'
          : '未建卷 · 整个委托只建一个卷，换审级不用再立',
    },
  ]

  // 非诉 / 顾问项目没有审判程序，也就没有「到法院立案」这一步
  if (input.litigation && input.hasCase) {
    list.push({
      key: 'filing',
      scope: '本案级',
      title: '到法院立案（一张网）',
      state: filed ? 'done' : input.courtCredentialReady === false ? 'blocked' : 'current',
      fact: filed
        ? `案号 ${caseNumbers[0]}`
        : input.courtCredentialReady === false
          ? '缺这个法院的一张网账号（后台「账号凭证」）'
          : oaDone
            ? '未立案 · 本审级各立各的，二审要再立一次'
            : '未立案 · 若已在 OA 建好卷，用「导入案号」同步过来即可',
    })
  }

  const a = input.archive
  list.push({
    key: 'archive',
    scope: '项目级',
    title: '结案归档',
    state: input.archived ? 'done' : a?.ready ? 'current' : 'todo',
    fact: input.archived
      ? '已归档 · 名下在办案件已一并结案'
      : a == null
        ? '归档清单读取中…'
        : a.ready
          ? `案卷 ${a.done}/${a.total} 齐备，可以归档`
          : `案卷 ${a.done}/${a.total} · 缺 ${a.missingRequired} 项必填`,
  })

  // 顺序只用于「建议下一步」，**不再压制**其它可做的事（见文件头「顺序是建议不是闸门」）
  return list
}

/** 下一步 = 第一个 current；没有就返回 null（「没有待办」是合法状态） */
export function deriveNextAction(milestones: Milestone[]): Milestone | null {
  return milestones.find((m) => m.state === 'current') ?? null
}

/** 进度文案：`2/3`。done 的算，current/todo/blocked 都不算 */
export function milestoneProgress(milestones: Milestone[]): { done: number; total: number } {
  return { done: milestones.filter((m) => m.state === 'done').length, total: milestones.length }
}
