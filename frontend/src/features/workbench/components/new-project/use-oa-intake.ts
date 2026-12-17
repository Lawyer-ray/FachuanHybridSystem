import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { errMessage } from '@/lib/errors'

import type { OaPreviewPayload } from '../../api/oa-link'
import {
  looksLikeOaCaseNo,
  looksLikeOaLoginMissing,
  mapOaPreview,
  rankOaCandidates,
  type OaIntakeApply,
} from './oa-intake'

/**
 * 「填 OA 案号就能立项」——**和项目名称共用同一个输入框**，没有单独的案号框、没有按钮。
 *
 * ═══ 为什么合并成一个输入框 ═══
 * 律师手上的起点只有两种：一句项目名，或者一个 OA 案号。做成两个框 + 一个入口图标，
 * 等于让他先判断「我这是哪种情况」再找对应控件——多一次点击，多一行，多一个要解释的东西。
 * 现在只判断**输入的内容**：像案号（`looksLikeOaCaseNo`）就去 OA 查，查回来自动换成案名。
 *
 * ═══ 一次查完就自动收尾 ═══
 * 回填会把输入框的内容从一个案号换成 OA 的案名（含汉字），于是它不再是案号形状，
 * 自动查的 effect 自然停下——不需要「已处理」标志位来防重入（`tried` 只兜失败的情形）。
 *
 * ═══ 三条时序规矩（都踩过）═══
 * 1. **同一个案号只自动查一次**：失败后不许「防抖 → 查 → 失败 → 重渲染 → 再查」转圈，
 *    OA 那边是串行队列，转两圈就排满。要再查就按回车。
 * 2. **一次只跑一串**：并发的第二串只是在后端排队，还会把界面切来切去。
 * 3. **失败不清表单**：已经填好的内容（哪怕上一次从别的案子带出来的）不动，手填照旧能提交。
 */
export interface OaIntakeLink {
  caseNo: string
  guid: string
}

export interface OaIntakeController {
  /** 两个端点都接上才可用（只接一个等于随时卡在半路） */
  available: boolean
  /** 输入框当前的值被当成 OA 案号了吗（null = 它是项目名称，不查 OA） */
  caseNo: string | null
  busy: boolean
  error: string | null
  /** 已经回填进表单的那一份（含案号 / 律所ID，提交时回写合同要用） */
  applied: OaIntakeApply | null
  /** 内容不同的其它卷（点了就换这一份） */
  alternatives: OaPreviewPayload[]
  /** OA 里这个案号共有几份卷（含内容重复的） */
  total: number
  /** 其中内容完全重复、被合并掉的份数 */
  duplicates: number
  choose: (guid: string) => void
  /** 回车：立刻查（不用等停手 700ms） */
  submitNow: () => void
  /** OA 登录态失效：弹扫码窗，扫完自动重查 */
  oaLogin: boolean
  /** 登录成功后重查当前案号 */
  retryAfterOaLogin: () => void
  /** 建完项目要回写的 OA 关联（null = 这次不是从 OA 来的，或还没带出东西） */
  link: OaIntakeLink | null
}

/** 输入停下多久自动查：粘贴案号只要一次停顿，超过一秒就像卡住了 */
const AUTO_LOOKUP_MS = 700
/** 多命中时最多预取几份详情（每份都是后端一次 OA 往返，不能无限拉） */
const MAX_PREVIEWS = 5

export function useOaIntake({
  value,
  lookupOa,
  previewOa,
  onApply,
}: {
  /** 项目名称输入框的当前值（案号与名称共用一个框） */
  value: string
  /** 按案号查律所ID（`POST /contracts/oa/lookup`） */
  lookupOa?: (caseNo: string) => Promise<string[]>
  /** 按律所ID 拉回填数据（`POST /contracts/oa/preview`） */
  previewOa?: (guid: string) => Promise<OaPreviewPayload>
  /** 回填：由调用方把案名 / 类型 / 收费 / 当事人写进表单（会把输入框的值换成案名） */
  onApply: (apply: OaIntakeApply) => void
}): OaIntakeController {
  const available = lookupOa != null && previewOa != null
  const caseNo = useMemo(() => (looksLikeOaCaseNo(value) ? value.trim() : null), [value])

  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [applied, setApplied] = useState<OaIntakeApply | null>(null)
  /** 去重并排好序的候选（含当前这一份） */
  const [unique, setUnique] = useState<OaPreviewPayload[]>([])
  const [total, setTotal] = useState(0)
  const [duplicates, setDuplicates] = useState(0)
  const [oaLogin, setOaLogin] = useState(false)

  /** 已经自动查过的案号（见文件头第 1 条） */
  const tried = useRef<Set<string>>(new Set())
  /** 一次只跑一串（见文件头第 2 条） */
  const running = useRef(false)
  /** 回填回调放进 ref：自动查的 effect 不该因为父组件重渲染就重启一轮 */
  const onApplyRef = useRef(onApply)
  useEffect(() => {
    onApplyRef.current = onApply
  }, [onApply])
  /** 最近一次输入值：异步结果回来时用户可能已改成别的案号，不能拿旧结果覆盖 */
  const valueRef = useRef(value)
  useEffect(() => {
    valueRef.current = value
  }, [value])

  const applyPayload = useCallback((payload: OaPreviewPayload, typed: string) => {
    const next = mapOaPreview(payload, typed)
    setApplied(next)
    onApplyRef.current(next)
  }, [])

  const run = useCallback(
    async (raw: string) => {
      const target = raw.trim()
      if (!lookupOa || !previewOa || !target) return
      if (running.current) return
      running.current = true
      const inputAtStart = valueRef.current.trim()
      const stale = () => valueRef.current.trim() !== inputAtStart
      tried.current.add(target)
      setBusy(true)
      setError(null)
      setOaLogin(false)
      setUnique([])
      setTotal(0)
      setDuplicates(0)
      try {
        const guids = await lookupOa(target)
        if (stale()) return
        if (guids.length === 0) {
          setError(`OA 里没有找到案号「${target}」对应的案件`)
          return
        }
        // 多命中：一次预取全部候选详情，挑一份默认的（见文件头「多命中不猜」）
        const settled = await Promise.allSettled(guids.slice(0, MAX_PREVIEWS).map((guid) => previewOa(guid)))
        if (stale()) return
        const payloads = settled
          .filter((row): row is PromiseFulfilledResult<OaPreviewPayload> => row.status === 'fulfilled')
          .map((row) => row.value)
        const ranked = rankOaCandidates(payloads)
        if (!ranked) {
          const failed = settled.find((row): row is PromiseRejectedResult => row.status === 'rejected')
          setError(failed ? errMessage(failed.reason, 'OA 没返回可用的案件详情') : 'OA 没返回可用的案件详情')
          return
        }
        setUnique([ranked.best, ...ranked.alternatives])
        setTotal(ranked.total)
        setDuplicates(ranked.duplicates)
        applyPayload(ranked.best, target)
      } catch (e) {
        const message = errMessage(e, '从 OA 读取失败')
        setError(message)
        // 登录态失效是唯一有明确下一步的失败：直接弹扫码窗（见 `looksLikeOaLoginMissing`）
        if (looksLikeOaLoginMissing(message)) setOaLogin(true)
      } finally {
        running.current = false
        setBusy(false)
      }
    },
    [lookupOa, previewOa, applyPayload],
  )

  /* ── 自动查：输入像个案号、停手 700ms、且这个案号没查过 ── */
  useEffect(() => {
    if (!available || !caseNo || busy || tried.current.has(caseNo)) return
    const timer = window.setTimeout(() => void run(caseNo), AUTO_LOOKUP_MS)
    return () => window.clearTimeout(timer)
  }, [available, caseNo, busy, run])

  /** 输入内容变了（哪怕还是案号形状）：上一条错误属于上一个值，不该跟着走 */
  useEffect(() => {
    setError(null)
  }, [caseNo])

  const submitNow = useCallback(() => {
    if (!caseNo) return
    // 手动查是明确的「再试一次」：清掉「查过了」标记，否则按回车没反应
    tried.current.delete(caseNo)
    void run(caseNo)
  }, [caseNo, run])

  const choose = useCallback(
    (guid: string) => {
      const hit = unique.find((payload) => payload.guid === guid)
      // 换卷时用 OA 自己的案号（输入框里已经是案名了，不再拿它当案号）
      if (hit) applyPayload(hit, applied?.caseNo ?? caseNo ?? '')
    },
    [unique, applyPayload, applied, caseNo],
  )

  const alternatives = useMemo(
    () => (applied ? unique.filter((payload) => payload.guid !== applied.guid) : []),
    [unique, applied],
  )

  const retryAfterOaLogin = useCallback(() => {
    setOaLogin(false)
    const target = caseNo ?? applied?.caseNo ?? ''
    if (!target) return
    tried.current.delete(target)
    void run(target)
  }, [caseNo, applied, run])

  const link = useMemo<OaIntakeLink | null>(
    () => (applied && applied.guid ? { caseNo: applied.caseNo, guid: applied.guid } : null),
    [applied],
  )

  return {
    available,
    caseNo,
    busy,
    error,
    applied,
    alternatives,
    total,
    duplicates,
    choose,
    submitNow,
    oaLogin,
    retryAfterOaLogin,
    link,
  }
}
