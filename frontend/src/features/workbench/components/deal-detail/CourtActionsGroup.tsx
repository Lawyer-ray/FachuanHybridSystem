import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Landmark, ShieldCheck } from 'lucide-react'

import { cn } from '@/lib/utils'

import { getFilingInfo, getFilingSession, getGuaranteeInfo, getGuaranteeSession, startFiling, startGuarantee } from '../../api'
import { ActionGroup, ActionRow } from './ActionRow'
import { statusLabel, type ActionRunner, type ActionStatusOf, type ActionStarted } from './use-action-session'

/**
 * 「办理」抽屉里的**本案级**那组：一张网立案 + 申请担保。
 *
 * ═══ 为什么单独一个组件 ═══
 * 1. **只有诉讼项目才有这一组**：非诉 / 顾问项目没有审判程序，不存在法院立案与保全担保。
 *    把它做成独立组件，非诉页就**根本挂载不到**它——不是「挂载了但 `enabled: false`」，
 *    也就不会有「哪天 gating 写漏了，非诉项目偷偷去请求法院接口」这种事。
 * 2. 两个查询（`filing-info` / `guarantee-info`）跟着这一组走：抽屉打开且是诉讼案件时
 *    才发请求；关抽屉 Radix 不挂载子树，请求自然停。
 *
 * ═══ 为什么运行态从外面传进来 ═══
 * 抽屉里四行共用**一个**会话槽位（`useActionSession`）：「同一时间只跑一件」是刻意的，
 * 两件浏览器自动化同时跑，人根本看不过来谁是谁。所以 `run` / `statusOf` 由父组件持有。
 */

/** 法院侧两个域（court-filing / court-guarantee）的回包同形：`{session_id, status, message}` */
function courtStarted(r: { session_id?: number | null; status?: string | null; message?: string | null }): ActionStarted {
  // status 是后端英文枚举（`in_progress` / `completed`），直接贴进界面像报错：统一翻中文
  return { sessionId: r.session_id, text: [statusLabel(r.status), r.message].filter(Boolean).join(' · ') }
}

export function CourtActionsGroup({
  caseId,
  caseLabel,
  run,
  statusOf,
  focus = false,
}: {
  caseId: number
  /** 审级名（一审 / 二审 / 执行…）：这一组的作用范围就是它 */
  caseLabel?: string
  run: ActionRunner
  statusOf: ActionStatusOf
  /**
   * 演示脚本要求「一打开就落在这里」（`?demoSection=court`）：挂载后滚到本组、
   * 亮一个环，2s 后淡出。**默认 false** —— 产品路径没有这段副作用。
   */
  focus?: boolean
}) {
  /**
   * 滚动目标。抽屉是 Radix Sheet：内容在 `open` 之后才挂载，所以「等挂载完成」
   * 就是本组件的 effect——不用 setTimeout 猜抽屉什么时候出来。
   */
  const rootRef = useRef<HTMLDivElement | null>(null)
  const [lit, setLit] = useState(focus)

  useEffect(() => {
    if (!focus) return
    rootRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    const t = window.setTimeout(() => setLit(false), 2000)
    return () => window.clearTimeout(t)
  }, [focus])

  const filingQ = useQuery({
    queryKey: ['workbench', 'filing-info', caseId],
    queryFn: () => getFilingInfo(caseId),
    staleTime: 60_000,
  })
  const guaranteeQ = useQuery({
    queryKey: ['workbench', 'guarantee-info', caseId],
    queryFn: () => getGuaranteeInfo(caseId),
    staleTime: 60_000,
  })

  const filing = filingQ.data
  const guarantee = guaranteeQ.data

  return (
    <div
      ref={rootRef}
      className={cn(
        // 间距留在外层（与 ActionGroup 的 section 同一套）：包一层只为了给这一组挂环，
        // 若把 mt 留在里层，section 就成了 wrapper 的 first-child，first:mt-0 会把间距吃掉
        'mt-[18px] first:mt-0 rounded-[16px] transition-shadow duration-700',
        lit && 'ring-2 ring-foreground/30',
      )}
    >
      <ActionGroup
        title={`到法院办理${caseLabel ? `（${caseLabel}）` : ''}`}
        desc="只作用于这一个审判程序；二审、执行要各自再立一次。"
      >
        {/* 两种「现在做不了」都在这行说清：本案级的抽屉里没有别的诊断位了（见 CaseActionsSheet） */}
        <ActionRow
          icon={<Landmark className="size-[14px]" />}
          title="一张网立案"
          meta={
            filingQ.isPending
              ? '读取中…'
              : filingQ.isError
                ? '立案信息读取失败'
                : filing
                  ? [
                      filing.has_court_credential ? '法院账号已配' : '缺法院账号',
                      filing.court_name,
                      filing.has_http_plugin ? '插件可用' : '仅浏览器自动化',
                    ]
                      .filter(Boolean)
                      .join(' · ')
                  : ''
          }
          warn={
            filing && !filing.has_court_credential
              ? '缺这个法院的一张网账号：先在后台「账号凭证」配好再立案'
              : filing && !filing.court_name
                ? '未设管辖法院：先在案件的「主管机关」里填受理法院'
                : undefined
          }
          dark
          action="开始立案"
          actionTitle={`通过一张网把「${caseLabel || '本案'}」提交到法院（外部副作用，真的提交）`}
          disabled={!filing?.has_court_credential || filingQ.isError}
          run={statusOf('filing')}
          onAction={() => void run('filing', () => startFiling({ caseId }).then(courtStarted), getFilingSession)}
        />
        <ActionRow
          icon={<ShieldCheck className="size-[14px]" />}
          title="申请担保"
          meta={
            guaranteeQ.isPending
              ? '读取中…'
              : guaranteeQ.isError
                ? '担保信息读取失败'
                : guarantee
                  ? [
                      guarantee.preserve_category,
                      guarantee.has_case_number ? '已有案号' : '无案号',
                      guarantee.insurance_company_name,
                    ]
                      .filter(Boolean)
                      .join(' · ')
                  : ''
          }
          warn={guarantee && !guarantee.has_court_credential ? '缺这个法院的一张网账号' : undefined}
          action="申请担保"
          actionTitle="向保险公司申请本案的保全担保（外部副作用，真的提交）"
          disabled={!guarantee?.has_court_credential || guaranteeQ.isError}
          run={statusOf('guarantee')}
          onAction={() => void run('guarantee', () => startGuarantee({ caseId }).then(courtStarted), getGuaranteeSession)}
        />
      </ActionGroup>
    </div>
  )
}
