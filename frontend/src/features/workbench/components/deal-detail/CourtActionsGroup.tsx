import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Landmark, RefreshCw, ShieldCheck } from 'lucide-react'

import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'

import { getFilingInfo, getFilingSession, getGuaranteeInfo, getGuaranteeSession, startFiling, startGuarantee, syncYizhangwangCase } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { ActionGroup, ActionRow } from './ActionRow'
import { GuaranteeDialog } from './GuaranteeDialog'
import { quoteSummary } from './guarantee-quote'
import { statusLabel, type ActionRunner, type ActionStatusOf, type ActionStarted } from './use-action-session'

/**
 * 「办理」抽屉里的**本案级**那组：一张网立案 / 申请担保 / 同步一张网案号。
 *
 * ═══ 为什么这一组只有三行，而且都在抽屉里 ═══
 * 这三件都是**这个审级**的事：二审、执行各立各的，案号也各是各的。但它们**不是高频动作**，
 * 更不是「填个表」——立案与担保都会真的开浏览器提交到法院，所以入口只留在这里，不占
 * 案件卡的按钮位（卡片上那一排留给每天要用的：生成文书 / 记日志 / 看文件夹）。
 *
 * ═══ 三种回包形状，两个会话 + 一个同步 ═══
 * | 行 | 端点 | 形态 |
 * | --- | --- | --- |
 * | 一张网立案 | `court-filing/execute` → `session/{id}` | 异步会话（几十秒到几分钟） |
 * | 申请担保 | `court-guarantee/execute` → `session/{id}` | 异步会话；询价/选公司在弹窗里 |
 * | 同步一张网案号 | `cases/{id}/sync-yizhangwang` | **同步**秒回，没有会话 |
 * 所以前两行走抽屉的 `run` 槽位（同一时间只跑一件），第三行自己持一个运行态。
 *
 * ═══ 同步案号要写清是哪一边 ═══
 * 「同步案号」曾经是一句含糊的话：法院侧（一张网）与律所侧（OA）都有案号，两边都要能同步，
 * 但**归属不同**——一张网的案号是本审级的，OA 的卷号是委托的。所以这里写全「同步一张网案号」，
 * OA 那一个在**项目级**抽屉里，叫「同步 OA 案号」（见 `ProjectOaGroup`）。
 */

/** 法院侧两个域的回包同形：`{session_id, status, message}` */
function courtStarted(r: { session_id?: number | null; status?: string | null; message?: string | null; success?: boolean }): ActionStarted {
  // status 是后端英文枚举（`in_progress` / `completed`），直接贴进界面像报错：统一翻中文
  return { sessionId: r.session_id, text: [statusLabel(r.status), r.message].filter(Boolean).join(' · ') }
}

export function CourtActionsGroup({
  caseId,
  caseLabel,
  run,
  statusOf,
  onDone,
  focus = false,
}: {
  caseId: number
  /** 审级名（一审 / 二审 / 执行…）：这一组的作用范围就是它 */
  caseLabel?: string
  run: ActionRunner
  statusOf: ActionStatusOf
  /** 案号 / 审判组织成员 / 当事人都是后端回填的：同步成功后要重取合同 + 案件 */
  onDone?: () => void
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
    queryKey: workbenchKeys.filingInfo(caseId),
    queryFn: () => getFilingInfo(caseId),
    staleTime: 60_000,
  })
  /** 担保行与询价弹窗共用这一个 key：行里显示「报了几家 / 选定哪家」，弹窗里做询价 */
  const guaranteeQ = useQuery({
    queryKey: workbenchKeys.guaranteeInfo(caseId),
    queryFn: () => getGuaranteeInfo(caseId),
    staleTime: 30_000,
  })

  const filing = filingQ.data
  const guarantee = guaranteeQ.data
  const quote = guarantee?.quote_context ?? null

  const [guaranteeOpen, setGuaranteeOpen] = useState(false)
  /** 同步案号是同步调用（没有会话可轮询），运行态自己持一个 */
  const [syncRun, setSyncRun] = useState<{ text: string; running: boolean } | null>(null)

  const doSync = () => {
    setSyncRun({ text: '正在从一张网同步案号与审判组织成员…', running: true })
    void syncYizhangwangCase(caseId)
      .then((r) => {
        setSyncRun({ text: r.message || '已同步', running: false })
        onDone?.()
      })
      .catch((e) => setSyncRun({ text: errMessage(e, '同步失败'), running: false }))
  }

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
                      guarantee.preserve_amount ? `保全 ¥${guarantee.preserve_amount}` : '未维护保全金额',
                      quoteSummary(quote),
                    ]
                      .filter(Boolean)
                      .join(' · ')
                  : ''
          }
          warn={guarantee && !guarantee.has_court_credential ? '缺这个法院的一张网账号' : undefined}
          action="申请担保"
          actionTitle="询价 / 选保险公司 / 选被申请人，然后真的提交到法院"
          disabled={!guarantee?.has_court_credential || guaranteeQ.isError}
          run={statusOf('guarantee')}
          onAction={() => setGuaranteeOpen(true)}
        />
        <ActionRow
          icon={<RefreshCw className="size-[14px]" />}
          title="同步一张网案号"
          meta="从一张网回填本案的案号与审判组织成员（幂等，可重复点；法院分案后才拉得到）"
          action="同步一张网案号"
          actionTitle="按案件上的一张网ID 同步；缺一张网ID / 缺一张网账号会在这里直接说清"
          run={syncRun}
          onAction={doSync}
        />
      </ActionGroup>

      <GuaranteeDialog
        open={guaranteeOpen}
        onOpenChange={setGuaranteeOpen}
        caseId={caseId}
        running={statusOf('guarantee')?.running}
        onSubmit={(input) => {
          // 弹窗关掉、回执贴到行里：会话归抽屉轮询，律师可以同时去干别的
          setGuaranteeOpen(false)
          void run(
            'guarantee',
            () =>
              startGuarantee({
                caseId,
                insuranceCompanyName: input.insuranceCompanyName,
                consultantCode: input.consultantCode,
                selectedRespondentIds: input.selectedRespondentIds,
              }).then(courtStarted),
            getGuaranteeSession,
            '担保提交失败：缺一张网账号、未维护保全金额，或被申请人为空',
          )
        }}
      />
    </div>
  )
}
