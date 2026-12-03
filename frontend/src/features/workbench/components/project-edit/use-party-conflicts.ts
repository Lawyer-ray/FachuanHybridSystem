import { useCallback, useState } from 'react'

import { errMessage } from '@/lib/errors'

import { checkConflicts, type ConflictCheckResult } from '../../api/conflict'
import { conflictSideOfRole } from '../../conflict-domain'
import type { ConflictLookup } from '../ConflictPanel'

// 口径的唯一实现在 `conflict-domain`：新建项目对话框的当事人区用的是同一个函数，
// 两处各写一份就会出现「同一个受益人一边算我方、一边算对方」的静默分叉。
export { conflictSideOfRole }

/**
 * 项目编辑页的利冲预查——**只在新增当事人时查**，开页不查。
 *
 * ═══ 为什么不随页面加载全查一遍 ═══
 * 1. 这里查的是**存量**当事人：他们早在立项/接案时就已经查过、走过 OA 利冲审批，
 *    编辑页再查一遍既没有决策价值，又会在 OA 登录态失效时把每一行都染成「没查成」，
 *    把一个数据维护页面变成一片告警噪音（实测反馈就是这么来的）。
 * 2. 预查走 OA，一次请求几秒，行数多时开页就排队。
 * 所以：**新增/换人时才查这一次**，结论贴在该行上；已存在的当事人不查、不出徽标。
 *
 * ═══ 口径 ═══
 * 利冲结论相对「我们站哪一边」：`OPPOSING` 单独一侧，委托人 / 受益人算我方。
 * 混成一批查，后端只能给一个口径，结论必错一半。
 *
 * ═══ 关于 `contract_id` ═══
 * 后端 `ConflictCheckIn.contract_id` 目前是**预留字段**（`conflict_api.py` 明写
 * 「当前服务层未使用」），传了不影响结论；这里仍然带上，将来服务层做「排除本项目
 * 自身案件」时前端不必再改一次。
 *
 * ═══ 为什么查完才提示、而不是查完才让人挂 ═══
 * `checkConflicts` 最坏 60 秒、失败还会降级成 unknown。把它做成写操作的前置闸门，
 * 等于让律师为一个只作参考的预查等一分钟。所以：先挂、立刻查、结论用 toast 顶到面前。
 */

export interface PartyConflicts {
  /** 按当事人名索引的查询态（没有条目 = 没查过，不渲染徽标） */
  lookups: Record<string, ConflictLookup>
  /** 重查（徽标面板里的「重查」） */
  retry: (name: string, role: string) => void
  /** 查一个刚加进来的当事人，把结论交给调用方（按档位提示） */
  checkOne: (name: string, role: string) => Promise<ConflictCheckResult>
}

export function usePartyConflicts(contractId: number): PartyConflicts {
  const [lookups, setLookups] = useState<Record<string, ConflictLookup>>({})

  const setLookup = useCallback((key: string, lookup: ConflictLookup) => {
    setLookups((prev) => ({ ...prev, [key]: lookup }))
  }, [])

  const run = useCallback(
    async (name: string, role: string): Promise<ConflictCheckResult> => {
      const target = name.trim()
      setLookup(target, { loading: true, result: null, error: null })
      try {
        const result = await checkConflicts({
          names: [target],
          side: conflictSideOfRole(role),
          contract_id: contractId,
        })
        setLookup(target, { loading: false, result, error: null })
        return result
      } catch (e) {
        // checkConflicts 内部已把失败降级成 unknown；能走到这里的是意料外异常（如 401）
        setLookup(target, { loading: false, result: null, error: errMessage(e, '利冲预查没查成') })
        throw e
      }
    },
    [contractId, setLookup],
  )

  const checkOne = useCallback((name: string, role: string) => run(name, role), [run])
  const retry = useCallback(
    (name: string, role: string) => {
      void run(name, role).catch(() => {})
    },
    [run],
  )

  return { lookups, retry, checkOne }
}
