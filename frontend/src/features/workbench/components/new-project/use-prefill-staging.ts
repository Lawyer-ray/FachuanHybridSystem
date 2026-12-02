/**
 * 演示预填的「填写过程」：把一次性赋值改成分几步落进去。
 *
 * ## 为什么要有这个东西
 *
 * 弹窗一打开就已经填满，等于告诉观众「这是写死的截图」。真实产品里，律师是先**写一句话**
 * （`甲诉乙买卖合同纠纷`），弹窗再把这句拆成原告 / 被告 / 案由，然后当场跑利冲。
 * 拆句与利冲都是真实逻辑（`parseProjectName` 与 `checkConflicts`），只有「谁把这个句子
 * 敲进去」这一步是演出来的——所以这里只负责**把字逐步送进输入框**，其余交给产品自己反应：
 * 名字长到一半时当事人标签就冒出来了，打完案由标签就齐了，利冲徽标随后按真实请求返回。
 *
 * ## 节奏是怎么定的
 *
 * - 项目名 380ms 起步 + 每字 42ms（33 字 ≈ 1.8s）：再快看不清字在长，再慢观众开始等；
 * - 收费最后填：先选「半风险」，再让金额按位增长（`1 → 18 → 180 → 1800 → 18000`），
 *   比直接冒出 `18000` 更像有人在填；
 * - 全程约 2.6s，落在第 2 步 22s 的讲解预算里，主持人可以边讲边看它自己长完。
 *
 * ## 边界
 *
 * 1. **只驱动 `onName` / `onFee` 两个回调**，不持有表单状态：用户中途自己动手改，
 *    直接 `cancel()` 停掉动画即可，不会和输入打架。
 * 2. **减少动效 / `instant` 下直接落最终值**：逐字增长是装饰，不是信息。
 * 3. 定时器全部登记并在卸载、关闭、取消时清掉——路由切走后不该还有定时器在 setState。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import type { FeeDraft } from './FeeClauseField'
import type { NewProjectPrefill } from './NewProjectDialog'


/** 开始敲字前的停顿：留一眼给「空表单」这个状态，观众才知道是从无到有 */
const LEAD_IN_MS = 380
/** 每个字的间隔 */
const CHAR_MS = 42
/** 名字打完到开始填收费之间的停顿 */
const GAP_MS = 260
/** 金额每一位的间隔 */
const AMOUNT_STEP_MS = 80

const EMPTY_FEE: FeeDraft = { mode: 'FIXED', fixedAmount: '', riskRate: '', customTerms: '' }

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** 金额按位长：`18000` → ['1','18','180','1800','18000']；空串给空数组 */
function amountSteps(raw: string): string[] {
  if (!raw) return ['']
  return Array.from({ length: raw.length }, (_, i) => raw.slice(0, i + 1))
}

export interface PrefillStagingOptions {
  /** 演示预填；null = 不是演示路径，什么都不做 */
  prefill: NewProjectPrefill | null | undefined
  /** 弹窗是否打开 */
  open: boolean
  /** 关掉逐字动画（单测、减少动效、主持人主动跳过） */
  instant?: boolean
  onName: (name: string) => void
  onFee: (fee: FeeDraft) => void
}

/**
 * @returns `{ cancel, typing }`：`typing` 期间「创建项目」应当禁用——
 *   名字只敲到一半就点创建，建出来的是半截项目名。
 */
export function usePrefillStaging({ prefill, open, instant, onName, onFee }: PrefillStagingOptions): {
  typing: boolean
  cancel: () => void
} {
  const timersRef = useRef<number[]>([])
  // typing 必须是 state：它用来禁用「创建项目」，而 ref 变更不会触发重渲染
  const [typing, setTyping] = useState(false)
  const onNameRef = useRef(onName)
  const onFeeRef = useRef(onFee)

  useEffect(() => {
    onNameRef.current = onName
    onFeeRef.current = onFee
  }, [onName, onFee])

  const clearTimers = useCallback(() => {
    for (const id of timersRef.current) window.clearTimeout(id)
    timersRef.current = []
    setTyping(false)
  }, [])

  const cancel = useCallback(() => {
    clearTimers()
  }, [clearTimers])

  useEffect(() => {
    // 非演示路径：清空表单，保持真实产品行为（每次打开都是空表）
    if (!open || !prefill) {
      clearTimers()
      return clearTimers
    }

    const finalFee: FeeDraft = {
      mode: prefill.feeMode,
      fixedAmount: prefill.fixedAmount ?? '',
      riskRate: prefill.riskRate ?? '',
      customTerms: '',
    }

    if (instant || prefersReducedMotion()) {
      onNameRef.current(prefill.name)
      onFeeRef.current(finalFee)
      return clearTimers
    }

    // 从空表开始：先清空，观众才看得出「从无到有」
    onNameRef.current('')
    onFeeRef.current(EMPTY_FEE)
    setTyping(true)

    const timers: number[] = []
    const name = prefill.name
    for (let i = 1; i <= name.length; i += 1) {
      timers.push(
        window.setTimeout(() => onNameRef.current(name.slice(0, i)), LEAD_IN_MS + i * CHAR_MS),
      )
    }

    const feeStart = LEAD_IN_MS + name.length * CHAR_MS + GAP_MS
    // 收费模式先落：金额框的值取决于模式（固定 / 风险各自一个输入框）
    timers.push(window.setTimeout(() => onFeeRef.current({ ...EMPTY_FEE, mode: finalFee.mode }), feeStart))

    const fixedSteps = amountSteps(finalFee.fixedAmount)
    fixedSteps.forEach((v, i) => {
      timers.push(
        window.setTimeout(
          () => onFeeRef.current({ mode: finalFee.mode, fixedAmount: v, riskRate: '', customTerms: '' }),
          feeStart + i * AMOUNT_STEP_MS,
        ),
      )
    })

    const riskStart = feeStart + fixedSteps.length * AMOUNT_STEP_MS
    const riskSteps = amountSteps(finalFee.riskRate)
    riskSteps.forEach((v, i) => {
      timers.push(
        window.setTimeout(
          () =>
            onFeeRef.current({
              mode: finalFee.mode,
              fixedAmount: finalFee.fixedAmount ?? '',
              riskRate: v,
              customTerms: '',
            }),
          riskStart + i * AMOUNT_STEP_MS,
        ),
      )
    })

    timers.push(
      window.setTimeout(() => {
        setTyping(false)
        onFeeRef.current(finalFee)
      }, riskStart + riskSteps.length * AMOUNT_STEP_MS),
    )

    timersRef.current = timers
    return clearTimers
  }, [clearTimers, instant, open, prefill])

  return { typing, cancel }
}
