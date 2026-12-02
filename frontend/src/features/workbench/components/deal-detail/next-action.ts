/**
 * 「办理」抽屉里**项目级**那半边的状态推导：把一个委托的事实，推成一条里程碑线 + 一个下一步。
 *
 * ═══ 为什么要这么推，而不是继续摆按钮 ═══
 * OA 建卷、项目归档——这些**一个委托一辈子各做一次**。把一次性动作做成常驻按钮，
 * 等于每次打开都让人重读一遍已经做完的事。正确的形态是里程碑：
 * 做完的收起来显示结果（卷号 / 已归档），没做的成为「下一步」。
 *
 * ═══ 只推**真的有状态**的两件事 ═══
 * 状态必须来自后端事实，不能为了界面好看编：
 * | 里程碑 | 完成判据 | 数据来源 |
 * | --- | --- | --- |
 * | 建卷 | 合同上有律所 OA 卷号 | `deal.no`（`law_firm_oa_case_number`） |
 * | 归档 | 项目状态 = 已归档 | `deal.status === 'archived'` |
 *
 * 「申请开票」没有可读的完成状态（OA 侧不回写、合同可以分次开票），所以它不进里程碑——
 * 硬塞进去就只能靠猜，猜错比不显示更糟。它留在「按需」组里。
 *
 * ═══ 本案级的动作**不进**里程碑 ═══
 * 「一张网立案 / 同步案号 / 申请担保 / 所函与用印」曾经也推过一条里程碑，现已删掉：
 * - 它们的入口和结果**本来就在案件卡上**（立案 / 同步案号两个按钮 + 案号 chips + 在办/已结）。
 *   抽屉里再推一条「到法院立案 · 未立案」，只是把卡上那句话换个位置抄第二遍；
 * - 一旦允许两层里程碑同处一屏，就会忍不住把「建卷 / 开票 / 归档」也摆进案件抽屉，
 *   而那三件是**合同级**一次性动作——摆在某个审级的抽屉里，读起来就是「二审还要再建一次卷」。
 * 所以本案级的抽屉（`CaseActionsSheet` 的 `hasCase` 分支）直接就是两排可点的动作行。
 *
 * ═══ 顺序是**建议**，不是闸门 ═══
 * 建卷 → 归档 是常见顺序，但**现实里不由系统定**：律师常常先在 OA 把案立好
 * （行政在 OA 建卷），回本系统只是补数据。所以：
 * - 每一件的 state 只看**自己的前置条件**（凭证有没有），不看别人的完成度；
 * - 「建议下一步」= 第一个 current，只是**推荐**，界面必须在同一屏给出每一件的入口，
 *   让人自己选（见 MilestoneList 的 actions）。
 */

export type MilestoneState = 'done' | 'current' | 'blocked' | 'todo'
export type MilestoneKey = 'oa' | 'archive'

export interface Milestone {
  key: MilestoneKey
  title: string
  state: MilestoneState
  /** 一句话事实：done=结果；current/todo=现状；blocked=为什么现在做不了 */
  fact: string
}

export interface MilestoneInput {
  /** 律所 OA 卷号；空 = 未建卷 */
  oaCaseNumber: string | null | undefined
  /** 当前律师有没有该站点的 OA 凭证；`null` = 还没读回来（别急着说「缺」） */
  oaCredentialReady: boolean | null
  /** 归档清单进度；null = 还在读 */
  archive: { ready: boolean; done: number; total: number; missingRequired: number } | null
  /** 项目是否已归档 */
  archived: boolean
}

export function deriveMilestones(input: MilestoneInput): Milestone[] {
  const oaCaseNumber = (input.oaCaseNumber ?? '').trim()
  const oaDone = oaCaseNumber.length > 0
  const a = input.archive

  return [
    {
      key: 'oa',
      title: '在律所 OA 建卷',
      state: oaDone ? 'done' : input.oaCredentialReady === false ? 'blocked' : 'current',
      fact: oaDone
        ? `卷号 ${oaCaseNumber}`
        : input.oaCredentialReady === false
          ? '缺 OA 登录凭证（后台「账号凭证」）'
          : '未建卷 · 整个委托只建一个卷，换审级不用再立',
    },
    {
      key: 'archive',
      title: '结案归档',
      state: input.archived ? 'done' : a?.ready ? 'current' : 'todo',
      fact: input.archived
        ? '已归档 · 名下在办案件已一并结案'
        : a == null
          ? '归档清单读取中…'
          : a.ready
            ? `案卷 ${a.done}/${a.total} 齐备，可以归档`
            : `案卷 ${a.done}/${a.total} · 缺 ${a.missingRequired} 项必填`,
    },
  ]
}

/** 下一步 = 第一个 current；没有就返回 null（「没有待办」是合法状态） */
export function deriveNextAction(milestones: Milestone[]): Milestone | null {
  return milestones.find((m) => m.state === 'current') ?? null
}

// 「几项已完成 / 共几项」的进度函数 `milestoneProgress` 已删除（2026-11-30）：
// 它唯一的消费者是「建议下一步」卡底部的细进度条，而那条进度条只是把下面里程碑列表
// 再数一遍（分母 2–3，长期停在 0），删卡时一并下线。里程碑状态本身就是 `Milestone.state`。
